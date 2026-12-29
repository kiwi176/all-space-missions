from __future__ import annotations

import csv
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_FILE = ROOT / "data" / "missions.json"

GCAT_URL = "https://planet4589.org/space/gcat/tsv/cat/psatcat.tsv"

USER_AGENT = "all-space-missions-github-action/1.0"


def launch_library_url() -> str:
    now = (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )

    parameters = {
        "limit": "100",
        "mode": "list",
        "ordering": "-net",
        "net__lte": now,
    }

    return (
        "https://ll.thespacedevs.com/2.3.0/launches/"
        + "?"
        + urlencode(parameters)
    )


def download(url: str) -> bytes:
    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "*/*",
        },
    )

    for attempt in range(3):
        try:
            with urlopen(request, timeout=60) as response:
                return response.read()

        except HTTPError as error:
            if error.code not in {429, 500, 502, 503, 504}:
                raise

            retry_after = error.headers.get("Retry-After")

            try:
                wait_seconds = int(retry_after)
            except (TypeError, ValueError):
                wait_seconds = 10 * (attempt + 1)

            wait_seconds = min(wait_seconds, 60)

            print(
                f"HTTP {error.code}. "
                f"Retrying in {wait_seconds} seconds..."
            )

            time.sleep(wait_seconds)

    raise RuntimeError(f"Could not download: {url}")


def download_json(url: str) -> dict:
    return json.loads(download(url).decode("utf-8"))


def get_launches() -> list[dict]:
    print("Downloading completed Launch Library records...")

    data = download_json(launch_library_url())
    missions = []

    for launch in data.get("results", []):
        launch_id = launch.get("id")
        launch_name = launch.get("name")
        network_time = launch.get("net")

        if not launch_id or not launch_name or not network_time:
            continue

        status = launch.get("status") or {}
        status_name = str(status.get("name", "")).lower()
        status_abbrev = str(status.get("abbrev", "")).lower()

        completed_status = (
            status_abbrev in {
                "success",
                "failure",
                "partial failure",
            }
            or "successful" in status_name
            or status_name == "failure"
            or "partial failure" in status_name
        )

        if not completed_status:
            continue

        try:
            launch_date = datetime.fromisoformat(
                network_time.replace("Z", "+00:00")
            )
        except ValueError:
            continue

        if launch_date > datetime.now(timezone.utc):
            continue

        mission = launch.get("mission") or {}
        pad = launch.get("pad") or {}
        country = pad.get("country") or {}
        provider = launch.get("launch_service_provider") or {}
        image = launch.get("image") or {}

        rocket = launch.get("rocket") or {}
        rocket_config = rocket.get("configuration") or {}
        orbit = mission.get("orbit") or {}

        mission_description = (
            mission.get("description") or ""
        ).strip()

        # Create a useful fallback when Launch Library has no description.
        if not mission_description:
            provider_name = (
                provider.get("name")
                or "the launch provider"
            )

            rocket_name = (
                rocket_config.get("name")
                or "a launch vehicle"
            )

            mission_description = (
                f"{launch_name} was launched by "
                f"{provider_name} using {rocket_name} "
                f"on {network_time[:10]}."
            )

            mission_type = mission.get("type")
            orbit_name = orbit.get("name")

            if mission_type:
                mission_description += (
                    f" It was classified as a "
                    f"{mission_type} mission."
                )

            if orbit_name:
                mission_description += (
                    f" The destination orbit was "
                    f"{orbit_name}."
                )

        missions.append(
            {
                "id": f"ll:{launch_id}",
                "name": mission.get("name") or launch_name,
                "date": network_time[:10],
                "country": country.get("name", ""),
                "agency": provider.get("name", ""),
                "description": mission_description,
                "kind": "Launch record",
                "source": "Launch Library 2",
                "url": launch.get("url", ""),
                "image": (
                    image.get("thumbnail_url", "")
                    or image.get("image_url", "")
                ),
            }
        )

    print(f"Found {len(missions):,} completed launches.")
    return missions


def normalise_header(value: str) -> str:
    return (
        value.strip()
        .lstrip("#")
        .strip()
        .lower()
        .replace(" ", "")
        .replace("_", "")
    )


def get_gcat_payloads() -> list[dict]:
    print("Downloading GCAT payload catalogue...")

    raw = download(GCAT_URL).decode(
        "utf-8",
        errors="replace",
    )

    lines = raw.splitlines()
    header_index = None
    headers = None

    for index, line in enumerate(lines):
        cleaned = line.lstrip("# ").strip()

        if cleaned.startswith("JCAT\t"):
            headers = [
                normalise_header(column)
                for column in cleaned.split("\t")
            ]
            header_index = index
            break

    if header_index is None or headers is None:
        raise RuntimeError("Could not find the GCAT header.")

    payloads = []

    for line in lines[header_index + 1:]:
        if not line or line.lstrip().startswith("#"):
            continue

        values = [
            value.strip()
            for value in line.split("\t")
        ]

        row = dict(zip(headers, values))

        jcat = row.get("jcat", "")
        object_type = row.get("type", "")

        if not jcat or not object_type.upper().startswith("P"):
            continue

        payloads.append(
            {
                "id": f"gcat:{jcat}",
                "name": row.get("name") or jcat,
                "date": (
                    row.get("launchdate")
                    or row.get("ldate")
                    or ""
                ),
                "country": row.get("state", ""),
                "agency": row.get("owner", ""),
                "description": (
                    row.get("plname")
                    or row.get("pl name")
                    or ""
                ),
                "kind": "Spacecraft / payload",
                "source": "GCAT · Jonathan McDowell",
                "url": (
                    "https://planet4589.org/space/gcat/index.html"
                ),
                "image": "",
            }
        )

    print(f"Found {len(payloads):,} GCAT payloads.")
    return payloads


def remove_duplicates(records: list[dict]) -> list[dict]:
    unique = {}

    for record in records:
        record_id = record.get("id")

        if record_id:
            unique[record_id] = record

    return list(unique.values())


def main() -> None:
    print("Starting mission data update...")

    launches = get_launches()
    payloads = get_gcat_payloads()
    missions = remove_duplicates(launches + payloads)

    if not missions:
        raise RuntimeError(
            "No missions were downloaded. "
            "missions.json was not changed."
        )

    missions.sort(
        key=lambda mission: mission.get("date", ""),
        reverse=True,
    )

    result = {
        "generated_at": (
            datetime.now(timezone.utc)
            .replace(microsecond=0)
            .isoformat()
            .replace("+00:00", "Z")
        ),
        "sources": [
            "Launch Library 2",
            "GCAT · Jonathan McDowell",
        ],
        "missions": missions,
    }

    OUTPUT_FILE.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    OUTPUT_FILE.write_text(
        json.dumps(
            result,
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    print(
        f"Wrote {len(missions):,} records to "
        f"{OUTPUT_FILE}"
    )


if __name__ == "__main__":
    main()
