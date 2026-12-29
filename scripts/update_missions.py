from __future__ import annotations

import json
import csv
import io
from datetime import datetime, timezone
from pathlib import Path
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

    with urlopen(request, timeout=60) as response:
        return response.read()


def download_json(url: str) -> dict:
    return json.loads(download(url).decode("utf-8"))


def get_launches() -> list[dict]:
    missions = []
    url = LAUNCH_LIBRARY_URL
    seen_ids = set()

    for _ in range(200):
        if not url:
            break

        data = download_json(url)

        for launch in data.get("results", []):
            launch_id = launch.get("id")
            name = launch.get("name")
            net = launch.get("net")

            if not launch_id or not name or not net:
                continue

            try:
                launch_date = datetime.fromisoformat(
                    net.replace("Z", "+00:00")
                )
            except ValueError:
                continue

            # Exclude future planned launches.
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

            missions.append(
                {
                    "id": f"ll:{launch_id}",
                    "name": mission.get("name") or name,
                    "date": net[:10],
                    "country": country.get("name", ""),
                    "agency": (
                        launch.get("launch_service_provider") or {}
                    ).get("name", ""),
                    "description": mission.get("description") or name,
                    "kind": "Launch record",
                    "source": "Launch Library 2",
                    "url": launch.get("url", ""),
                    "image": (
                        launch.get("image") or {}
                    ).get("thumbnail_url", ""),
                }
            )

            seen_ids.add(launch_id)

        url = data.get("next")

    return missions


def get_gcat_payloads() -> list[dict]:
    raw = download(GCAT_URL).decode("utf-8", errors="replace")

    header_line = None
    for line in raw.splitlines():
        if line.lstrip("# ").startswith("JCAT\t"):
            header_line = line.lstrip("# ")
            break

    if not header_line:
        raise RuntimeError("Could not find the GCAT header")

    rows = csv.DictReader(
        io.StringIO(
            header_line
            + "\n"
            + "\n".join(
                line
                for line in raw.splitlines()
                if not line.startswith("#")
            )
        ),
        delimiter="\t",
    )

    payloads = []

    for row in rows:
        jcat = (row.get("JCAT") or "").strip()
        object_type = (row.get("Type") or "").strip()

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
                "url": "https://planet4589.org/space/gcat/index.html",
                "image": "",
            }
        )

    return payloads


def remove_duplicates(records: list[dict]) -> list[dict]:
    unique = {}

    for record in records:
        record_id = record.get("id")
        if record_id:
            unique[record_id] = record

    return list(unique.values())


def main() -> None:
    launches = get_launches()
    payloads = get_gcat_payloads()

    missions = remove_duplicates(launches + payloads)

    missions.sort(
        key=lambda item: item.get("date", ""),
        reverse=True,
    )

    result = {
        "generated_at": datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z"),
        "sources": [
            "Launch Library 2",
            "GCAT · Jonathan McDowell",
        ],
        "missions": missions,
    }

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)

    OUTPUT_FILE.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    print(f"Wrote {len(missions):,} missions to {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
