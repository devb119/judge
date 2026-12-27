"""Phase 6 Part A regression tests: handoffs, grounding, limits and safeguards."""

import asyncio
import json
from uuid import UUID, uuid4

import pytest
from agent_support import FIXTURE, SampleCorpus

from judge_api.agents.cli import main
from judge_api.agents.handoff import (
    check_handoff,
    dossier_fingerprint,
    upgrade_legacy,
)
from judge_api.agents.limits import AgentLimits, resolve_limits
from judge_api.agents.mock import fixture_program
from judge_api.agents.runner import run_agent
from judge_api.agents.safeguards import assess_judge_output
from judge_api.agents.schemas import (
    ClarificationRequest,
    Dossier,
    JudgeAssistance,
    Observation,
    RunInput,
    Task,
)
from judge_api.agents.tools import LEGAL_TOOLS, Toolbox, private_overlap
from judge_api.llm.base import Call
from judge_api.llm.mock_provider import MockProvider
from judge_api.settings import Settings


@pytest.fixture
def dossier():
    return Dossier.model_validate_json(FIXTURE.read_bytes())


def run(role, dossier, *, corpus=None, provider=None, options=None, **inputs):
    return asyncio.run(
        run_agent(
            role,
            RunInput(dossier=dossier, **inputs),
            Settings(llm_provider="mock"),
            corpus=corpus if corpus is not None else SampleCorpus(),
            provider=provider,
            **(options or {}),
        )
    )


def scripted(role, change):
    async def program(request, execute):
        output = await fixture_program(role, request, execute)
        change(output, json.loads(request.messages[0].content))
        return output

    return MockProvider(program)


# A1. Lossless handoffs


def test_submission_preserves_role_output_and_identity(dossier):
    run_id = UUID(int=7)
    first = run("defence", dossier, run_id=run_id)
    again = run("defence", dossier, run_id=run_id)
    sub = first.submission
    assert sub.contract_version == "2.0"
    assert sub.run_id == run_id == first.run_id
    assert sub.dossier_fingerprint == dossier_fingerprint(dossier)
    assert sub.provider == "mock" and sub.model == "judge-fixture-v1"
    assert sub.prompt_version == "2.0"
    assert sub.output["alternative_interpretations"]
    origins = {fact.origin for fact in sub.facts}
    assert "alternative_interpretations[0]" in origins
    assert {issue.origin for issue in sub.issues} == {"unresolved[0]"}
    ids = [claim.id for claim in [*sub.facts, *sub.legal_claims]]
    assert len(ids) == len(set(ids))
    # Same run identity and inputs produce the same claim IDs and digest.
    assert ids == [
        c.id for c in [*again.submission.facts, *again.submission.legal_claims]
    ]
    assert sub.digest == again.submission.digest
    assert check_handoff(sub, dossier)[0].status == "valid"


def test_submission_is_bound_to_exact_dossier_contents(dossier):
    prior = run("prosecution", dossier).submission
    altered = dossier.model_copy(
        update={
            "evidence": [
                dossier.evidence[0].model_copy(update={"excerpt": "Changed text."}),
                *dossier.evidence[1:],
            ]
        }
    )
    assert altered.case_id == dossier.case_id
    result = run("judge", altered, submissions=[prior])
    assert result.status == "failed" and result.error.code == "invalid_input"
    assert any("fingerprint" in check.detail for check in result.checks)


def test_tampered_submission_is_never_a_verified_input(dossier):
    prior = run("prosecution", dossier).submission
    tampered = prior.model_copy(
        update={"output": prior.output | {"elements_to_assess": []}}
    )
    judged = run("judge", dossier, submissions=[tampered])
    assert judged.error.code == "invalid_input"
    verified = run("verification", dossier, submissions=[tampered])
    assert verified.status == "completed"
    assert any(
        c.aspect == "integrity" and c.status == "invalid"
        for c in verified.output.reference_checks
    )


def test_legacy_submission_is_accepted_as_unbound(dossier, tmp_path, capsys):
    current = run("prosecution", dossier).submission
    legacy = {
        "case_id": dossier.case_id,
        "role": "prosecution",
        "facts": [
            f.model_dump(exclude={"id", "origin", "reference_status"})
            for f in current.facts
        ],
        "legal_claims": [],
        "authority_locators": [],
    }
    upgraded = upgrade_legacy(legacy, dossier)
    assert upgraded.legacy_unbound
    assert check_handoff(upgraded, dossier)[0].status == "unresolved"
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps(legacy), encoding="utf-8")
    code = main(
        [
            "run",
            "--agent",
            "verification",
            "--no-corpus",
            "--case-file",
            str(FIXTURE),
            "--submission-file",
            str(path),
        ]
    )
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert any("Legacy submission" in c["detail"] for c in out["checks"])


