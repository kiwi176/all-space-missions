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
    ".spacex.com",
    ".rocketlabcorp.com",
    ".rocketlabusa.com",
    ".ulalaunch.com",
    ".blueorigin.com",
    ".arianespace.com",
)

OFFICIAL_ARCHIVES = {
    "spacex": {
        "agency": "SpaceX",
        "url": "https://www.spacex.com/launches",
    },
    "rocketlab": {
        "agency": "Rocket Lab",
        "url": "https://rocketlabcorp.com/missions/launches/",
    },
    "unitedlaunchalliance": {
        "agency": "United Launch Alliance",
        "url": "https://www.ulalaunch.com/missions",
    },
    "blueorigin": {
        "agency": "Blue Origin",
        "url": "https://www.blueorigin.com/missions",
    },
    "isro": {
        "agency": "ISRO",
        "url": "https://www.isro.gov.in/ISRO_EN/SpacecraftMissions.html",
    },
    "chinanationalspaceadministration": {
        "agency": "CNSA",
        "url": "https://www.cnsa.gov.cn/english/",
    },
    "jaxa": {
        "agency": "JAXA",
        "url": "https://www.jaxa.jp/projects/index_e.html",
    },
    "europeanspaceagency": {
        "agency": "ESA",
        "url": "https://www.esa.int/Science_Exploration/Space_Science",
    },
    "arianespace": {
        "agency": "Arianespace",
        "url": "https://www.arianespace.com/",
    },
    "roscosmos": {
        "agency": "Roscosmos",
        "url": "https://www.roscosmos.ru/",
    },
    "koreaaerospaceinstitute": {
        "agency": "KARI",
        "url": "https://www.kari.re.kr/eng/",
    },
}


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
            name = (
                attributes.get("name") or ""
            ).lower()

            if name == "description":
                self.meta_description = (
                    attributes.get("content") or ""
                ).strip()

        if tag.lower() == "p":
            self.in_paragraph = True
            self.current = []

    def handle_endtag(self, tag: str) -> None:
        if (
            tag.lower() == "p"
            and self.in_paragraph
        ):
            text = clean_text(
                " ".join(self.current)
            )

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
    return re.sub(
        r"[^a-z0-9]+",
        "",
        value.lower(),
    )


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
            with urlopen(
                request,
                timeout=timeout,
            ) as response:
                return response.read()

        except HTTPError as error:
            if error.code not in {
                429,
                500,
                502,
                503,
                504,
            }:
                raise

            retry_after = error.headers.get(
                "Retry-After"
            )

            try:
                wait_seconds = int(
                    retry_after
                )
            except (
                TypeError,
                ValueError,
            ):
                wait_seconds = 10 * (
                    attempt + 1
                )

            print(
                f"HTTP {error.code}. "
                f"Retrying in {wait_seconds} seconds..."
            )

            time.sleep(
                min(wait_seconds, 60)
            )

    raise RuntimeError(
        f"Could not download: {url}"
    )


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

    return json.loads(
        content.decode("utf-8")
    )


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
        "https://ll.thespacedevs.com/"
        "2.3.0/launches/?"
        + urlencode(parameters)
    )


def load_official_sources() -> dict:
    if not SOURCES_FILE.exists():
        return {}

    try:
        raw = json.loads(
            SOURCES_FILE.read_text(
                encoding="utf-8"
            )
        )
    except (
        OSError,
        json.JSONDecodeError,
    ):
        return {}

    return {
        normalise(name): details
        for name, details in raw.items()
    }


def save_official_sources(
    sources: dict,
) -> None:
    DATA_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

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


def provider_archive(
    provider_name: str,
) -> dict | None:
    provider_key = normalise(
        provider_name
    )

    for known_name, archive in (
        OFFICIAL_ARCHIVES.items()
    ):
        known_key = normalise(
            known_name
        )

        if (
            known_key in provider_key
            or provider_key in known_key
        ):
            return archive

    return None


