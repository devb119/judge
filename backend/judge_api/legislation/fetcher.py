import asyncio
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser

import httpx2

from judge_api.legislation.sources import (
    OFFICIAL_SITE,
    ActSource,
    IngestionError,
    source_date,
)

AGENT = "JUDGE-Research/0.1"
MAX_XML = 32 * 1024 * 1024
RETRYABLE = {429, 500, 502, 503, 504}
XML_TYPES = {"application/xml", "text/xml", "application/octet-stream"}


@dataclass(frozen=True)
class Original:
    content: bytes
    source_url: str
    retrieved_at: datetime
    downloaded_on: date
    method: str


def read_local(
    source: ActSource, file: Path, url: str, downloaded_on: date
) -> Original:
    source_date(url, source)
    if file.suffix.lower() != ".xml" or not file.is_file():
        raise IngestionError("Expected a local official XML file")
    with file.open("rb") as stream:
        content = stream.read(MAX_XML + 1)
    if not 0 < len(content) <= MAX_XML:
        raise IngestionError("Expected a nonempty official XML file of at most 32 MiB")
    now = datetime.now(UTC)
    if downloaded_on > now.astimezone(timezone(timedelta(hours=10))).date():
        raise IngestionError("The original download date cannot be in the future")
    return Original(content, url, now, downloaded_on, "manual")


def retry_delay(value: str | None, attempt: int) -> float:
    if not value:
        return float(2**attempt)
    if value.isascii() and value.isdecimal():
        return float(int(value)) if len(value) <= 3 else 601.0
    try:
        after = parsedate_to_datetime(value)
        if after.tzinfo is not None:
            return max(0.0, (after - datetime.now(UTC)).total_seconds())
    except (ValueError, OverflowError):
        pass
    return float(2**attempt)


class Fetcher:
    def __init__(self, client: httpx2.AsyncClient, interval: float = 1.0) -> None:
        self.client = client
        self.interval = interval
        self.next_request = 0.0
        self.robots: RobotFileParser | None = None

    async def _request(
        self, url: str, *, robots: bool = False
    ) -> tuple[bytes, str | None]:
        loop = asyncio.get_running_loop()
        for attempt in range(3):
            await asyncio.sleep(max(0.0, self.next_request - loop.time()))
            self.next_request = loop.time() + self.interval
            try:
                async with (
                    asyncio.timeout(30),
                    self.client.stream(
                        "GET",
                        url,
                        headers={"User-Agent": AGENT},
                        follow_redirects=False,
                    ) as response,
                ):
                    code = response.status_code
                    if robots and code == 404:
                        return b"", None
                    if (
                        300 <= code < 400
                        and not robots
                        and response.headers.get("location")
                    ):
                        return b"", urljoin(url, response.headers["location"])
                    if code == 200:
                        return await self._body(response, robots), None
                    if code not in RETRYABLE or attempt == 2:
                        raise IngestionError(
                            f"Official host returned HTTP {code}. "
                            "Use manually saved official XML if access is restricted."
                        )
                    delay = retry_delay(response.headers.get("retry-after"), attempt)
                    if delay > 15:
                        raise IngestionError(
                            "Official host requested a longer retry interval. "
                            "Try again later."
                        )
            except (httpx2.TransportError, TimeoutError) as exc:
                if attempt == 2:
                    raise IngestionError(
                        "Official host could not be reached after three attempts"
                    ) from exc
                delay = retry_delay(None, attempt)
            self.next_request = max(self.next_request, loop.time() + delay)
        raise AssertionError("Unreachable retry state")

    @staticmethod
    async def _body(response: httpx2.Response, robots: bool) -> bytes:
        media_type = (
            response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        )
        types = {"text/plain", ""} if robots else XML_TYPES
        if media_type not in types:
            raise IngestionError(
                f"Unexpected official content type ({media_type or 'missing'})"
            )
        if not robots and media_type == "application/octet-stream":
            disposition = response.headers.get("content-disposition", "").lower()
            if ".xml" not in disposition:
                raise IngestionError(
                    "Binary download did not identify an XML attachment"
                )
        limit = 128 * 1024 if robots else MAX_XML
        content = bytearray()
        async for chunk in response.aiter_bytes(chunk_size=64 * 1024):
            if len(content) + len(chunk) > limit:
                raise IngestionError("Official download exceeds the allowed size")
            content.extend(chunk)
        if robots and content.lstrip().startswith(b"<"):
            raise IngestionError("The official robots.txt response is not plain text")
        if not content and not robots:
            raise IngestionError("Official XML response is empty")
        return bytes(content)

    async def fetch(self, source: ActSource, url: str) -> Original:
        source_date(url, source)
        if self.robots is None:
            rules, _ = await self._request(f"{OFFICIAL_SITE}/robots.txt", robots=True)
            self.robots = RobotFileParser()
            self.robots.parse(rules.decode("utf-8-sig", errors="replace").splitlines())
            self.interval = max(self.interval, self.robots.crawl_delay(AGENT) or 0)
        for _ in range(4):
            source_date(url, source)
            if not self.robots.can_fetch(AGENT, url):
                raise IngestionError(
                    "robots.txt disallows this download. Import manually saved XML."
                )
            content, redirect = await self._request(url)
            if redirect is None:
                now = datetime.now(UTC)
                return Original(
                    content,
                    url,
                    now,
                    now.astimezone(timezone(timedelta(hours=10))).date(),
                    "download",
                )
            url = redirect
        raise IngestionError("Too many redirects from the official XML URL")