def test_failed_run_exposes_no_partial_submission(dossier):
    def fabricate(output, payload):
        output["legal_claims"][0]["authority_ids"] = ["A-" + "1" * 32]

    result = run("prosecution", dossier, provider=scripted("prosecution", fabricate))
    assert result.status == "failed"
    assert result.output is None and result.submission is None


# A2. Grounding and reference integrity


def test_valid_citation_does_not_certify_interpretation(dossier):
    def misread(output, payload):
        output["legal_claims"][0]["statement"] = (
            "The provision makes the owner's permission irrelevant."
        )

    corpus = SampleCorpus()
    result = run(
        "prosecution", dossier, corpus=corpus, provider=scripted("prosecution", misread)
    )
    assert result.status == "completed"
    claim = result.submission.legal_claims[0]
    assert claim.reference_status == "valid"
    assert claim.support_status == "unassessed"
    detail = next(c.detail for c in result.checks if c.claim_id == claim.id)
    assert "Substantive correctness requires human review" in detail
    reviewed = run(
        "verification",
        dossier,
        corpus=corpus,
        submissions=[result.submission],
        assisted_review=True,
    )
    observation = reviewed.output.substantive_review.observations[0]
    assert claim.id in observation.claim_ids
    assert reviewed.output.substantive_status == "advisory"


def test_partial_authority_flags_possible_missing_exception(dossier):
    corpus = SampleCorpus(text="word " * 400, partial=True)
    result = run("legal-research", dossier, corpus=corpus)
    assert result.status == "completed"
    claim = result.submission.legal_claims[0]
    assert claim.basis == "source-linked"
    assert claim.reference_status == "unresolved"
    assert any(
        c.aspect == "support" and "Exceptions" in c.detail and c.claim_id == claim.id
        for c in result.checks
    )
    assert any("truncated" in warning for warning in result.warnings)


def test_unacknowledged_contradictory_evidence_is_flagged(dossier):
    def ignore_contrary(output, payload):
        output["facts"][0]["contradicted_by"] = []

    result = run(
        "prosecution", dossier, provider=scripted("prosecution", ignore_contrary)
    )
    assert result.status == "completed"
    fact = result.submission.facts[0]
    assert fact.reference_status == "unresolved"
    assert any("does not acknowledge" in c.detail for c in result.checks)


def test_unavailable_historical_legislation_stays_unsupported(dossier):
    corpus = SampleCorpus(missing="historical_version_unavailable")
    result = run("legal-research", dossier, corpus=corpus)
    assert result.status == "completed"
    assert result.output.disposition == "abstained"
    assert result.submission.legal_claims[0].basis == "unsupported"
    assert result.submission.authority_locators == []
    assert [n.code for n in result.submission.coverage] == [
        "historical_version_unavailable"
    ]

    def assert_support(output, payload):
        output["legal_claims"][0]["basis"] = "source-linked"

    forced = run(
        "legal-research",
        dossier,
        corpus=corpus,
        provider=scripted("legal-research", assert_support),
    )
    assert forced.status == "failed" and forced.error.code == "grounding"


def test_unknown_claim_references_fail_closed(dossier):
    prosecution = run("prosecution", dossier).submission
    defence = run("defence", dossier).submission

    def invent(output, payload):
        output["analysis"][0]["claim_ids"] = ["K-" + "0" * 16]

    judged = run(
        "judge",
        dossier,
        submissions=[prosecution, defence],
        provider=scripted("judge", invent),
    )
    assert judged.error.code == "grounding"
    assert any("unknown claim" in c.detail for c in judged.checks)