def is_launch_only_record(
    name: str,
    mission_type: str,
) -> bool:
    lowered = name.lower()

    if (
        mission_type.lower()
        == "government/top secret"
    ):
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


def should_skip_record(
    mission_name: str,
    mission_type: str,
    description: str,
) -> bool:
    text = (
        f"{mission_name} "
        f"{mission_type} "
        f"{description}"
    ).lower()

    blocked_terms = (
        "government/top secret",
        "government / top secret",
        "military",
        "national security",
        "reconnaissance",
        "spy satellite",
        "early warning",
        "defense payload",
        "defence payload",
        "classified payload",
        "confidential customer",
        "undisclosed customer",
        "customer identities were not publicly announced",
        "payload identities were not publicly announced",
        "space force",
        "nrol-",
        "ussf-",
        "yaogan",
        "kosmos",
        "tundra",
        "eks ",
        "glonass",
        "russian space forces",
    )

    return any(
        term in text
        for term in blocked_terms
    )


def wikidata_official_source(
    mission_name: str,
    agency_name: str,
) -> dict | None:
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
            for item in search.get(
                "search",
                [],
            )
            if normalise(
                item.get("label", "")
            )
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
        ).get(
            "entities",
            {},
        )

        for entity in entities.values():
            claims = entity.get(
                "claims",
                {},
            )

            for claim in claims.get(
                "P856",
                [],
            ):
                value = (
                    claim.get(
                        "mainsnak",
                        {},
                    )
                    .get(
                        "datavalue",
                        {},
                    )
                    .get(
                        "value"
                    )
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
            f"Wikidata lookup failed for "
            f"{mission_name}: {error}"
        )

    return None


def wikipedia_description(
    mission_name: str,
) -> dict | None:
    try:
        title = mission_name.replace(
            " ",
            "_",
        )

        url = (
            "https://en.wikipedia.org/"
            "api/rest_v1/page/summary/"
            + title
        )

        data = download_json(
            url,
            timeout=8,
            retries=1,
        )

        description = str(
            data.get("extract") or ""
        ).strip()

        page_url = str(
            data.get(
                "content_urls",
                {},
            )
            .get(
                "desktop",
                {},
            )
            .get(
                "page",
                "",
            )
        )

        if description and page_url:
            return {
                "agency": (
                    "Wikipedia (fallback)"
                ),
                "url": page_url,
                "description": description,
            }

    except Exception:
        return None

    return None


def get_page_description(
    url: str,
) -> str:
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


def resolve_source(
    mission_name: str,
    mission: dict,
    provider_name: str,
    known_sources: dict,
) -> dict | None:
    known = known_sources.get(
        normalise(mission_name)
    )

    if known:
        return known

    for candidate in (
        mission.get(
            "info_urls",
            [],
        )
        or []
    ):
        if (
            isinstance(candidate, str)
            and is_official_url(candidate)
        ):
            return {
                "agency": (
                    provider_name
                    or "Official agency"
                ),
                "url": candidate,
            }

    return None


