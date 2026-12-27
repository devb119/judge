import json
import re
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from uuid import NAMESPACE_URL, UUID, uuid5

from judge_api.legislation.models import LegalProvision

STRATEGY = "quills-structure-v3"
CHUNK_TOKENS = 340
TOKEN = re.compile(r"\w{1,20}|[^\w\s]", re.UNICODE)
SUPPLEMENTAL = {"example", "note", "penalty"}
NON_OPERATIVE = "non-operative"
NUMBERED = {"section", "clause", "subsection", "paragraph", "subparagraph"}


def token_count(text: str) -> int:
    return sum(1 for _ in TOKEN.finditer(text))


def split_text(text: str, limit: int) -> list[str]:
    tokens = list(TOKEN.finditer(text))
    if len(tokens) <= limit:
        return [text] if text.strip() else []
    return [
        text[tokens[i].start() : tokens[min(i + limit, len(tokens)) - 1].end()]
        for i in range(0, len(tokens), limit)
    ]


def excerpt(row: LegalProvision) -> str:
    return (
        row.text
        or row.heading
        or (f"[{row.status.title()}]" if row.status != "present" else "")
    )


def label(row: LegalProvision) -> str:
    number = f" {row.number}" if row.number else ""
    heading = f" {row.heading}" if row.heading else ""
    return f"{row.kind.replace('-', ' ').title()}{number}{heading}"


def ancestry(
    row: LegalProvision, rows: dict[str, LegalProvision]
) -> list[LegalProvision]:
    parents = []
    path = row.parent_path
    while path and path in rows:
        parent = rows[path]
        parents.append(parent)
        path = parent.parent_path
    return parents[::-1]


@dataclass(frozen=True)
class Chunk:
    id: UUID
    path: str
    kind: str
    category: str
    heading: str
    passage: str
    content_sha256: str
    token_count: int
    paths: tuple[str, ...]
    segments: list[dict]


def embedding_text(title: str, heading: str, passage: str) -> str:
    return f"{title}\n{heading}\n{passage}"


def pack(
    pieces: list[tuple[str, str]], limit: int, lead: tuple[str, str] | None = None
):
    group: list[tuple[str, str]] = [lead] if lead else []
    lead_size = token_count(lead[1]) if lead else 0
    used = lead_size
    for path, text in pieces:
        for fragment in split_text(text, limit - lead_size):
            size = token_count(fragment)
            if used + size > limit and used > lead_size:
                yield group
                group = [lead] if lead else []
                used = lead_size
            group.append((path, fragment))
            used += size
    if used > lead_size:
        yield group


def build_chunks(
    version_id: UUID, title: str, provisions: list[LegalProvision]
) -> list[Chunk]:
    rows = {row.path: row for row in provisions}
    groups: dict[str, list[LegalProvision]] = defaultdict(list)
    owners: dict[str, str] = {}
    excluded = set()
    for row in sorted(provisions, key=lambda r: r.position):
        if row.status != "present" or row.parent_path in excluded:
            if row.status != "present" and row.parent_path not in excluded:
                groups[row.path].append(row)
            excluded.add(row.path)
            continue
        inherited = owners.get(row.parent_path or "")
        standalone = row.kind in {"section", "clause", "definition"} | SUPPLEMENTAL
        owner = row.path if standalone or inherited is None else inherited
        # An empty structural container supplies headings to its descendants.
        if (
            owner == row.path
            and not standalone
            and row.kind not in NUMBERED
            and not row.text
        ):
            continue
        owners[row.path] = owner
        groups[owner].append(row)

    result = []
    for path, members in groups.items():
        root = rows[path]
        parents = ancestry(root, rows)
        heading = " / ".join(label(row) for row in parents + [root])
        heading = split_text(heading, 120)[-1]
        limit = CHUNK_TOKENS - token_count(embedding_text(title, heading, ""))
        main = [(row.path, row.text) for row in members if row.text.strip()]
        if not main and excerpt(root):
            main = [(path, excerpt(root))]
        if not main:
            continue
        assembled = list(pack(main, limit))
        if len(assembled) > 1:
            # Start long-section groups at a direct child's boundary. A short lead-in
            # accompanies its qualifications, and is also linked to its original row.
            branches: dict[str, list[tuple[str, str]]] = defaultdict(list)
            lead = (path, root.text) if 0 < token_count(root.text) <= 55 else None
            for member_path, text in main:
                branch = member_path[len(path) :].strip("/").split("/", 1)[0]
                if branch or not lead:
                    branches[branch].append((member_path, text))
            assembled = [
                part
                for branch, pieces in branches.items()
                for part in pack(pieces, limit, lead if branch else None)
            ]
        for ordinal, pieces in enumerate(assembled):
            passage = "\n\n".join(text for _, text in pieces)
            paths = tuple(dict.fromkeys([path, *(member for member, _ in pieces)]))
            content = embedding_text(title, heading, passage)
            segments = [
                {"path": member, "text": text, "partial": text != excerpt(rows[member])}
                for member, text in pieces
            ]
            digest = sha256(
                json.dumps([content, paths, segments], ensure_ascii=False).encode()
            ).hexdigest()
            category = root.kind if root.kind in SUPPLEMENTAL else "operative"
            if root.status != "present":
                category = NON_OPERATIVE
            identity = f"judge:{STRATEGY}:{version_id}:{path}:{ordinal}:{digest}"
            result.append(
                Chunk(
                    uuid5(NAMESPACE_URL, identity),
                    path,
                    root.kind,
                    category,
                    heading,
                    passage,
                    digest,
                    token_count(content),
                    paths,
                    segments,
                )
            )
    return result
