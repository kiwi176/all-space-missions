from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
OUTPUT_FILE = DATA_DIR / "missions.json"
SOURCES_FILE = DATA_DIR / "official_sources.json"

USER_AGENT = "all-space-missions-github-action/1.0"
WIKIDATA_LOOKUPS_PER_RUN = 8
WIKIPEDIA_LOOKUPS_PER_RUN = 12

OFFICIAL_DOMAINS = (
    ".nasa.gov",
    ".esa.int",
    ".isro.gov.in",
    ".cnsa.gov.cn",
    ".cas.cn",
    ".nssc.ac.cn",
    ".jaxa.jp",
    ".asi.it",
    ".cnes.fr",
    ".dlr.de",
    ".kari.re.kr",
    ".mbrsc.ae",
    ".roscosmos.ru",
    ".iki.cosmos.ru",
)


class DescriptionParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.meta_description = ""
        self.paragraphs: list[str] = []
        self.in_paragraph = False
        self.current: list[str] = []

    def handle_starttag(
        self,
        tag: str,
        attrs: list[tuple[str, str | None]],
    ) -> None:
        attributes = dict(attrs)

        if tag.lower() == "meta":
            name = (attributes.get("name") or "").lower()

            if name == "description":
                self.meta_description = (
                    attributes.get("content") or ""
                ).strip()

        if tag.lower() == "p":
            self.in_paragraph = True
            self.current = []

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "p" and self.in_paragraph:
            text = clean_text(" ".join(self.current))

            if len(text) >= 80:
                self.paragraphs.append(text)

            self.in_paragraph = False
            self.current = []

    def handle_data(self, data: str) -> None:
        if self.in_paragraph:
            self.current.append(data)


def clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def normalise(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.lower())


def download(
    url: str,
    accept: str = "*/*",
    timeout: int = 30,
    retries: int = 3,
) -> bytes:
    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": accept,
        },
    )

    for attempt in range(retries):
        try:
            with urlopen(request, timeout=timeout) as response:
                return response.read()

        except HTTPError as error:
            if error.code not in {429, 500, 502, 503, 504}:
                raise

            retry_after = error.headers.get("Retry-After")

            try:
                wait_seconds = int(retry_after)
            except (TypeError, ValueError):
                wait_seconds = 10 * (attempt + 1)

            time.sleep(min(wait_seconds, 60))

    raise RuntimeError(f"Could not download: {url}")


def download_json(
    url: str,
    timeout: int = 30,
    retries: int = 3,
) -> dict:
    content = download(
        url,
        "application/json",
        timeout=timeout,
        retries=retries,
    )

    return json.loads(content.decode("utf-8"))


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
        "https://ll.thespacedevs.com/2.3.0/launches/?"
        + urlencode(parameters)
    )


def load_official_sources() -> dict[str, dict[str, str]]:
    if not SOURCES_FILE.exists():
        return {}

    raw = json.loads(
        SOURCES_FILE.read_text(encoding="utf-8")
    )

    return {
        normalise(name): details
        for name, details in raw.items()
    }


