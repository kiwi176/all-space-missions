from __future__ import annotations

import csv
import io
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_FILE = ROOT / "data" / "missions.json"

LAUNCH_LIBRARY_URL = (
    "https://ll.thespacedevs.com/2.3.0/launches/"
    "?limit=100&mode=list&ordering=-net"
)

GCAT_URL = "https://planet4589.org/space/gcat/tsv/cat/psatcat.tsv"

USER_AGENT = "all-space-missions-github-action/1.0"


def download(url: str) -> bytes:
    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "*/*",
        },
    )

    for attempt in range(6):
        try:
            with urlopen(request, timeout=60) as response:
                return response.read()

        except HTTPError as error:
            # Retry temporary rate-limit and server errors.
            if error.code not in {429, 500, 502, 503, 504}:
                raise

            retry_after = error.headers.get("Retry-After")

            try:
                wait_seconds = int(retry_after)
            except (TypeError, ValueError):
                wait_seconds = min(120, 10 * (attempt + 1))

            print(
                f"Request returned HTTP {error.code}. "
                f"Waiting {wait_seconds} seconds before retrying..."
            )

            time.sleep(wait_seconds)

    raise RuntimeError(
        f"Could not download {url} after several attempts"
    )


def download_json(url: str) -> dict:
    content = download(url)
    return json.loads(content.decode("utf-8"))


def get_launches() -> list[dict]:
    missions = []
    url = LAUNCH_LIBRARY_URL

    for page_number in range(1, 201):
        if not url:
            break

        print(f"Downloading Launch Library page {page_number}...")

        data = download_json(url)

        for launch in data.get("results", []):
            launch_id = launch.get("id")
            launch_name = launch.get("name")
            network_time = launch.get("net")

            if not launch_id or not launch_name or not network_time:
                continue

            try:
                launch_date = datetime.fromisoformat(
                    network_time.replace("Z", "+00:00")
                )
            except ValueError:
                continue

            # Do not include future planned launches.
            if launch_date > datetime.now(timezone.utc):
                continue

            status = (launch.get("status") or {}).get("name", "")

            # Keep completed launches only.
            if status not in {
                "Success",
                "Failure",
                "Partial Failure",
            }:
                continue

            mission = launch.get("mission") or {}
            pad = launch.get("pad") or {}
            country = pad.get("country") or {}
            provider = launch.get("launch_service_provider") or {}
            image = launch.get("image") or {}

            missions.append(
                {
                    "id": f"ll:{launch_id}",
                    "name": mission.get("name") or launch_name,
                    "date": network_time[:10],
                    "country": country.get("name", ""),
                    "agency": provider.get("name", ""),
                    "description": mission.get("description")
                    or launch_name,
                    "kind": "Launch record",
                    "source": "Launch Library 2",
                    "url": launch.get("url", ""),
                    "image": image.get("thumbnail_url", "")
                    or image.get("image_url", ""),
                }
            )

        url = data.get("next")

        # Avoid making requests too quickly.
        if url:
            time.sleep(2)

    return missions


def get_gcat_payloads() -> list[dict]:
    print("Downloading GCAT payload catalogue...")

    raw = download(GCAT_URL).decode(
        "utf-8",
        errors="replace",
    )

    lines = raw.splitlines()

    header_line = None

    for line in lines:
        cleaned_line = line.lstrip("# ").strip()

        if cleaned_line.startswith("JCAT\t"):
            header_line = cleaned_line
            break

    if not header_line:
        raise RuntimeError("Could not find the GCAT header")

    data_lines = [
        line
        for line in lines
        if line and not line.startswith("#")
    ]

    table_text = header_line + "\n" + "\n".join(data_lines)

    rows = csv.DictReader(
        io.StringIO(table_text),
        delimiter="\t",
    )

    payloads = []

    for row in rows:
        jcat = (row.get("JCAT") or "").strip()
        object_type = (row.get("Type") or "").strip()

        # GCAT types beginning with P represent payloads.
        if not jcat or not object_type.startswith("P"):
            continue

        payloads.append(
            {
                "id": f"gcat:{jcat}",
                "name": (
                    row.get("Name")
                    or jcat
                ).strip(),
                "date": (row.get("LDate") or "").strip(),
                "country": (row.get("State") or "").strip(),
                "agency": (row.get("Owner") or "").strip(),
                "description": (row.get("PL Name") or "").strip(),
                "kind": "Spacecraft / payload",
                "source": "GCAT · Jonathan McDowell",
                "url": (
                    "https://planet4589.org/space/gcat/index.html"
                ),
                "image": "",
            }
        )

    return payloads


def remove_duplicates(records: list[dict]) -> list[dict]:
    unique_records = {}

    for record in records:
        record_id = record.get("id")

        if record_id:
            unique_records[record_id] = record

    return list(unique_records.values())


def main() -> None:
    print("Starting mission data update...")

    launches = get_launches()
    print(f"Downloaded {len(launches):,} completed launches.")

    payloads = get_gcat_payloads()
    print(f"Downloaded {len(payloads):,} spacecraft and payload records.")

    missions = remove_duplicates(launches + payloads)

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
