from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_FILE = ROOT / "data" / "missions.json"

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
        "mode": "normal",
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
            "Accept": "application/json",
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
    content = download(url)
    return json.loads(content.decode("utf-8"))


def get_missions() -> list[dict]:
    print("Downloading described space missions...")

    data = download_json(launch_library_url())
    missions = []
    skipped = 0

    for launch in data.get("results", []):
        launch_id = launch.get("id")
        launch_date = launch.get("net")
        mission = launch.get("mission") or {}

        mission_name = (
            mission.get("name") or ""
        ).strip()

        mission_description = (
            mission.get("description") or ""
        ).strip()

        mission_type = (
            mission.get("type") or ""
        ).strip()

        # Keep only real missions with descriptions and types.
        if not mission_name:
            skipped += 1
            continue

        if not mission_description:
            skipped += 1
            continue

        if not mission_type:
            skipped += 1
            continue

        if not launch_date:
            skipped += 1
            continue

        try:
            parsed_date = datetime.fromisoformat(
                launch_date.replace("Z", "+00:00")
            )
        except ValueError:
            skipped += 1
            continue

        if parsed_date > datetime.now(timezone.utc):
            skipped += 1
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
            skipped += 1
            continue

        provider = launch.get("launch_service_provider") or {}
        pad = launch.get("pad") or {}
        country = pad.get("country") or {}
        mission_image = mission.get("image") or {}

        missions.append(
            {
                "id": f"mission:{launch_id}",
                "name": mission_name,
                "date": launch_date[:10],
                "country": country.get("name", ""),
                "agency": provider.get("name", ""),
                "description": mission_description,
                "mission_type": mission_type,
                "kind": "Scientific / historical",
                "source": "Launch Library 2",
                "url": launch.get("url", ""),
                "image": (
                    mission_image.get("thumbnail_url", "")
                    or mission_image.get("image_url", "")
                ),
            }
        )

    print(f"Found {len(missions):,} described missions.")
    print(f"Skipped {skipped:,} incomplete or unclassified records.")

    return missions


def remove_duplicates(records: list[dict]) -> list[dict]:
    unique_records = {}

    for record in records:
        record_id = record.get("id")

        if record_id:
            unique_records[record_id] = record

    return list(unique_records.values())


def main() -> None:
    print("Starting mission data update...")

    missions = remove_duplicates(get_missions())

    if not missions:
        raise RuntimeError(
            "No classified missions were found. "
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
        f"Wrote {len(missions):,} classified mission records to "
        f"{OUTPUT_FILE}"
    )


if __name__ == "__main__":
    main()
