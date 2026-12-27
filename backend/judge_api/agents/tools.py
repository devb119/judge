import asyncio
import json
import re
from collections.abc import Awaitable
from typing import Annotated, Literal, Protocol
from uuid import uuid5

from pydantic import Field, StringConstraints, ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker

from judge_api.agents.limits import AgentLimits
from judge_api.agents.schemas import (
    Authority,
    AuthorityID,
    Contract,
    Dossier,
    EvidenceID,
    ToolRecord,
)
from judge_api.llm.base import Call, ProviderError, Tool, Usage
from judge_api.rag.chunks import split_text, token_count
from judge_api.rag.hierarchy import hierarchy
from judge_api.rag.retrieval import lookup, search
from judge_api.rag.schemas import (
    CoverageNotice,
    HierarchyPage,
    HierarchyRequest,
    LookupRequest,
    SearchRequest,
    SearchResponse,
    SourceSegment,
)
from judge_api.settings import Settings


class Corpus(Protocol):
    def search(self, args: SearchRequest) -> Awaitable[SearchResponse]: ...
    def lookup(self, args: LookupRequest) -> Awaitable[SearchResponse]: ...
    def hierarchy(self, args: HierarchyRequest) -> Awaitable[HierarchyPage | None]: ...


class DatabaseCorpus:
    def __init__(self, sessions: async_sessionmaker, settings: Settings) -> None:
        self.sessions = sessions
        self.settings = settings

    async def search(self, args: SearchRequest) -> SearchResponse:
        async with self.sessions() as session:
            return await search(session, args, self.settings)

    async def lookup(self, args: LookupRequest) -> SearchResponse:
        async with self.sessions() as session:
            return await lookup(session, args)

    async def hierarchy(self, args: HierarchyRequest) -> HierarchyPage | None:
        async with self.sessions() as session:
            return await hierarchy(session, args)


class Query(Contract):
    query: str = Field(min_length=1, max_length=250)


class Locator(Contract):
    act: str = Field(min_length=1, max_length=150)
    section: (
        Annotated[str, StringConstraints(pattern=r"^[0-9]+[A-Za-z]*$", max_length=24)]
        | None
    ) = None
    clause: (
        Annotated[str, StringConstraints(pattern=r"^[0-9]+[A-Za-z]*$", max_length=24)]
        | None
    ) = None
    schedule: str | None = Field(default=None, max_length=20)
    anchor: str | None = Field(default=None, max_length=250)
    enclosing_act: bool | None = None


class Related(Contract):
    authority_id: AuthorityID
    after_position: int | None = Field(default=None, ge=0, le=2_147_483_647)
    token_offset: int | None = Field(default=None, ge=0, le=10_000_000)


class EvidenceKey(Contract):
    evidence_id: EvidenceID


class Empty(Contract):
    pass


TOOL_DEFINITIONS = {
    tool.name: tool
    for tool in (
        Tool(
            "search_legislation",
            "Find Queensland statutory candidates by public legal keywords.",
            Query,
        ),
        Tool(
            "lookup_legal_provision",
            "Resolve a section, schedule or native anchor in an Act.",
            Locator,
        ),
        Tool(
            "get_related_legal_context",
            "Read qualifications under a previously retrieved provision.",
            Related,
        ),
        Tool(
            "get_evidence_item",
            "Read one supplied dossier evidence item by its existing ID.",
            EvidenceKey,
        ),
        Tool(
            "list_case_evidence",
            "List the dossier evidence IDs, source labels and types.",
            Empty,
        ),
    )
}
LEGAL_TOOLS = tuple(TOOL_DEFINITIONS)[:3]
EVIDENCE_TOOLS = tuple(TOOL_DEFINITIONS)[3:]
AuthorityStatus = Literal["resolved", "candidate", "ambiguous"]


def authority_id(segment: SourceSegment) -> str:
    source = segment.citation
    return "A-" + uuid5(source.version_id, source.provision_path).hex


WORD = re.compile(r"[a-z0-9]+")


