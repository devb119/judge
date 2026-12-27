import asyncio
import json
import logging
from functools import partial
from time import perf_counter
from uuid import UUID, uuid4, uuid5

from pydantic import BaseModel, ValidationError

from judge_api.agents.grounding import (
    UNTRUSTED_CITATION,
    check_claims,
    establish_prior,
)
from judge_api.agents.handoff import (
    build_submission,
    check_handoff,
    dossier_fingerprint,
    identify,
    known_claims,
    prompt_view,
    with_statuses,
)
from judge_api.agents.limits import AgentLimits, resolve_limits
from judge_api.agents.mock import fixture_program
from judge_api.agents.registry import PROMPT_VERSION, instructions, profile
from judge_api.agents.safeguards import assess_judge_output
from judge_api.agents.schemas import (
    AssistedReview,
    Check,
    ClarificationAnswer,
    JudgeFinal,
    JudgeFinalResearch,
    JudgeResearch,
    Observation,
    PreliminaryJudgment,
    RebuttalOutput,
    Role,
    RunError,
    RunInput,
    RunResult,
    Submission,
    VerificationOutput,
)
from judge_api.agents.tools import TOOL_DEFINITIONS, Corpus, Toolbox
from judge_api.llm.base import (
    GenerationRequest,
    Message,
    Provider,
    ProviderError,
    Usage,
)
from judge_api.llm.mock_provider import MOCK_MODEL, MockProvider
from judge_api.llm.openai_provider import OpenAIProvider
from judge_api.rag.chunks import token_count
from judge_api.settings import Settings

logger = logging.getLogger(__name__)

# Which earlier roles each task may receive. Initial party submissions never see
# the opposing party, which keeps them independent.
INPUT_ROLES: dict[tuple[str, str], set[str]] = {
    ("prosecution", "initial"): {"evidence", "legal-research"},
    ("defence", "initial"): {"evidence", "legal-research"},
    ("prosecution", "rebuttal"): {
        "evidence",
        "legal-research",
        "prosecution",
        "defence",
    },
    ("defence", "rebuttal"): {"evidence", "legal-research", "prosecution", "defence"},
    ("judge", "initial"): {"evidence", "legal-research", "prosecution", "defence"},
    ("judge", "preliminary"): {"evidence", "legal-research", "prosecution", "defence"},
    ("judge", "clarification-review"): {
        "evidence",
        "legal-research",
        "prosecution",
        "defence",
        "judge",
    },
    ("judge", "final"): {
        "evidence",
        "legal-research",
        "prosecution",
        "defence",
        "judge",
    },
}
OPPOSING = {"prosecution": "defence", "defence": "prosecution"}


def validate_permissions(role: Role, args: RunInput, name: str, consent: bool) -> None:
    case = args.dossier
    task = args.task
    if args.mode == "research" and (
        role != "judge"
        or case.kind == "real"
        or (case.kind == "offline-benchmark" and not case.benchmark_authorised)
    ):
        raise ProviderError(
            "invalid_input",
            "Judge research mode requires an authorised research dossier.",
        )
    if args.assisted_review and role != "verification":
        raise ProviderError(
            "invalid_input", "Assisted review is a Verification Agent option."
        )
    if case.kind == "real" and role not in {"judge", "verification"}:
        raise ProviderError(
            "invalid_input", "Individual submissions require a research dossier."
        )
    if name == "openai" and (
        not consent or case.kind != "fictional" or not case.public_research
    ):
        raise ProviderError(
            "configuration",
            "Remote generation requires explicit consent and public fictional input.",
        )
    if any(sub.case_id != case.case_id for sub in args.submissions):
        raise ProviderError(
            "invalid_input", "A prior submission belongs to a different dossier."
        )
    ids = [sub.submission_id for sub in args.submissions]
    if len(ids) != len(set(ids)):
        raise ProviderError("invalid_input", "A prior submission was supplied twice.")
    roles = {sub.role for sub in args.submissions}
    if role in {"evidence", "legal-research"}:
        if task.kind == "initial" and args.submissions:
            raise ProviderError("invalid_input", "This role takes dossier inputs only.")
    if task.kind == "clarification":
        question = task.question
        if question is None or question.target_role != role:
            raise ProviderError(
                "invalid_input", "A clarification task needs a question for this role."
            )
        permitted = set(question.submission_ids) | {
            sub.submission_id for sub in args.submissions if sub.role == role
        }
        if set(ids) - permitted:
            raise ProviderError(
                "invalid_input",
                "Clarification inputs are limited to the referenced submissions.",
            )
    elif role != "verification":
        allowed = INPUT_ROLES.get((role, task.kind))
        if allowed is not None and roles - allowed:
            raise ProviderError(
                "invalid_input",
                f"The {role} {task.kind} task cannot receive "
                f"{', '.join(sorted(roles - allowed))} submissions.",
            )
        if (
            task.kind == "initial"
            and role in OPPOSING
            and any(sub.kind != "initial" for sub in args.submissions)
        ):
            raise ProviderError(
                "invalid_input",
                "Initial submissions take initial research inputs only.",
            )
    if task.kind == "rebuttal":
        opposing = {
            sub.submission_id
            for sub in args.submissions
            if sub.role == OPPOSING[role] and sub.kind == "initial"
        }
        if not task.rebut_submission_ids or set(task.rebut_submission_ids) - opposing:
            raise ProviderError(
                "invalid_input",
                "A rebuttal must target a supplied opposing initial submission.",
            )


