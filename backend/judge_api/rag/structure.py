from sqlalchemy import case, func, or_, select

from judge_api.legislation.models import LegalDocument, LegalProvision, LegalVersion

# The official reprint groups separately numbered punishment clauses under these
# headings. QuILLS exports them as section-shaped rows with out-of-context IDs.
PUNISHMENT_SCOPES = (
    "schedule:1/part:6/division:1/chapter:36/section:",
    "schedule:1/part:6/division:2/chapter:46/section:",
)
CRIMINAL_CODE = "act-1899-009"


def provision_kind(row: LegalProvision, official_id: str) -> str:
    anchor = row.source_anchor or ""
    if (
        official_id == CRIMINAL_CODE
        and row.kind == "section"
        and "-oc." in anchor
        and row.path.startswith(PUNISHMENT_SCOPES)
    ):
        return "clause"
    return row.kind


def provision_kind_sql():
    code_versions = (
        select(LegalVersion.id)
        .join(LegalDocument)
        .where(
            LegalDocument.official_id == CRIMINAL_CODE,
        )
        .correlate(None)
    )
    punishment_clause = (
        (LegalProvision.kind == "section")
        & LegalProvision.version_id.in_(code_versions)
        & func.coalesce(LegalProvision.source_anchor, "").like("%-oc.%")
        & or_(
            *(
                LegalProvision.path.startswith(scope, autoescape=True)
                for scope in PUNISHMENT_SCOPES
            )
        )
    )
    return case((punishment_clause, "clause"), else_=LegalProvision.kind)