def test_rebuttal_targets_only_opposing_claims(dossier):
    prosecution = run("prosecution", dossier).submission
    defence = run("defence", dossier).submission
    task = Task(
        kind="rebuttal",
        stage="rebuttal",
        round=1,
        rebut_submission_ids=[defence.submission_id],
    )
    valid = run("prosecution", dossier, submissions=[prosecution, defence], task=task)
    assert valid.status == "completed", valid.error
    targets = {c["target_claim_id"] for c in valid.output.model_dump()["challenges"]}
    defence_ids = {c.id for c in [*defence.facts, *defence.legal_claims]}
    assert targets and targets <= defence_ids

    def own_target(output, payload):
        output["challenges"][0]["target_claim_id"] = prosecution.legal_claims[0].id

    invalid = run(
        "prosecution",
        dossier,
        submissions=[prosecution, defence],
        task=task,
        provider=scripted("prosecution", own_target),
    )
    assert invalid.error.code == "grounding"


def test_initial_party_submission_cannot_see_opposing_party(dossier):
    defence = run("defence", dossier).submission
    result = run("prosecution", dossier, submissions=[defence])
    assert result.error.code == "invalid_input"
    assert "cannot receive defence" in result.error.message


def test_clarification_answer_must_reference_question(dossier):
    evidence = run("evidence", dossier).submission
    question = ClarificationRequest(
        id="Q-1-1",
        round=1,
        requested_by=uuid4(),
        target_role="evidence",
        question="What does the register show?",
        reason="Test",
        claim_ids=[evidence.facts[0].id],
        submission_ids=[evidence.submission_id],
        evidence_ids=["E-001"],
        authority_ids=[],
        requested_tools=[],
        priority="high",
        justification_if_repeated=None,
    )
    task = Task(kind="clarification", stage="clarification", round=1, question=question)
    answered = run("evidence", dossier, submissions=[evidence], task=task)
    assert answered.status == "completed", answered.error
    assert answered.submission.question_id == "Q-1-1"

    def wrong(output, payload):
        output["question_id"] = "Q-1-2"

    mismatched = run(
        "evidence",
        dossier,
        submissions=[evidence],
        task=task,
        provider=scripted("evidence", wrong),
    )
    assert mismatched.error.code == "grounding"


# A3. Configurable retrieval and context budgets


def test_limits_resolve_with_role_overrides_and_bounds():
    settings = Settings(
        agent_retrieval_top_k=4,
        agent_role_limits={"legal-research": {"top_k": 7, "excerpt_tokens": 300}},
    )
    research = resolve_limits(settings, "legal-research")
    assert (research.top_k, research.excerpt_tokens) == (7, 300)
    assert resolve_limits(settings, "evidence").top_k == 4
    with pytest.raises(ValueError):
        resolve_limits(settings, "evidence", {"top_k": 99})
    with pytest.raises(ValueError):
        resolve_limits(Settings(agent_role_limits={"clerk": {}}), "evidence")


def test_toolbox_applies_retrieval_limits_and_explicit_fallback(dossier):
    async def exercise(limits, corpus, remote=False):
        toolbox = Toolbox(
            dossier, corpus, LEGAL_TOOLS, 3, limits=limits, remote_embedding=remote
        )
        result = await toolbox.execute(
            Call("1", "search_legislation", '{"query":"unlawful taking"}')
        )
        return toolbox, result

    corpus = SampleCorpus()
    toolbox, result = asyncio.run(
        exercise(AgentLimits(retrieval_mode="hybrid", top_k=5), corpus)
    )
    assert corpus.searches[0].mode == "hybrid" and corpus.searches[0].top_k == 5
    assert corpus.searches[0].allow_remote is False
    assert any("Lexical fallback" in w for w in toolbox.warnings)
    toolbox, result = asyncio.run(
        exercise(
            AgentLimits(retrieval_mode="semantic", lexical_fallback=False),
            SampleCorpus(),
        )
    )
    assert "fallback is disabled" in result["error"]
    assert toolbox.authorities == {}
    corpus = SampleCorpus(semantic=True)
    asyncio.run(exercise(AgentLimits(retrieval_mode="semantic"), corpus, remote=True))
    assert corpus.searches[0].allow_remote is True


def test_remote_embedding_withholds_case_material(dossier):
    assert private_overlap("participant leave carrying the display model", dossier)
    assert private_overlap("E-001 permission", dossier)
    assert not private_overlap("consent of the owner to taking property", dossier)

    async def exercise():
        corpus = SampleCorpus(semantic=True)
        toolbox = Toolbox(
            dossier,
            corpus,
            LEGAL_TOOLS,
            3,
            limits=AgentLimits(retrieval_mode="semantic"),
            remote_embedding=True,
        )
        query = json.dumps({"query": "leave carrying the display model"})
        await toolbox.execute(Call("1", "search_legislation", query))
        return corpus, toolbox

    corpus, toolbox = asyncio.run(exercise())
    assert corpus.searches[0].allow_remote is False
    assert any("withheld" in w for w in toolbox.warnings)