def text_values(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            if key != "quote":
                yield from text_values(item)
    elif isinstance(value, list):
        for item in value:
            yield from text_values(item)


def compact_authority(source) -> dict:
    citation = source.citation
    return {
        "id": source.id,
        "status": source.status,
        "partial": source.partial,
        "excerpts": source.excerpts,
        "act_title": citation.act_title,
        "provision_path": citation.provision_path,
        "section_number": citation.section_number,
        "heading": citation.heading or citation.section_heading,
        "version_id": str(citation.version_id),
        "official_version_id": citation.official_version_id,
        "effective_from": citation.effective_from and str(citation.effective_from),
        "effective_to": citation.effective_to and str(citation.effective_to),
    }


def build_payload(args: RunInput, checks: list[Check], toolbox: Toolbox) -> str:
    statuses: dict[str, str] = {}
    for check in checks:
        if check.claim_id and check.status != "valid":
            if statuses.get(check.claim_id) != "invalid":
                statuses[check.claim_id] = check.status
    seen: dict[tuple, str] = {}
    broken = {
        check.submission_id
        for check in checks
        if check.aspect == "integrity" and check.status == "invalid"
    }

    def view(sub: Submission) -> dict:
        if sub.submission_id in broken:
            # Content that failed its contract is not rendered for the model.
            return {
                "submission_id": str(sub.submission_id),
                "role": sub.role,
                "integrity": "invalid",
            }
        return prompt_view(sub, statuses, seen)

    data = {
        "dossier": args.dossier.model_dump(mode="json"),
        "mode": args.mode,
        "assisted_review": args.assisted_review,
        "task": args.task.model_dump(mode="json"),
        "submissions": [view(sub) for sub in args.submissions],
        "verified_reference_checks": {
            "valid_count": sum(check.status == "valid" for check in checks),
            "findings": [
                check.model_dump(mode="json")
                for check in checks
                if check.status != "valid"
            ],
        },
        "resolved_sources": [
            compact_authority(source) for source in toolbox.authorities.values()
        ],
    }
    return json.dumps(data, ensure_ascii=False)


def reference_checks(
    output: BaseModel, args: RunInput, toolbox: Toolbox, known: dict
) -> list[Check]:
    """Structural checks that tie task-specific fields to known records."""
    problems: list[tuple[str, str]] = []
    task = args.task

    def claims(target: str, ids):
        if set(ids) - known.keys():
            problems.append((target, "The output references an unknown claim ID."))

    def authorities(target: str, ids):
        if set(ids) - toolbox.authorities.keys():
            problems.append(
                (target, "The output references an authority outside this run.")
            )

    def evidence(target: str, ids):
        if set(ids) - toolbox.evidence.keys():
            problems.append((target, "The output references an unknown evidence ID."))

    if isinstance(output, ClarificationAnswer):
        if task.question is None or output.question_id != task.question.id:
            problems.append(
                ("question_id", "The answer does not reference the asked question.")
            )
    if isinstance(output, RebuttalOutput):
        targets = {
            claim.id
            for sub in args.submissions
            if sub.submission_id in task.rebut_submission_ids
            for claim in [*sub.facts, *sub.legal_claims]
        }
        for index, challenge in enumerate(output.challenges):
            where = f"challenges[{index}]"
            if challenge.target_claim_id not in targets:
                problems.append(
                    (
                        where,
                        "A rebuttal targets a claim outside the opposing submission.",
                    )
                )
            authorities(where, challenge.authority_ids)
            evidence(where, challenge.evidence_ids)
    if isinstance(output, PreliminaryJudgment | JudgeFinal):
        claims("unsupported_claim_ids", getattr(output, "unsupported_claim_ids", []))
        for index, row in enumerate(output.competing_interpretations):
            claims(f"competing_interpretations[{index}]", row.claim_ids)
    if isinstance(output, JudgeFinal):
        findings = {finding.id for finding in task.findings}
        for index, row in enumerate(output.verification_responses):
            if row.finding_id not in findings:
                problems.append(
                    (
                        f"verification_responses[{index}]",
                        "The response names an unknown verification finding.",
                    )
                )
    for index, row in enumerate(getattr(output, "analysis", [])):
        if isinstance(row, Observation):
            claims(f"analysis[{index}]", row.claim_ids)
            authorities(f"analysis[{index}]", row.authority_ids)
    if isinstance(output, AssistedReview):
        for index, row in enumerate(output.observations):
            claims(f"observations[{index}]", row.claim_ids)
    return [
        Check(target=target, status="invalid", detail=detail, aspect="structure")
        for target, detail in problems
    ]


def research_finding_allowed(
    generated, args: RunInput, checks: list[Check], found
) -> bool:
    if generated.simulated_finding == "undetermined":
        return True
    if args.task.kind == "final" and not args.task.simulated_finding_permitted:
        return False
    unresolved = [
        *generated.unresolved,
        *getattr(generated, "unresolved_factual", []),
        *getattr(generated, "unresolved_legal", []),
    ]
    return not (
        generated.disposition != "review"
        or unresolved
        or any(check.status != "valid" for check in checks)
        or not any(f.classification in {"documented", "testimony"} for f in found.facts)
        or not any(c.basis == "source-linked" for c in found.legal)
    )


async def run_agent(
    role: Role,
    args: RunInput,
    settings: Settings,
    *,
    corpus: Corpus | None = None,
    provider_name: str | None = None,
    model: str | None = None,
    consent: bool = False,
    provider: Provider | None = None,
    limits: AgentLimits | None = None,
    remote_embedding: bool = False,
) -> RunResult:
    start = perf_counter()
    run_id: UUID = args.run_id or uuid4()
    fingerprint = dossier_fingerprint(args.dossier)
    task = args.task
    deterministic = role == "verification" and not args.assisted_review
    name = (
        "deterministic" if deterministic else (provider_name or settings.llm_provider)
    )
    identity = (
        None
        if deterministic
        else (MOCK_MODEL if name == "mock" else model or settings.llm_model)
    )
    toolbox = Toolbox(args.dossier, None, (), 0)
    checks: list[Check] = []
    output = None
    submission: Submission | None = None
    error = None
    usage = Usage()
    estimate = Usage()
    try:
        limits = limits or resolve_limits(settings, role)
        validate_permissions(role, args, name, consent)
        selected = profile(role, args.mode == "research", task.kind)
        calls = (
            selected.max_calls
            if limits.max_tool_calls is None
            else min(selected.max_calls, limits.max_tool_calls)
        )
        toolbox = Toolbox(
            args.dossier,
            corpus,
            selected.tools,
            calls,
            limits=limits,
            remote_embedding=remote_embedding,
        )
        async with asyncio.timeout(settings.llm_timeout_seconds):
            integrity = [
                check
                for prior in args.submissions
                for check in check_handoff(prior, args.dossier)
            ]
            checks.extend(integrity)
            if role != "verification" and any(
                check.status == "invalid" for check in integrity
            ):
                raise ProviderError(
                    "invalid_input",
                    "A prior submission failed handoff integrity checks.",
                )
            checks.extend(await establish_prior(args.submissions, toolbox))
            for prior in args.submissions:
                checks.extend(
                    check_claims(
                        prior.facts,
                        prior.legal_claims,
                        toolbox,
                        allowed_authorities={
                            ref.id for ref in prior.authority_locators
                        },
                        target_prefix=f"{prior.role}/{prior.submission_id}/",
                        submission_id=prior.submission_id,
                    )
                )
            if role == "verification":
                if not args.submissions:
                    checks.append(
                        Check(
                            target="submissions",
                            status="unresolved",
                            detail="No prior submission was supplied for verification.",
                        )
                    )
                output = VerificationOutput(
                    reference_checks=checks.copy(),
                    substantive_review=None,
                    substantive_status="unassessed",
                )
            if not deterministic:
                if name == "openai" and (
                    not identity or not settings.llm_openai_api_key
                ):
                    raise ProviderError(
                        "configuration", "Set the generative OpenAI key and model."
                    )
                if provider is not None and provider.name != name:
                    raise ProviderError(
                        "configuration", "The configured provider and adapter disagree."
                    )
                if provider is None:
                    if name == "mock":
                        provider = MockProvider(partial(fixture_program, role))
                    elif name == "openai":
                        provider = OpenAIProvider(
                            settings.llm_openai_api_key.get_secret_value()
                        )
                    else:
                        raise ProviderError(
                            "configuration", "Unknown generative provider."
                        )
                payload = build_payload(args, checks, toolbox)
                estimate.input_tokens = token_count(payload)
                if estimate.input_tokens > limits.max_input_tokens:
                    raise ProviderError(
                        "invalid_input",
                        "Dossier and submissions exceed the input budget.",
                    )
                result = await provider.generate(
                    GenerationRequest(
                        model=identity,
                        instructions=instructions(
                            role, args.mode == "research", task.kind
                        ),
                        messages=(Message("user", payload),),
                        schema=selected.output,
                        tools=tuple(TOOL_DEFINITIONS[key] for key in selected.tools),
                        max_tool_calls=calls,
                        max_output_tokens=limits.max_output_tokens,
                        timeout_seconds=settings.llm_timeout_seconds,
                        reasoning_effort=settings.llm_reasoning_effort,
                    ),
                    toolbox.execute,
                )
                identity, usage = result.model, result.usage
                generated = selected.output.model_validate(result.output.model_dump())
                estimate.output_tokens = token_count(generated.model_dump_json())
                strings = list(text_values(generated.model_dump()))
                if any(UNTRUSTED_CITATION.search(text) for text in strings):
                    raise ProviderError(
                        "grounding",
                        "Unstructured quotation or citation in generated text.",
                    )
                known = known_claims(args.submissions)
                structural = reference_checks(generated, args, toolbox, known)
                if role == "judge":
                    structural += assess_judge_output(generated, args.dossier)
                checks.extend(structural)
                if role == "verification":
                    if structural:
                        raise ProviderError(
                            "grounding",
                            "Advisory review referenced unknown claims.",
                        )
                    output = VerificationOutput(
                        reference_checks=[
                            check for check in checks if check not in structural
                        ],
                        substantive_review=generated,
                        substantive_status="advisory",
                    )
                else:
                    submission_id = uuid5(run_id, "submission")
                    found = identify(generated, submission_id)
                    own = check_claims(
                        found.facts,
                        found.legal,
                        toolbox,
                        submission_id=submission_id,
                    )
                    checks.extend(own)
                    if any(c.aspect == "safeguard" for c in structural):
                        raise ProviderError(
                            "grounding",
                            "Judge output contains outcome or sentencing language.",
                        )
                    if any(c.status == "invalid" for c in [*own, *structural]):
                        raise ProviderError(
                            "grounding",
                            "Generated claims failed reference or quotation checks.",
                        )
                    if isinstance(
                        generated, JudgeResearch | JudgeFinalResearch
                    ) and not research_finding_allowed(generated, args, checks, found):
                        raise ProviderError(
                            "grounding",
                            (
                                "A simulated finding requires resolved evidence "
                                "and legal support."
                            ),
                        )
                    found = with_statuses(found, own)
                    submission = build_submission(
                        output=generated,
                        found=found,
                        submission_id=submission_id,
                        run_id=run_id,
                        dossier=args.dossier,
                        fingerprint=fingerprint,
                        role=role,
                        task=task,
                        authorities=toolbox.authorities,
                        coverage=toolbox.coverage,
                        warnings=toolbox.warnings,
                        checks=own,
                        provider=name,
                        model=identity,
                        prompt_version=PROMPT_VERSION,
                        reviewed=[sub.submission_id for sub in args.submissions],
                    )
                    output = generated
    except ProviderError as exc:
        if exc.usage.requests:
            usage = exc.usage
        error = RunError(code=exc.code, message=str(exc), retryable=exc.retryable)
    except TimeoutError:
        error = RunError(
            code="timeout",
            message="Agent run exceeded its time budget.",
            retryable=True,
        )
    except ValidationError:
        error = RunError(
            code="invalid_output", message="Agent output failed structured validation."
        )
    except ValueError as exc:
        error = RunError(code="configuration", message=str(exc))
    except Exception:  # noqa: BLE001 - isolate unexpected failures per agent run
        logger.exception("Unexpected agent failure for role %s", role)
        error = RunError(code="internal", message="Unexpected agent failure.")

    if error is not None:
        # A failed run never exposes a partially generated submission. The
        # Verification Agent keeps its deterministic reference checks.
        submission = None
        if role != "verification":
            output = None
    return RunResult(
        run_id=run_id,
        role=role,
        case_id=args.dossier.case_id,
        dossier_fingerprint=fingerprint,
        mode=args.mode,
        task=task.kind,
        stage=task.stage,
        round=task.round,
        provider=name,
        model=identity,
        prompt_version=PROMPT_VERSION,
        status="failed" if error else "completed",
        usage=usage,
        estimated_usage=estimate,
        embedding_usage=toolbox.embedding_usage,
        duration_ms=round((perf_counter() - start) * 1000),
        output=output,
        error=error,
        authorities=list(toolbox.authorities.values()),
        coverage=toolbox.coverage,
        warnings=toolbox.warnings,
        tools=toolbox.records,
        checks=checks,
        submission=submission,
    )
