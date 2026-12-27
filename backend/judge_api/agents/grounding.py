import asyncio
import re
from uuid import uuid5

from sqlalchemy.exc import SQLAlchemyError

from judge_api.agents.schemas import Check, Fact, LegalClaim, Submission
from judge_api.agents.tools import Toolbox
from judge_api.rag.schemas import LookupRequest

UNTRUSTED_CITATION = re.compile(r"https?://|www\.|[\u2018\u201c\u201d\"]", re.I)
SECTION = re.compile(r"\b(?:section\s+|s\.\s*)(\d+[a-z]*)\b", re.I)
LABEL_ONLY = ("Fact is explicitly labelled", "Legal support is explicitly unresolved")


async def establish_prior(
    submissions: list[Submission], toolbox: Toolbox, max_lookups: int = 40
) -> list[Check]:
    checks = []
    seen = set()
    for submission in submissions:
        for locator in submission.authority_locators:
            key = (locator.id, locator.version_id, locator.provision_path)
            if key in seen:
                continue
            seen.add(key)
            if (
                locator.id
                != "A-" + uuid5(locator.version_id, locator.provision_path).hex
            ):
                checks.append(
                    Check(
                        target=locator.id,
                        status="invalid",
                        detail=(
                            "Authority ID does not bind to the supplied "
                            "version and path."
                        ),
                    )
                )
                continue
            if toolbox.corpus is None or len(seen) > max_lookups:
                checks.append(
                    Check(
                        target=locator.id,
                        status="unresolved",
                        detail=(
                            "Independent corpus resolution is unavailable or "
                            "over budget."
                        ),
                    )
                )
                continue
            try:
                async with asyncio.timeout(3):
                    response = await toolbox.corpus.lookup(
                        LookupRequest(
                            version_id=locator.version_id,
                            path=locator.provision_path,
                            as_of_date=toolbox.dossier.as_of_date,
                            top_k=1,
                            context_budget=0,
                        )
                    )
                toolbox.keep_warnings(response)
            except (SQLAlchemyError, OSError, TimeoutError):
                checks.append(
                    Check(
                        target=locator.id,
                        status="unresolved",
                        detail="The local corpus could not verify this authority.",
                    )
                )
                continue
            segments = [
                segment
                for hit in response.hits
                for segment in hit.segments
                if segment.citation.version_id == locator.version_id
                and segment.citation.provision_path == locator.provision_path
            ]
            if not response.ambiguous and segments:
                toolbox.register(segments[:2], "resolved")
                checks.append(
                    Check(
                        target=locator.id,
                        status="valid",
                        detail=(
                            "Authority independently resolved to the stored "
                            "version and path."
                        ),
                    )
                )
            else:
                checks.append(
                    Check(
                        target=locator.id,
                        status="unresolved",
                        detail=(
                            "The nominated source or its temporal coverage "
                            "could not be verified."
                        ),
                    )
                )
    return checks


