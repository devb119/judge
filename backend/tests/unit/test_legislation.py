import asyncio
from datetime import date
from pathlib import Path

import httpx2
import pytest

from judge_api.legislation.fetcher import Fetcher, read_local
from judge_api.legislation.parser import parse_act
from judge_api.legislation.sources import (
    OFFICIAL_SITE,
    ActSource,
    IngestionError,
    load_sources,
)

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "quills-example.xml"
SOURCE = ActSource(
    key="test-act",
    official_id="act-2000-999",
    title="JUDGE Test Act 2000",
    minimum_sections=2,
    required_section_schedules=("1",),
)


def test_registry_extends_from_configuration(tmp_path: Path) -> None:
    sources = load_sources()
    assert {key: value.official_id for key, value in sources.items()} == {
        "criminal-code": "act-1899-009",
        "evidence": "act-1977-047",
        "justices": "act-1886-017",
    }
    manifest = tmp_path / "sources.toml"
    entry = (
        '[[acts]]\nkey = "test-act"\nofficial_id = "act-2000-999"\n'
        'title = "JUDGE Test Act 2000"\n'
    )
    manifest.write_text(entry, encoding="utf-8")
    assert load_sources(manifest)["test-act"].xml_url() == SOURCE.xml_url()
    manifest.write_text(entry * 2, encoding="utf-8")
    with pytest.raises(IngestionError, match="unique"):
        load_sources(manifest)


def test_parse_hierarchy_cross_references_and_versions() -> None:
    selected = date(2024, 4, 1)
    parsed = parse_act(FIXTURE.read_bytes(), SOURCE, SOURCE.xml_url(selected))
    assert (parsed.official_version_id, parsed.effective_from, parsed.effective_to) == (
        "test-reprint-a",
        date(2024, 3, 1),
        date(2024, 9, 30),
    )
    rows = {row.path: row for row in parsed.provisions}
    assert rows["section:1"].text == "An example provision cites schedule 1."
    assert rows["section:1"].references[0].target_anchor == "sch.1"
    assert rows["section:2"].status == "repealed"
    assert rows["section:1/note:sec.1-note"].kind == "note"
    prefix = "schedule:1/part:1/chapter:1/division:1/section:1"
    assert rows[prefix].heading == "Definitions"
    definition = rows[prefix + "/definition:sch.1-sec.1-def.example"]
    assert definition.heading == "example item"
    leaf = rows[
        prefix + "/subsection:1/paragraph:sch.1-sec.1-ss.1-para.a/subparagraph:i"
    ]
    assert leaf.text == "a nested qualification."
    assert leaf.source_anchor is None
    assert rows["schedule:1/schedule:1/clause:1"].parent_path == "schedule:1/schedule:1"
    assert all(
        "Editorial" not in row.text and "Skip to" not in row.text
        for row in rows.values()
    )
    assert any("no native source anchor" in warning for warning in parsed.warnings)


@pytest.mark.parametrize(
    ("before", "after", "error"),
    [
        (b"act-2000-999", b"act-2000-888", "does not match"),
        (b"<txt>An", b"<unknown/> <txt>An", "Unsupported QuILLS"),
        (b'id="sec.2"', b'id="sec.1"', "Duplicate XML anchor"),
        (b"<no>2</no>", b"<no>1</no>", "Duplicate or out-of-order"),
        (
            b"An<em> example </em>provision cites",
            b"Skip to main content",
            "boilerplate",
        ),
        (
            b'<note id="sec.1-note">A separately represented note.</note>',
            b'<note id="sec.1-note"/>',
            "Empty provision",
        ),
        (
            b'<!DOCTYPE act SYSTEM "quills.dtd">',
            b'<!DOCTYPE act [<!ENTITY unsafe "unsafe">]>',
            "safe QuILLS",
        ),
    ],
)
def test_invalid_xml_is_rejected(before: bytes, after: bytes, error: str) -> None:
    with pytest.raises(IngestionError, match=error):
        parse_act(FIXTURE.read_bytes().replace(before, after), SOURCE, SOURCE.xml_url())


def test_partial_and_wrong_point_in_time_documents_are_rejected() -> None:
    with pytest.raises(IngestionError, match="conflicts"):
        parse_act(FIXTURE.read_bytes(), SOURCE, SOURCE.xml_url(date(2024, 1, 1)))
    with pytest.raises(IngestionError, match="Minimum"):
        parse_act(
            FIXTURE.read_bytes(),
            SOURCE.model_copy(update={"minimum_sections": 99}),
            SOURCE.xml_url(),
        )
    stripped = FIXTURE.read_bytes().replace(b' last.valid.date="2024-09-30"', b"")
    assert parse_act(stripped, SOURCE, SOURCE.xml_url()).effective_to is None


def test_local_import_records_manual_provenance() -> None:
    original = read_local(SOURCE, FIXTURE, SOURCE.xml_url(), date(2024, 10, 2))
    assert original.method == "manual"
    assert original.downloaded_on == date(2024, 10, 2)
    assert original.content == FIXTURE.read_bytes()


def exercise_fetch(responses: list[httpx2.Response]) -> tuple[bytes, list[str]]:
    calls: list[str] = []

    async def fetch() -> bytes:
        def respond(request: httpx2.Request) -> httpx2.Response:
            calls.append(str(request.url))
            return responses.pop(0)

        async with httpx2.AsyncClient(
            transport=httpx2.MockTransport(respond)
        ) as client:
            original = await Fetcher(client, interval=0).fetch(SOURCE, SOURCE.xml_url())
            return original.content

    return asyncio.run(fetch()), calls


def robots(*, pattern: str = "/admin/") -> httpx2.Response:
    return httpx2.Response(
        200,
        headers={"Content-Type": "text/plain"},
        text=f"User-agent: *\nDisallow: {pattern}\n",
    )


def test_fetch_retries_transient_response_and_accepts_xml() -> None:
    content, calls = exercise_fetch(
        [
            robots(),
            httpx2.Response(503, headers={"Retry-After": "0"}),
            httpx2.Response(
                200,
                headers={"Content-Type": "application/xml"},
                content=FIXTURE.read_bytes(),
            ),
        ]
    )
    assert content == FIXTURE.read_bytes()
    assert calls == [f"{OFFICIAL_SITE}/robots.txt", SOURCE.xml_url(), SOURCE.xml_url()]


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx2.Response(403), "HTTP 403"),
        (
            httpx2.Response(302, headers={"Location": "https://example.org/act.xml"}),
            "official Queensland",
        ),
        (httpx2.Response(200, headers={"Content-Type": "text/html"}), "content type"),
        (httpx2.Response(429, headers={"Retry-After": "120"}), "longer retry"),
    ],
)
def test_fetch_refuses_restricted_or_untrusted_responses(
    response: httpx2.Response, error: str
) -> None:
    with pytest.raises(IngestionError, match=error):
        exercise_fetch([robots(), response])


def test_fetch_respects_robots() -> None:
    with pytest.raises(IngestionError, match="robots.txt disallows"):
        exercise_fetch([robots(pattern="/view/")])
