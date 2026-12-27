import tomllib
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

OFFICIAL_HOST = "www.legislation.qld.gov.au"
OFFICIAL_SITE = f"https://{OFFICIAL_HOST}"
COPYRIGHT_URL = f"{OFFICIAL_SITE}/copyright"
LICENCE_URL = "https://creativecommons.org/licenses/by/4.0/"
COPYRIGHT = "© The State of Queensland (Office of the Queensland Parliamentary Counsel)"


class IngestionError(ValueError):
    """An actionable input, retrieval, or validation problem."""


class ActSource(BaseModel, frozen=True, extra="forbid"):
    key: str = Field(pattern=r"^[a-z][a-z0-9-]{0,49}$")
    official_id: str = Field(pattern=r"^act-\d{4}-\d{3,4}$")
    title: str = Field(min_length=1, max_length=250)
    minimum_sections: int = Field(default=1, ge=1)
    required_section_schedules: tuple[str, ...] = ()

    def xml_url(self, on: date | None = None) -> str:
        path = f"/view/whole/xml/inforce/{on or 'current'}/{self.official_id}"
        return OFFICIAL_SITE + path

    def html_url(self, on: date | None = None) -> str:
        path = f"/view/whole/html/inforce/{on or 'current'}/{self.official_id}"
        return OFFICIAL_SITE + path


def load_sources(manifest: Path | None = None) -> dict[str, ActSource]:
    manifest = manifest or Path(__file__).with_name("sources.toml")
    with manifest.open("rb") as stream:
        data = tomllib.load(stream)
    acts = [ActSource.model_validate(row) for row in data.get("acts", [])]
    registry = {act.key: act for act in acts}
    if (
        not registry
        or len(registry) != len(acts)
        or len({a.official_id for a in acts}) != len(acts)
    ):
        raise IngestionError(
            "The source registry must have unique keys and official Act IDs"
        )
    return registry


def source_date(url: str, source: ActSource) -> date | None:
    """Check the exact public XML rendition route before using it."""
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise IngestionError("Invalid official source URL") from exc
    if (
        parts.scheme != "https"
        or parts.netloc != OFFICIAL_HOST
        or parts.query
        or parts.fragment
    ):
        raise IngestionError(
            "Expected an HTTPS URL on the official Queensland Legislation host"
        )
    path = parts.path.split("/")
    if (
        len(path) != 7
        or path[:5] != ["", "view", "whole", "xml", "inforce"]
        or path[6] != source.official_id
    ):
        raise IngestionError(f"Expected a whole-Act XML URL for {source.official_id}")
    if path[5] == "current":
        return None
    try:
        day = date.fromisoformat(path[5])
        if day.isoformat() == path[5]:
            return day
    except ValueError:
        pass
    raise IngestionError("The point-in-time URL date must use YYYY-MM-DD")


def attribution(downloaded_on: date) -> str:
    full_date = f"{downloaded_on.day} {downloaded_on:%B %Y}"
    return (
        f"Based on content from the Queensland Legislation website at {full_date}. "
        "For the latest information on Queensland Government legislation please go to "
        f"{OFFICIAL_SITE}."
    )
