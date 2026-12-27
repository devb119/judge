import re
from collections import Counter
from datetime import date, datetime
from urllib.parse import quote, unquote, urlsplit
from xml.etree.ElementTree import Element, ParseError

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from judge_api.legislation.schemas import CrossReference, ParsedAct, ProvisionContent
from judge_api.legislation.sources import (
    OFFICIAL_HOST,
    ActSource,
    IngestionError,
    source_date,
)

STRUCTURE = {
    "chapter": "chapter",
    "codechapter": "chapter",
    "codechapterdivision": "chapter-division",
    "codechaptersubdivision": "chapter-subdivision",
    "clausegroup": "clause-group",
    "part": "part",
    "division": "division",
    "subdivision": "subdivision",
    "section": "section",
    "clause": "section",
    "subclause": "subsection",
    "subsection": "subsection",
    "paragraph": "paragraph",
    "subparagraph": "subparagraph",
    "schedule": "schedule",
    "definition": "definition",
    "note": "note",
    "example": "example",
    "penalty": "penalty",
    "longtitle": "long-title",
    "preamble": "preamble",
}
EXCLUDED = {
    "coverdata",
    "shorttitle",
    "reprintdescription",
    "toc",
    "contents",
    "historynote",
    "legislativehistory",
    "endnotes",
    "annotation",
    "editorialnote",
    "uncommencedamendment",
    "colspec",
}
BLOCKS = {
    "txt",
    "text",
    "p",
    "body",
    "wrapper",
    "front",
    "schedules",
    "block",
    "deflist",
    "list",
    "ul",
    "ol",
    "li",
    "tli",
    "penalty",
    "sourceref",
    "br",
    "table",
    "tgroup",
    "thead",
    "tbody",
    "row",
    "entry",
    "subheading",
}
INLINE = {
    "em",
    "emph",
    "emphasis",
    "i",
    "b",
    "strong",
    "italic",
    "bold",
    "sup",
    "sub",
    "span",
    "quote",
    "quoted",
    "def.term",
    "defterm",
    "term",
    "date",
    "underline",
    "smallcaps",
    "heading",
    "no",
    "name",
    "u",
    "repealedtxt",
}
REFERENCES = {"xref", "intref", "ref", "legref", "link", "a", "extref"}
BOOKKEEPING = {"no", "heading"}
REMOVED = {"repealed", "omitted"}
CONTAINERS = {
    "chapter",
    "part",
    "division",
    "subdivision",
    "schedule",
    "chapter-division",
    "chapter-subdivision",
    "clause-group",
    "heading",
}
ANCHOR = re.compile(r"[A-Za-z0-9_.:\-/]{1,300}\Z")
LABEL = re.compile(r"\(?([0-9A-Za-z]+)\)?\Z")
NUMBER_PREFIX = re.compile(
    r"^(?:chapter (?:sub)?division|chapter|part|(?:sub)?division|schedule)\s+", re.I
)
BOILERPLATE = re.compile(
    r"skip to main content|return to search results|turn history notes on", re.I
)


def tag(element: Element) -> str:
    return element.tag.rsplit("}", 1)[-1].lower()


def squash(text: str) -> str:
    return " ".join(text.split())


def normalize_text(text: str) -> str:
    return "\n".join(filter(None, (squash(line) for line in text.split("\x00"))))


def plain(node: Element, *, without_number: bool = False) -> str:
    parts = [node.text or ""]
    for child in node:
        name = tag(child)
        if name not in EXCLUDED and not (without_number and name == "no"):
            if name not in INLINE | REFERENCES:
                raise IngestionError(f"Unsupported QuILLS inline element <{name}>")
            parts.append(plain(child, without_number=without_number))
        parts.append(child.tail or "")
    return "".join(parts)


