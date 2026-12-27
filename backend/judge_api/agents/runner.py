import asyncio
import json
from functools import partial
from time import perf_counter

from pydantic import ValidationError

from judge_api.agents.grounding import (
    OUTCOME,
    UNTRUSTED_CITATION,
    check_claims,
    establish_prior,
    flat_facts,
)
from judge_api.agents.mock import fixture_program
from judge_api.agents.registry import PROMPT_VERSION, instructions, profile
from judge_api.agents.schemas import (
    AuthorityLocator,
    Check,
    JudgeResearch,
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


def validate_permissions(role: Role, args: RunInput, name: str, consent: bool) -> None:
    case = args.dossier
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
    if args.submissions and role in {"evidence", "legal-research"}:
        raise ProviderError("invalid_input", "This role takes dossier inputs only.")
    if role == "judge" and any(
        sub.role not in {"prosecution", "defence"} for sub in args.submissions
    ):
        raise ProviderError(
            "invalid_input",
            "Judge accepts explicitly supplied prosecution and defence submissions.",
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
) -> RunResult:
    start = perf_counter()
    deterministic = role == "verification" and not args.assisted_review
    name = (
        "deterministic" if deterministic else (provider_name or settings.llm_provider)
    )
    identity = (
        None
        if deterministic
        else (MOCK_MODEL if name == "mock" else model or settings.llm_model)
    )
    selected = profile(role, args.mode == "research")
    toolbox = Toolbox(args.dossier, corpus, selected.tools, selected.max_calls)
    checks: list[Check] = []
    output = None
    submission = None
    error = None
    usage = Usage()
    try:
        validate_permissions(role, args, name, consent)
        async with asyncio.timeout(settings.llm_timeout_seconds):
            checks.extend(await establish_prior(args.submissions, toolbox))
            for index, prior in enumerate(args.submissions, 1):
                checks.extend(
                    check_claims(
                        prior.facts,
                        prior.legal_claims,
                        toolbox,
                        allowed_authorities={
                            ref.id for ref in prior.authority_locators
                        },
                        target_prefix=f"{prior.role}-{index}/",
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
                data = args.model_dump(mode="json")
                data["verified_reference_checks"] = [
                    check.model_dump() for check in checks
                ]
                data["resolved_sources"] = [
                    source.model_dump(mode="json")
                    for source in toolbox.authorities.values()
                ]
                payload = json.dumps(data, ensure_ascii=False)
                if token_count(payload) > 8500:
                    raise ProviderError(
                        "invalid_input",
                        "Dossier and submissions exceed the input budget.",
                    )
                result = await provider.generate(
                    GenerationRequest(
                        model=identity,
                        instructions=instructions(role, args.mode == "research"),
                        messages=(Message("user", payload),),
                        schema=selected.output,
                        tools=tuple(TOOL_DEFINITIONS[key] for key in selected.tools),
                        max_tool_calls=selected.max_calls,
                        max_output_tokens=settings.llm_max_output_tokens,
                        timeout_seconds=settings.llm_timeout_seconds,
                        reasoning_effort=settings.llm_reasoning_effort,
                    ),
                    toolbox.execute,
                )
                identity, usage = result.model, result.usage
                generated = selected.output.model_validate(result.output.model_dump())
                strings = list(text_values(generated.model_dump()))
                if any(UNTRUSTED_CITATION.search(text) for text in strings):
                    raise ProviderError(
                        "grounding",
                        "Unstructured quotation or citation in generated text.",
                    )
                if (
                    role == "judge"
                    and args.mode == "assistance"
                    and any(OUTCOME.search(s) for s in strings)
                ):
                    raise ProviderError(
                        "grounding",
                        "Assistance output contains outcome or sentencing language.",
                    )
                if role == "verification":
                    output = VerificationOutput(
                        reference_checks=checks.copy(),
                        substantive_review=generated,
                        substantive_status="advisory",
                    )
                else:
                    facts = flat_facts(generated)
                    own = check_claims(facts, generated.legal_claims, toolbox)
                    checks.extend(own)
                    if any(check.status == "invalid" for check in own):
                        raise ProviderError(
                            "grounding",
                            "Generated claims failed reference or quotation checks.",
                        )
                    if (
                        isinstance(generated, JudgeResearch)
                        and generated.simulated_finding != "undetermined"
                        and (
                            generated.disposition != "review"
                            or generated.unresolved
                            or any(check.status != "valid" for check in checks)
                            or not any(
                                f.classification in {"documented", "testimony"}
                                for f in facts
                            )
                            or not any(
                                c.basis == "source-linked"
                                for c in generated.legal_claims
                            )
                        )
                    ):
                        raise ProviderError(
                            "grounding",
                            (
                                "A simulated finding requires resolved evidence "
                                "and legal support."
                            ),
                        )
                    output = generated
                    used = {
                        key
                        for claim in generated.legal_claims
                        for key in claim.authority_ids
                    }
                    submission = Submission(
                        case_id=args.dossier.case_id,
                        role=role,
                        facts=facts,
                        legal_claims=generated.legal_claims,
                        authority_locators=[
                            AuthorityLocator(
                                id=key,
                                version_id=toolbox.authorities[key].citation.version_id,
                                provision_path=toolbox.authorities[
                                    key
                                ].citation.provision_path,
                            )
                            for key in sorted(used)
                        ],
                    )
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

    return RunResult(
        role=role,
        case_id=args.dossier.case_id,
        mode=args.mode,
        provider=name,
        model=identity,
        prompt_version=PROMPT_VERSION,
        status="failed" if error else "completed",
        usage=usage,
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
