from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from judge_api.legislation.models import LegalDocument, LegalProvision, LegalVersion
from judge_api.rag.chunks import TOKEN, excerpt
from judge_api.rag.context import citation, provision_map
from judge_api.rag.schemas import HierarchyPage, HierarchyRequest, SourceSegment


async def hierarchy(
    session: AsyncSession, args: HierarchyRequest
) -> HierarchyPage | None:
    root = await session.get(LegalProvision, (args.version_id, args.path))
    if root is None:
        return None
    version = await session.get(LegalVersion, args.version_id)
    document = await session.get(LegalDocument, version.document_id)
    versions = {version.id: (document, version)}
    position = LegalProvision.position
    rows = list(
        await session.scalars(
            select(LegalProvision)
            .where(
                LegalProvision.version_id == args.version_id,
                or_(
                    LegalProvision.path == args.path,
                    LegalProvision.path.startswith(args.path + "/", autoescape=True),
                ),
                position >= args.after_position
                if args.token_offset
                else position > args.after_position,
            )
            .order_by(position)
            .limit(args.limit + 1)
        )
    )
    mapped = await provision_map(session, {(row.version_id, row.path) for row in rows})
    page = HierarchyPage()
    for row in rows[: args.limit]:
        available = args.token_budget - page.estimated_tokens
        if not available:
            return page
        text = excerpt(row)
        tokens = list(TOKEN.finditer(text))
        start = args.token_offset if row.position == args.after_position else 0
        end = min(start + available, len(tokens))
        page.next_position = row.position
        if start < end:
            piece = text[tokens[start].start() : tokens[end - 1].end()]
            page.excerpts.append(
                SourceSegment(
                    text=piece,
                    citation=citation(row, versions, mapped),
                    partial=bool(start or end < len(tokens)),
                )
            )
            page.estimated_tokens += end - start
        if end < len(tokens):
            page.next_token_offset = end
            return page
    if len(rows) <= args.limit:
        page.next_position = None
    return page