def metadata_date(value: str | None, field: str) -> date | None:
    if not value:
        return None
    try:
        if len(value) == 10:
            return date.fromisoformat(value)
        return datetime.fromisoformat(value).date()
    except ValueError as exc:
        raise IngestionError(f"Invalid XML {field} metadata") from exc


def source_anchor(node: Element) -> str | None:
    identity = node.get("id") or node.get("{http://www.w3.org/XML/1998/namespace}id")
    return identity if identity and ANCHOR.fullmatch(identity) else None


def reference_anchor(node: Element, official_id: str) -> str | None:
    if tag(node) == "legref" and node.get("target.doc.id") != official_id:
        return None
    href = node.get("href") or node.get("{http://www.w3.org/1999/xlink}href")
    if href:
        try:
            parts = urlsplit(href)
        except ValueError:
            return None
        if parts.netloc and (parts.scheme, parts.netloc) != ("https", OFFICIAL_HOST):
            return None
        if parts.scheme and parts.scheme != "https":
            return None
        if parts.path and parts.path.split("/")[-1] != official_id:
            return None
        target = unquote(parts.fragment)
    else:
        target = next(
            (
                node.get(key)
                for key in ("idref", "refid", "ref", "target")
                if node.get(key)
            ),
            None,
        )
        target = (target or "").removeprefix("#")
    return target if ANCHOR.fullmatch(target) else None


def validate_provisions(
    provisions: list[ProvisionContent], source: ActSource
) -> list[str]:
    paths: dict[str, ProvisionContent] = {}
    anchors: set[str] = set()
    parents = {p.parent_path for p in provisions}
    for position, row in enumerate(provisions, 1):
        if row.path in paths or row.position != position:
            raise IngestionError(f"Duplicate or out-of-order provision: {row.path}")
        if row.parent_path and (
            row.parent_path not in paths
            or row.path.rpartition("/")[0] != row.parent_path
        ):
            raise IngestionError(f"Invalid hierarchy at {row.path}")
        if row.source_anchor:
            if row.source_anchor in anchors:
                raise IngestionError(f"Duplicate XML anchor: {row.source_anchor}")
            anchors.add(row.source_anchor)
        if (
            row.status == "present"
            and not row.text
            and row.path not in parents
            and (row.kind not in CONTAINERS | {"heading"} or not row.heading)
        ):
            raise IngestionError(f"Empty provision: {row.path}")
        if BOILERPLATE.search(row.text) or BOILERPLATE.search(row.heading or ""):
            raise IngestionError(f"Possible website boilerplate in {row.path}")
        paths[row.path] = row
    count = sum(p.kind == "section" and p.status == "present" for p in provisions)
    if count < source.minimum_sections:
        raise IngestionError(
            f"Found {count} operative sections. Minimum: {source.minimum_sections}"
        )
    for schedule in source.required_section_schedules:
        prefix = f"schedule:{quote(schedule, safe='')}/"
        if not any(
            p.kind == "section" and p.path.startswith(prefix) and p.status == "present"
            for p in provisions
        ):
            raise IngestionError(
                f"Expected substantive sections inside schedule {schedule}"
            )
    missing = sum(not p.source_anchor for p in provisions)
    if not anchors:
        raise IngestionError("No native provision source anchors were found")
    unresolved = {
        ref.target_anchor for p in provisions for ref in p.references
    } - anchors
    warnings = []
    if missing:
        warnings.append(f"{missing} provisions have no native source anchor")
    if unresolved:
        warnings.append(f"{len(unresolved)} internal targets have no extracted anchor")
    return warnings