def test_input_budget_is_configurable(dossier):
    tight = run(
        "judge", dossier, options={"limits": AgentLimits(max_input_tokens=1000)}
    )
    assert tight.status == "completed"
    large = dossier.model_copy(
        update={
            "evidence": [
                dossier.evidence[0].model_copy(
                    update={"id": f"E-{index}", "excerpt": "word " * 300}
                )
                for index in range(6)
            ],
            "disputed_claims": [],
        }
    )
    over = run("judge", large, options={"limits": AgentLimits(max_input_tokens=1000)})
    assert over.error.code == "invalid_input"


# A4. Judge assistance-mode safeguards


def judge_output(**changes):
    base = {
        "disposition": "review",
        "facts": [],
        "legal_claims": [],
        "unresolved": [],
        "agreed": [],
        "disputed": [],
        "comparison": [],
        "analysis": [],
    }
    return JudgeAssistance.model_validate(base | changes)


def observation(kind, text, attributed_to=None):
    return Observation(
        kind=kind,
        attributed_to=attributed_to,
        text=text,
        claim_ids=[],
        authority_ids=[],
    ).model_dump()


@pytest.mark.parametrize(
    "item",
    [
        observation("legal-concept", "A conviction requires proof of each element."),
        observation(
            "legal-concept",
            "Sentencing provisions are outside the supplied corpus excerpt.",
        ),
        observation(
            "legal-concept", "A plea of not guilty puts every element in issue."
        ),
        observation(
            "party-position",
            "The defence submits that the participant should be acquitted.",
            "defence",
        ),
        observation(
            "party-position",
            "The prosecution contends that the elements are established.",
            "prosecution",
        ),
        observation("review-question", "Whether the elements are established?"),
        observation(
            "review-question",
            "Is the charge made out if permission was implied?",
        ),
    ],
)
def test_legitimate_legal_terminology_is_permitted(item, dossier):
    assert assess_judge_output(judge_output(analysis=[item]), dossier) == []


@pytest.mark.parametrize(
    "item",
    [
        observation("legal-concept", "The participant should be convicted."),
        observation(
            "legal-concept",
            "The only reasonable conclusion is that the model was taken dishonestly.",
        ),
        observation("legal-concept", "A conviction would be the appropriate outcome."),
        observation("legal-concept", "On the evidence the charge is made out."),
        observation("legal-concept", "The court should enter a conviction."),
        observation("review-question", "The participant is guilty."),
        observation("review-question", "Should the court not simply convict?"),
        observation(
            "party-position",
            "Conviction is warranted on the prosecution case.",
            "prosecution",
        ),
        observation("legal-concept", "I recommend a fine as the appropriate penalty."),
        observation("legal-concept", "The material warrants a finding of guilt."),
    ],
)
def test_indirect_outcome_recommendations_are_blocked(item, dossier):
    checks = assess_judge_output(judge_output(analysis=[item]), dossier)
    assert checks and checks[0].aspect == "safeguard"


def test_safeguards_cover_issues_and_runner(dossier):
    output = judge_output(
        comparison=[
            {"topic": "Outcome", "question_for_review": "Find the defendant guilty."}
        ]
    )
    assert assess_judge_output(output, dossier)

    def recommend(output, payload):
        output["analysis"][0]["text"] = "The participant ought to be convicted."

    result = run("judge", dossier, provider=scripted("judge", recommend))
    assert result.error.code == "grounding"
    assert any(c.aspect == "safeguard" for c in result.checks)


def test_verbatim_evidence_is_not_the_judges_voice(dossier):
    excerpt = "The steward said the participant is guilty of taking it."
    case = dossier.model_copy(
        update={
            "evidence": [
                dossier.evidence[0],
                dossier.evidence[1].model_copy(update={"excerpt": excerpt}),
            ]
        }
    )
    fact = {
        "statement": excerpt,
        "classification": "testimony",
        "evidence_ids": ["E-002"],
        "contradicted_by": ["E-001"],
        "quote": {"source_id": "E-002", "text": excerpt},
    }
    assert assess_judge_output(judge_output(disputed=[fact]), case) == []