def save_official_sources(
    sources: dict[str, dict[str, str]],
) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    SOURCES_FILE.write_text(
        json.dumps(
            dict(sorted(sources.items())),
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def is_official_url(url: str) -> bool:
    try:
        hostname = (
            urlparse(url).hostname or ""
        ).lower()

    except ValueError:
        return False

    return any(
        hostname == domain.lstrip(".")
        or hostname.endswith(domain)
        for domain in OFFICIAL_DOMAINS
    )


def wikidata_official_source(
    mission_name: str,
    agency_name: str,
) -> dict[str, str] | None:
    """Find an official agency URL through Wikidata."""

    try:
        search_url = (
            "https://www.wikidata.org/w/api.php?"
            + urlencode(
                {
                    "action": "wbsearchentities",
                    "search": mission_name,
                    "language": "en",
                    "format": "json",
                    "limit": "5",
                }
            )
        )

        search = download_json(
            search_url,
            timeout=8,
            retries=1,
        )

        matches = [
            item
            for item in search.get("search", [])
            if normalise(item.get("label", ""))
            == normalise(mission_name)
        ]

        if not matches:
            return None

        ids = "|".join(
            item["id"]
            for item in matches
        )

        entity_url = (
            "https://www.wikidata.org/w/api.php?"
            + urlencode(
                {
                    "action": "wbgetentities",
                    "ids": ids,
                    "props": "claims",
                    "format": "json",
                }
            )
        )

        entities = download_json(
            entity_url,
            timeout=8,
            retries=1,
        ).get("entities", {})

        for entity in entities.values():
            claims = entity.get("claims", {})

            for claim in claims.get("P856", []):
                value = (
                    claim.get("mainsnak", {})
                    .get("datavalue", {})
                    .get("value")
                )

                if (
                    isinstance(value, str)
                    and is_official_url(value)
                ):
                    return {
                        "agency": (
                            agency_name
                            or "Official agency"
                        ),
                        "url": value,
                    }

    except Exception as error:
        print(
            f"Official-source lookup failed for "
            f"{mission_name}: {error}"
        )

    return None


def wikipedia_description(
    mission_name: str,
) -> dict[str, str] | None:
    """Use Wikipedia only as a fallback."""

    try:
        title = mission_name.replace(" ", "_")

        summary_url = (
            "https://en.wikipedia.org/api/rest_v1/"
            "page/summary/"
            + title
        )

        summary = download_json(
            summary_url,
            timeout=8,
            retries=1,
        )

        description = str(
            summary.get("extract") or ""
        ).strip()

        page_url = str(
            summary.get("content_urls", {})
            .get("desktop", {})
            .get("page", "")
        )

        if description and page_url:
            return {
                "agency": "Wikipedia (fallback)",
                "url": page_url,
                "description": description,
            }

    except Exception:
        return None

    return None


def is_launch_only_record(
    name: str,
    mission_type: str,
) -> bool:
    lowered = name.lower()

    if mission_type.lower() == "government/top secret":
        return True

    if re.fullmatch(
        r"\d+ satellites?",
        lowered,
    ):
        return True

    launch_only_terms = (
        "rideshare",
        "transporter",
        "bandwagon",
        "amazon leo",
        "starlink group",
        "usssf-",
        "nrol-",
        "yaogan",
        "kosmos",
        "satnet leo group",
        "spacesail polar group",
    )

    return any(
        term in lowered
        for term in launch_only_terms
    )


def resolve_official_source(
    mission_name: str,
    mission: dict,
    agency_name: str,
    known_sources: dict[str, dict[str, str]],
) -> dict[str, str] | None:
    known = known_sources.get(
        normalise(mission_name)
    )

    if known:
        return known

    for candidate in (
        mission.get("info_urls", []) or []
    ):
        if (
            isinstance(candidate, str)
            and is_official_url(candidate)
        ):
            return {
                "agency": (
                    agency_name
                    or "Official agency"
                ),
                "url": candidate,
            }

    return None


def get_official_description(url: str) -> str:
    parser = DescriptionParser()

    content = download(
        url,
        "text/html,*/*",
        timeout=15,
        retries=1,
    )

    parser.feed(
        content.decode(
            "utf-8",
            errors="replace",
        )
    )

    if parser.meta_description:
        return parser.meta_description

    return " ".join(
        parser.paragraphs[:2]
    ).strip()


def get_missions() -> list[dict]:
    print(
        "Discovering completed missions "
        "from Launch Library 2..."
    )

    data = download_json(
        launch_library_url()
    )

    official_sources = load_official_sources()

    missions = []
    pending = 0
    wikidata_lookups = 0
    wikipedia_lookups = 0

    for launch in data.get("results", []):
        mission = launch.get("mission") or {}

        mission_name = str(
            mission.get("name") or ""
        ).strip()

        mission_type = str(
            mission.get("type") or ""
        ).strip()

        launch_date = launch.get("net")

        if (
            not mission_name
            or not mission_type
            or not launch_date
        ):
            continue

        if is_launch_only_record(
            mission_name,
            mission_type,
        ):
            continue

        status = launch.get("status") or {}

        status_name = str(
            status.get("name", "")
        ).lower()

        status_abbrev = str(
            status.get("abbrev", "")
        ).lower()

        completed = (
            status_abbrev
            in {
                "success",
                "failure",
                "partial failure",
            }
            or "successful" in status_name
            or status_name == "failure"
            or "partial failure" in status_name
        )

        if not completed:
            continue

        provider = (
            launch.get(
                "launch_service_provider"
            )
            or {}
        )

        provider_name = provider.get(
            "name",
            "",
        )

        source = resolve_official_source(
            mission_name,
            mission,
            provider_name,
            official_sources,
        )

        launch_library_description = str(
            mission.get("description") or ""
        ).strip()

        description = launch_library_description
        source_name = (
            "Launch Library 2"
            " (official verification pending)"
        )
        official_url = ""
        record_status = (
            "official_description_pending"
        )

        if source:
            try:
                official_description = (
                    get_official_description(
                        source["url"]
                    )
                )

            except Exception as error:
                print(
                    f"Could not read official page "
                    f"for {mission_name}: {error}"
                )
                official_description = ""

            if official_description:
                description = official_description
                source_name = source.get(
                    "agency",
                    "Official agency",
                )
                official_url = source["url"]
                record_status = (
                    "official_description"
                )

        if (
            not official_url
            and wikidata_lookups
            < WIKIDATA_LOOKUPS_PER_RUN
        ):
            wikidata_lookups += 1

            discovered = wikidata_official_source(
                mission_name,
                provider_name,
            )

            if discovered:
                official_sources[
                    normalise(mission_name)
                ] = discovered

                source = discovered

                try:
                    official_description = (
                        get_official_description(
                            discovered["url"]
                        )
                    )

                except Exception:
                    official_description = ""

                if official_description:
                    description = official_description
                    source_name = discovered[
                        "agency"
                    ]
                    official_url = discovered[
                        "url"
                    ]
                    record_status = (
                        "official_description"
                    )

        if (
            not official_url
            and wikipedia_lookups
            < WIKIPEDIA_LOOKUPS_PER_RUN
        ):
            wikipedia_lookups += 1

            fallback = wikipedia_description(
                mission_name
            )

            if fallback:
                description = fallback[
                    "description"
                ]
                source_name = fallback[
                    "agency"
                ]
                official_url = fallback[
                    "url"
                ]
                record_status = (
                    "wikipedia_fallback"
                )

        if not description:
            pending += 1
            continue

        pad = launch.get("pad") or {}
        country = pad.get("country") or {}

        missions.append(
            {
                "id": (
                    f"mission:"
                    f"{launch.get('id')}"
                ),
                "name": mission_name,
                "date": launch_date[:10],
                "country": country.get(
                    "name",
                    "",
                ),
                "agency": (
                    (
                        source.get("agency")
                        if source
                        else ""
                    )
                    or provider.get(
                        "name",
                        "",
                    )
                ),
                "description": description,
                "mission_type": mission_type,
                "kind": (
                    "Scientific / historical"
                ),
                "source": source_name,
                "official_url": official_url,
                "url": launch.get(
                    "url",
                    "",
                ),
                "image": "",
                "status": record_status,
            }
        )

    print(
        f"Added {len(missions):,} missions "
        "with available descriptions."
    )

    print(
        f"Left {pending:,} missions pending "
        "official-source mapping."
    )

    save_official_sources(
        official_sources
    )

    return missions


def load_manual_records() -> list[dict]:
    if not OUTPUT_FILE.exists():
        return []

    try:
        previous = json.loads(
            OUTPUT_FILE.read_text(
                encoding="utf-8"
            )
        )

    except (
        OSError,
        json.JSONDecodeError,
    ):
        return []

    records = []

    for record in previous.get(
        "missions",
        [],
    ):
        record_id = str(
            record.get("id", "")
        )

        if record_id.startswith(
            (
                "mission:",
                "ll:",
                "gcat:",
            )
        ):
            continue

        records.append(record)

    return records


def remove_duplicates(
    records: list[dict],
) -> list[dict]:
    unique: dict[str, dict] = {}

    for record in records:
        if record.get("id"):
            unique[record["id"]] = record

    return list(unique.values())


def main() -> None:
    manual_records = load_manual_records()
    downloaded_missions = get_missions()

    missions = remove_duplicates(
        manual_records
        + downloaded_missions
    )

    if not missions:
        raise RuntimeError(
            "No missions were produced. "
            "missions.json was not changed."
        )

    missions.sort(
        key=lambda mission: mission.get(
            "date",
            "",
        ),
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
            "Official agency mission pages",
            "Wikidata",
            "Wikipedia",
        ],
        "missions": missions,
    }

    DATA_DIR.mkdir(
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
        f"Wrote {len(missions):,} mission "
        f"records to {OUTPUT_FILE}"
    )


if __name__ == "__main__":
    main()