def get_missions() -> list[dict]:
    print(
        "Discovering completed missions "
        "from Launch Library 2..."
    )

    data = download_json(
        launch_library_url()
    )

    known_sources = (
        load_official_sources()
    )

    missions = []
    wikidata_lookups = 0
    wikipedia_lookups = 0

    for launch in data.get(
        "results",
        [],
    ):
        mission = (
            launch.get("mission")
            or {}
        )

        mission_name = str(
            mission.get("name")
            or ""
        ).strip()

        mission_type = str(
            mission.get("type")
            or ""
        ).strip()

        launch_date = launch.get(
            "net"
        )

        description = str(
            mission.get(
                "description"
            )
            or ""
        ).strip()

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

        if should_skip_record(
            mission_name,
            mission_type,
            description,
        ):
            print(
                f"Skipping government or "
                f"restricted mission: "
                f"{mission_name}"
            )
            continue

        status = (
            launch.get("status")
            or {}
        )

        status_name = str(
            status.get(
                "name",
                "",
            )
        ).lower()

        status_abbrev = str(
            status.get(
                "abbrev",
                "",
            )
        ).lower()

        completed = (
            status_abbrev
            in {
                "success",
                "failure",
                "partial failure",
            }
            or "successful"
            in status_name
            or status_name == "failure"
            or "partial failure"
            in status_name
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

        source = resolve_source(
            mission_name,
            mission,
            provider_name,
            known_sources,
        )

        archive = provider_archive(
            provider_name
        )

        source_name = (
            "Launch Library 2 catalogue"
        )
        source_url = launch.get(
            "url",
            "",
        )
        status_value = (
            "catalogue_description"
        )

        if source:
            try:
                official_description = (
                    get_page_description(
                        source["url"]
                    )
                )
            except Exception as error:
                print(
                    f"Could not read official "
                    f"page for {mission_name}: "
                    f"{error}"
                )
                official_description = ""

            if official_description:
                description = official_description
                source_name = source.get(
                    "agency",
                    "Official agency",
                )
                source_url = source["url"]
                status_value = (
                    "official_description"
                )

        if (
            status_value
            == "catalogue_description"
            and wikidata_lookups
            < WIKIDATA_LOOKUPS_PER_RUN
        ):
            wikidata_lookups += 1

            discovered = (
                wikidata_official_source(
                    mission_name,
                    provider_name,
                )
            )

            if discovered:
                known_sources[
                    normalise(mission_name)
                ] = discovered

                try:
                    official_description = (
                        get_page_description(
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
                    source_url = discovered[
                        "url"
                    ]
                    status_value = (
                        "official_description"
                    )

        if (
            status_value
            == "catalogue_description"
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
                source_url = fallback[
                    "url"
                ]
                status_value = (
                    "wikipedia_fallback"
                )

        if not description:
            continue

        if (
            status_value
            == "catalogue_description"
            and archive
        ):
            source_name = (
                f"{archive['agency']} "
                "official mission archive"
            )
            source_url = archive["url"]

        pad = (
            launch.get("pad")
            or {}
        )

        country = (
            pad.get("country")
            or {}
        )

        missions.append(
            {
                "id": (
                    "mission:"
                    + str(
                        launch.get(
                            "id",
                            "",
                        )
                    )
                ),
                "name": mission_name,
                "date": launch_date[:10],
                "country": country.get(
                    "name",
                    "",
                ),
                "agency": (
                    (
                        source.get(
                            "agency",
                            "",
                        )
                        if source
                        else ""
                    )
                    or (
                        archive.get(
                            "agency",
                            "",
                        )
                        if archive
                        else ""
                    )
                    or provider_name
                ),
                "description": description,
                "mission_type": mission_type,
                "kind": (
                    "Scientific / historical"
                ),
                "source": source_name,
                "official_url": source_url,
                "url": launch.get(
                    "url",
                    "",
                ),
                "image": "",
                "status": status_value,
            }
        )

    print(
        f"Collected {len(missions):,} "
        "public missions."
    )

    save_official_sources(
        known_sources
    )

    return missions


def load_manual_records() -> list[dict]:
    if not OUTPUT_FILE.exists():
        return []

    try:
        data = json.loads(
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

    for record in data.get(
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
        record_id = record.get(
            "id"
        )

        if record_id:
            unique[record_id] = record

    return list(
        unique.values()
    )


def main() -> None:
    manual_records = (
        load_manual_records()
    )

    downloaded_missions = (
        get_missions()
    )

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
            "Official agency pages",
            "Official provider archives",
            "Wikidata",
            "Wikipedia",
            "Launch Library 2 catalogue",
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
        f"Wrote {len(missions):,} "
        f"public mission records to "
        f"{OUTPUT_FILE}"
    )


if __name__ == "__main__":
    main()