def private_overlap(query: str, dossier: Dossier, span: int = 4) -> bool:
    """Report whether a query reuses case material or identifiers.

    Remote embedding receives only public legal keywords. A query that repeats
    a run of words from the dossier's evidence, charges or disputes, or names an
    evidence ID, stays local.
    """
    if re.search(r"\bE-[A-Za-z0-9_-]+", query):
        return True
    words = WORD.findall(query.casefold())
    grams = {tuple(words[i : i + span]) for i in range(len(words) - span + 1)}
    if not grams:
        return False
    material = [
        text
        for item in dossier.evidence
        for text in (item.excerpt, item.label, item.source)
    ]
    material += [charge.allegation for charge in dossier.charges]
    material += [dispute.issue for dispute in dossier.disputed_claims]
    for text in material:
        tokens = WORD.findall(text.casefold())
        if grams & {tuple(tokens[i : i + span]) for i in range(len(tokens) - span + 1)}:
            return True
    return False


class Toolbox:
    def __init__(
        self,
        dossier: Dossier,
        corpus: Corpus | None,
        allow: tuple[str, ...],
        call_limit: int,
        context_budget: int | None = None,
        *,
        limits: AgentLimits | None = None,
        remote_embedding: bool = False,
    ) -> None:
        self.dossier = dossier
        self.corpus = corpus
        self.allow = allow
        self.limits = limits or AgentLimits()
        self.call_limit = call_limit
        self.remaining = (
            context_budget
            if context_budget is not None
            else self.limits.legal_context_tokens
        )
        self.remote_embedding = remote_embedding
        self.embedding_usage = Usage()
        self.evidence = {item.id: item for item in dossier.evidence}
        self.authorities: dict[str, Authority] = {}
        self.coverage: list[CoverageNotice] = []
        self.warnings: list[str] = []
        self.records = []
        self.used_calls = set()

    def keep_warnings(self, response: SearchResponse) -> None:
        self.warnings = list(dict.fromkeys([*self.warnings, *response.warnings]))
        for warning in response.coverage:
            if warning not in self.coverage:
                self.coverage.append(warning)

    def register(
        self, segments: list[SourceSegment], status: AuthorityStatus
    ) -> list[Authority]:
        sources: dict[str, Authority] = {}
        for segment in segments:
            key = authority_id(segment)
            parts = split_text(segment.text, self.limits.excerpt_tokens)
            if not parts:
                continue
            excerpt = parts[0][:1600].strip()
            if segment.partial or len(parts) > 1 or len(excerpt) < len(parts[0]):
                self.warn(
                    f"Authority {key} excerpt is truncated. Page through "
                    "get_related_legal_context before relying on omitted "
                    "exceptions, qualifications or definitions."
                )
            origin = self.authorities.get(key)
            passages = list(
                dict.fromkeys([*(origin.excerpts if origin else []), excerpt])
            )[:12]
            new = Authority(
                id=key,
                citation=segment.citation,
                status=(
                    "resolved" if origin and origin.status == "resolved" else status
                ),
                excerpts=passages,
                partial=(
                    segment.partial
                    or len(parts) > 1
                    or len(excerpt) < len(parts[0])
                    or bool(origin and origin.partial)
                ),
            )
            self.authorities[key] = new
            sources[key] = new
        return list(sources.values())

    def warn(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)

    async def execute(self, call: Call) -> dict:
        if len(self.records) >= self.call_limit or call.id in self.used_calls:
            raise ProviderError(
                "tool_limit", "Tool call limit exceeded or repeated call ID."
            )
        self.used_calls.add(call.id)
        if call.name not in self.allow:
            self.records.append(
                ToolRecord(name=call.name, status="error", detail="unauthorised")
            )
            raise ProviderError(
                "tool_denied", "The agent requested an unauthorised tool."
            )
        previous = self.authorities.copy()
        try:
            async with asyncio.timeout(5):
                args = TOOL_DEFINITIONS[call.name].arguments.model_validate_json(
                    call.arguments
                )
                result = await self.dispatch(args)
            size = token_count(json.dumps(result, ensure_ascii=False))
            if size > self.remaining:
                self.authorities = previous
                result = {
                    "error": (
                        "Tool context budget exhausted. Treat this issue as unresolved."
                    )
                }
                self.warnings.append(result["error"])
                self.remaining = 0
            else:
                self.remaining -= size
        except (ValidationError, ValueError):
            self.authorities = previous
            result = {"error": "Tool arguments are invalid."}
        except (SQLAlchemyError, OSError, TimeoutError):
            self.authorities = previous
            warning = "The local legislation tool is unavailable."
            result = {"error": warning}
            self.warnings.append(warning)
            self.coverage.append(
                CoverageNotice(code="index_unavailable", message=warning)
            )
        self.records.append(
            ToolRecord(
                name=call.name,
                status="error" if "error" in result else "ok",
                detail=result.get("error"),
            )
        )
        return result

    async def dispatch(self, args: Contract) -> dict:
        if isinstance(args, EvidenceKey):
            item = self.evidence.get(args.evidence_id)
            return (
                {"evidence": item.model_dump()}
                if item
                else {"error": "Unknown evidence ID."}
            )
        if isinstance(args, Empty):
            return {
                "evidence": [
                    item.model_dump(exclude={"excerpt"})
                    for item in self.evidence.values()
                ]
            }
        if self.corpus is None:
            warning = (
                "Local legislation is unavailable. Legal claims may remain unsupported."
            )
            self.warnings.append(warning)
            self.coverage.append(
                CoverageNotice(code="index_unavailable", message=warning)
            )
            return {"error": warning}
        if isinstance(args, Related):
            base = self.authorities.get(args.authority_id)
            if base is None or base.status != "resolved":
                return {"error": "Related context requires a resolved authority ID."}
            page = await self.corpus.hierarchy(
                HierarchyRequest(
                    version_id=base.citation.version_id,
                    path=base.citation.provision_path,
                    after_position=args.after_position or 0,
                    token_offset=args.token_offset or 0,
                    token_budget=self.limits.hierarchy_tokens,
                    limit=self.limits.hierarchy_items,
                )
            )
            if page is None:
                return {"error": "The versioned hierarchy could not be resolved."}
            sources = self.register(page.excerpts, "resolved")
            return {
                "authorities": [source.model_dump(mode="json") for source in sources],
                "next_position": page.next_position,
                "next_token_offset": page.next_token_offset,
            }
        date = self.dossier.as_of_date
        limits = self.limits
        if isinstance(args, Query):
            remote = self.remote_embedding
            if remote and private_overlap(args.query, self.dossier):
                remote = False
                self.warn(
                    "Remote embedding was withheld because the query repeats "
                    "case material. Retrieval stayed local."
                )
            response = await self.corpus.search(
                SearchRequest(
                    query=args.query,
                    as_of_date=date,
                    mode=limits.retrieval_mode,
                    allow_remote=remote,
                    top_k=limits.top_k,
                    candidate_limit=max(60, limits.top_k),
                    context_budget=limits.search_context_tokens,
                )
            )
            if response.embedding_provider == "openai":
                usage = self.embedding_usage
                usage.requests += 1
                if response.api_input_tokens is not None:
                    usage.input_tokens = (
                        usage.input_tokens or 0
                    ) + response.api_input_tokens
            if limits.retrieval_mode != "lexical" and response.actual_mode not in {
                limits.retrieval_mode,
                "exact",
            }:
                if not limits.lexical_fallback:
                    self.keep_warnings(response)
                    message = (
                        f"{limits.retrieval_mode.capitalize()} retrieval is "
                        "unavailable and lexical fallback is disabled."
                    )
                    self.warn(message)
                    return {"error": message}
                self.warn(
                    f"{limits.retrieval_mode.capitalize()} retrieval was "
                    "unavailable. Lexical fallback results were used."
                )
        else:
            response = await self.corpus.lookup(
                LookupRequest.model_validate(
                    args.model_dump(exclude_none=True)
                    | {
                        "as_of_date": date,
                        "top_k": limits.top_k,
                        "context_budget": limits.search_context_tokens,
                    },
                )
            )
        self.keep_warnings(response)
        status: AuthorityStatus = (
            "ambiguous"
            if response.ambiguous
            else ("resolved" if response.actual_mode == "exact" else "candidate")
        )
        segments = [
            segment
            for excerpt in response.context.excerpts
            for segment in excerpt.segments
        ]
        if not segments:
            segments = [
                segment for hit in response.hits for segment in hit.segments[:1]
            ]
        if len(segments) > limits.max_segments:
            self.warn(
                f"{len(segments) - limits.max_segments} retrieved source segments "
                "exceeded the segment limit and were not registered."
            )
        sources = self.register(segments[: limits.max_segments], status)
        return {
            "authorities": [source.model_dump(mode="json") for source in sources],
            "coverage": [notice.model_dump() for notice in response.coverage],
            "warnings": response.warnings,
            "ambiguous": response.ambiguous,
        }