class ProvisionParser:
    def __init__(self, source: ActSource) -> None:
        self.source = source
        self.rows: list[ProvisionContent] = []
        self.ordinals: Counter[tuple[str | None, str]] = Counter()
        self.table_count = 0

    def _add(
        self,
        node: Element,
        kind: str,
        parent: ProvisionContent | None,
        schedules: tuple[str, ...],
        depth: int,
    ) -> None:
        number = node.get("number") or node.get("no")
        heading = next((child for child in node if tag(child) == "heading"), None)
        number_node = next((child for child in node if tag(child) == "no"), None)
        if number_node is None and heading is not None:
            number_node = next((child for child in heading if tag(child) == "no"), None)
        if number_node is not None:
            number = squash(plain(number_node)) or number
        number = NUMBER_PREFIX.sub("", squash(number or ""))
        number = number.removeprefix("(").removesuffix(")") or None
        heading_text = (
            squash(plain(heading, without_number=True)) if heading is not None else None
        )
        identifier = source_anchor(node)
        if kind == "definition":
            term = next(
                (
                    child
                    for child in node.iter()
                    if tag(child) in {"def.term", "defterm", "term"}
                    and child.get("type", "definition") == "definition"
                ),
                None,
            )
            if term is not None:
                heading_text = squash(plain(term)) or heading_text
        if tag(node) == "clause":
            if (
                not number
                and node.get("toc") == "no"
                and all(tag(child) in {"heading", "historynote"} for child in node)
            ):
                kind = "heading"
            elif schedules and (
                len(schedules) != 1
                or schedules[0] not in self.source.required_section_schedules
            ):
                kind = "clause"
        if kind == "schedule" and number:
            schedules = (*schedules, number)
        parent_path = parent.path if parent else None
        self.ordinals[parent_path, kind] += 1
        if not number and kind in {
            "section",
            "clause",
            "subsection",
            "paragraph",
            "subparagraph",
        }:
            raise IngestionError(
                f"Missing {kind} identifier under {parent_path or 'the Act'}"
            )
        label = number if number and LABEL.fullmatch(number) else identifier
        if identifier and kind in {"paragraph", "subparagraph"}:
            label = identifier
        if not label and kind == "definition":
            label = heading_text
        segment = (
            f"{kind}:{quote(label, safe='')}"
            if label
            else f"{kind}:~{self.ordinals[parent_path, kind]}"
        )
        path = f"{parent_path}/{segment}" if parent_path else segment
        if len(path) > 750:
            raise IngestionError("Provision path exceeds the supported length")
        row = ProvisionContent(
            path=path,
            parent_path=parent_path,
            kind=kind,
            number=number,
            heading=heading_text or None,
            text="",
            source_anchor=identifier,
            position=len(self.rows) + 1,
            status="present",
            references=[],
        )
        self.rows.append(row)
        if heading is not None:
            for child in heading.iter():
                if tag(child) in REFERENCES:
                    self.add_reference(child, row, plain(child))
        row.text = normalize_text(
            self.content(node, row, schedules, depth, skip_heading=True)
        )
        if node.get("status") == "expired":
            row.status = "expired"
        elif (
            node.get("status") == "repealed"
            or any(tag(child) == "repealed" for child in node)
            or (row.heading or "").lower() == "[repealed]"
        ):
            row.status = "repealed"
        elif (
            node.get("status") == "omitted"
            or any(tag(child) == "omitted" for child in node)
            or (row.heading or "").lower() == "[omitted]"
        ):
            row.status = "omitted"

    def add_reference(self, node: Element, row: ProvisionContent, text: str) -> None:
        if anchor := reference_anchor(node, self.source.official_id):
            ref = CrossReference(label=normalize_text(text), target_anchor=anchor)
            if ref not in row.references:
                row.references.append(ref)

    def content(
        self,
        node: Element,
        current: ProvisionContent | None,
        schedules: tuple[str, ...],
        depth: int,
        *,
        skip_heading: bool = False,
    ) -> str:
        if depth > 80:
            raise IngestionError("XML hierarchy exceeds the supported depth")
        parts = [node.text or ""]
        for child in node:
            name = tag(child)
            if name not in EXCLUDED and not (skip_heading and name in BOOKKEEPING):
                parts.append(self.visit(child, name, current, schedules, depth + 1))
            parts.append(child.tail or "")
        return "".join(parts)

    def visit(
        self,
        node: Element,
        name: str,
        current: ProvisionContent | None,
        schedules: tuple[str, ...],
        depth: int,
    ) -> str:
        kind = STRUCTURE.get(name)
        if name == "note":
            if node.get("type") == "editorial" or self.history_only_note(node):
                return "\x00"
            if node.get("type") == "example":
                kind = "example"
        if name in {"li", "tli"}:
            label = next(
                (squash(plain(child)) for child in node if tag(child) == "no"), ""
            )
            if label or node.get("number") or node.get("no"):
                kind = (
                    "subparagraph"
                    if current and current.kind in {"paragraph", "subparagraph"}
                    else "paragraph"
                )
        if kind:
            self._add(node, kind, current, schedules, depth)
            return "\x00"
        if name not in BLOCKS | INLINE | REFERENCES | REMOVED:
            location = current.path if current else "Act root"
            raise IngestionError(f"Unsupported QuILLS element <{name}> at {location}")
        if name == "table":
            self.table_count += 1
        text = self.content(node, current, schedules, depth)
        if current and name in REFERENCES:
            self.add_reference(node, current, text)
        if name == "entry":
            return f"{text} | "
        return f"\x00{text}\x00" if name in BLOCKS else text

    @staticmethod
    def history_only_note(node: Element) -> bool:
        if not any(tag(child) == "historynote" for child in node.iter()):
            return False
        pending = [node]
        while pending:
            child = pending.pop()
            if tag(child) == "historynote":
                continue
            if tag(child) not in {"note", "block"} or squash(child.text or ""):
                return False
            if any(squash(n.tail or "") for n in child):
                return False
            pending.extend(child)
        return True