def check_claims(
    facts: list[Fact],
    legal: list[LegalClaim],
    toolbox: Toolbox,
    *,
    allowed_authorities: set[str] | None = None,
    target_prefix: str = "",
    submission_id=None,
) -> list[Check]:
    """Check reference identity and quotations for each claim.

    A valid result establishes that the references exist and any quotation
    matches. It never establishes that the source supports the claim.
    """
    checks = []
    disputes = toolbox.dossier.disputed_claims
    for index, claim in enumerate([*facts, *legal], 1):
        identity = getattr(claim, "id", None)
        target = identity or f"{target_prefix}claim-{index}"
        problems = []
        unresolved = []
        support = []
        evidence = set(claim.evidence_ids)
        contrary = set(claim.contradicted_by)
        if evidence & contrary:
            problems.append("An evidence ID is on both sides of the same claim.")
        if (evidence | contrary) - toolbox.evidence.keys():
            problems.append("The claim cites an unknown evidence ID.")
        for dispute in disputes:
            for side, other in (
                (dispute.supporting, dispute.contradicting),
                (dispute.contradicting, dispute.supporting),
            ):
                missing = set(other) - contrary - evidence
                if evidence & set(side) and missing:
                    support.append(
                        "The dossier records contradicting evidence "
                        f"({', '.join(sorted(missing))}) that this claim does "
                        "not acknowledge."
                    )
        if UNTRUSTED_CITATION.search(claim.statement):
            problems.append(
                "Use structured quotations and application-resolved citations."
            )
        if isinstance(claim, Fact):
            if claim.classification in {"documented", "testimony", "allegation"} and (
                not claim.quote
                or claim.quote.source_id not in evidence
                or claim.statement != claim.quote.text
            ):
                problems.append(
                    "A sourced fact must reproduce the cited evidence excerpt."
                )
            if claim.classification in {"inference", "assumption", "unresolved"}:
                unresolved.append(
                    f"Fact is explicitly labelled {claim.classification}."
                )
        else:
            ids = set(claim.authority_ids)
            if allowed_authorities is not None and ids - allowed_authorities:
                problems.append(
                    "The submission did not supply the referenced authority locator."
                )
            resolved = [
                toolbox.authorities[key] for key in ids if key in toolbox.authorities
            ]
            if ids - toolbox.authorities.keys():
                if allowed_authorities is None:
                    problems.append(
                        "The claim cites an authority outside this run's "
                        "retrieved context."
                    )
                else:
                    unresolved.append(
                        "At least one supplied authority could not be resolved."
                    )
            if claim.basis == "source-linked":
                if not ids:
                    problems.append(
                        "A source-linked legal claim requires an authority ID."
                    )
                if any(source.partial for source in resolved):
                    support.append(
                        "A cited authority excerpt is partial. Exceptions, "
                        "qualifications or definitions may be omitted."
                    )
                if not any(source.status == "resolved" for source in resolved):
                    message = (
                        "Candidate passages alone cannot establish a "
                        "source-linked claim."
                    )
                    (problems if allowed_authorities is None else unresolved).append(
                        message
                    )
            else:
                unresolved.append("Legal support is explicitly unresolved.")
            section_numbers = {
                source.citation.section_number.casefold()
                for source in resolved
                if source.citation.section_number
            }
            if set(SECTION.findall(claim.statement.casefold())) - section_numbers:
                if allowed_authorities is not None and ids - toolbox.authorities.keys():
                    unresolved.append(
                        "A section number could not be independently checked."
                    )
                else:
                    problems.append(
                        "A section number in the claim does not match "
                        "the supplied authorities."
                    )
        if claim.quote:
            source_id, text = claim.quote.source_id, claim.quote.text
            authority = toolbox.authorities.get(source_id)
            item = toolbox.evidence.get(source_id)
            if (
                isinstance(claim, LegalClaim)
                and source_id in claim.authority_ids
                and authority
            ):
                matches = any(text in part for part in authority.excerpts)
            elif source_id in evidence and item:
                matches = text in item.excerpt
                if (
                    isinstance(claim, Fact)
                    and claim.classification == "testimony"
                    and item.kind != "testimony"
                ):
                    problems.append("The cited evidence item is not testimony.")
                if (
                    isinstance(claim, Fact)
                    and claim.classification == "documented"
                    and item.kind not in {"document", "physical_record"}
                ):
                    problems.append("The cited item is not a documented source record.")
                if (
                    isinstance(claim, Fact)
                    and claim.classification == "allegation"
                    and item.kind != "allegation"
                ):
                    problems.append(
                        "The cited evidence item is not labelled as an allegation."
                    )
            else:
                matches = False
            if not matches:
                if (
                    allowed_authorities is not None
                    and source_id.startswith("A-")
                    and (authority is None or authority.partial)
                ):
                    unresolved.append(
                        "The quotation was not found in the "
                        "independently available excerpt."
                    )
                else:
                    problems.append(
                        "The quotation does not match a cited source excerpt."
                    )

        def make(status, message, aspect=None):
            return Check(
                target=target,
                status=status,
                detail=message,
                aspect=aspect
                or (
                    "quotation"
                    if "quot" in message or "excerpt" in message
                    else "identity"
                ),
                claim_id=identity,
                submission_id=submission_id,
            )

        checks.extend(make("invalid", message) for message in problems)
        checks.extend(make("unresolved", message) for message in unresolved)
        checks.extend(
            make("unresolved", message, "support") for message in dict.fromkeys(support)
        )
        if not problems and not unresolved:
            checks.append(
                make(
                    "valid",
                    "Supplied references and any quotation passed "
                    "structural checks. "
                    "Substantive correctness requires human review.",
                    "identity",
                )
            )
    return checks