def parse_act(content: bytes, source: ActSource, url: str) -> ParsedAct:
    requested = source_date(url, source)
    try:
        root = ElementTree.fromstring(content)
    except (ParseError, DefusedXmlException, UnicodeError) as exc:
        raise IngestionError(
            "Expected a well-formed, safe QuILLS XML document"
        ) from exc
    pending = [(root, 0)]
    while pending:
        node, depth = pending.pop()
        if depth > 80:
            raise IngestionError("XML hierarchy exceeds the supported depth")
        pending.extend((child, depth + 1) for child in node)
    if (
        tag(root) != "act"
        or root.get("id") != source.official_id
        or squash(root.get("title", "")) != source.title
    ):
        raise IngestionError(
            f"XML root/title does not match registered Act {source.official_id} "
            f"({source.title})"
        )
    if requested is None and root.get("in.force", "").lower() in {"false", "no", "0"}:
        raise IngestionError("The XML describes a version that is not in force")
    start = metadata_date(root.get("first.valid.date"), "first.valid.date")
    end = metadata_date(root.get("last.valid.date"), "last.valid.date")
    version = (
        root.get("version.desc.id") or root.get("version.id") or ""
    ).strip() or None
    if (
        start
        and end
        and end < start
        or requested
        and (start and requested < start or end and requested > end)
    ):
        raise IngestionError(
            "Requested point-in-time date conflicts with the XML validity dates"
        )
    if version and len(version) > 120:
        raise IngestionError("Official XML version identifier is too long")
    parser = ProvisionParser(source)
    if normalize_text(parser.content(root, None, (), 0, skip_heading=True)):
        raise IngestionError("Unmapped text at the Act root or outside a provision")
    warnings = validate_provisions(parser.rows, source)
    if parser.table_count:
        warnings.append(
            f"{parser.table_count} tables were linearised. See XML for cell layout."
        )
    for value, field in (
        (version, "official version ID"),
        (start, "version start"),
        (end, "version end"),
    ):
        if value is None:
            warnings.append(f"Missing {field} in official metadata")
    return ParsedAct(
        source.title, source.official_id, version, start, end, parser.rows, warnings
    )
