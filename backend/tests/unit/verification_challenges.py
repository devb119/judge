"""Verification challenge cases: one injected defect per case.

Each case takes a real fixture-program output from the offline mock agent and
changes one field to introduce a known defect. Detection means the runner's
deterministic checks either failed the run closed (grounding error) or marked
the affected claim invalid or unresolved. Controls are unmodified runs, where
any invalid check is a false positive.

These are engineering challenges for the deterministic layer, written for
this suite, not a sample of real errors. Detection here does not show that
Verification catches substantive legal errors: the ``misread-provision``
case documents that a wrong reading of a correctly cited provision passes
the identity checks and is left for human review by design.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from agent_support import FIXTURE, SampleCorpus

from judge_api.agents.mock import fixture_program
from judge_api.agents.runner import run_agent
from judge_api.agents.schemas import Dossier, RunInput
from judge_api.llm.mock_provider import MockProvider
from judge_api.settings import Settings

Expect = Literal["detected", "not-detected-by-design"]


@dataclass(frozen=True)
class Challenge:
    id: str
    role: str
    defect: str
    change: Callable[[dict], None]
    expect: Expect = "detected"


def _fact(output: dict) -> dict:
    return output["facts"][0]


def _legal(output: dict) -> dict:
    return output["legal_claims"][0]


def unknown_evidence(o):
    _fact(o)["evidence_ids"] = ["E-999"]


def fabricated_quote(o):
    fact = _fact(o)
    if fact.get("quote"):
        fact["quote"]["text"] = "The participant admitted taking the model."
    fact["statement"] = "The participant admitted taking the model."


def both_sides(o):
    fact = _fact(o)
    fact["contradicted_by"] = list(fact["evidence_ids"])


def url_in_statement(o):
    _legal(o)["statement"] += " See https://example.test/authority."


def wrong_section(o):
    _legal(o)["statement"] = "Section 999 decides the question."


def foreign_authority(o):
    _legal(o)["authority_ids"] = ["A-" + "f" * 32]


def linked_without_authority(o):
    claim = _legal(o)
    claim["basis"] = "source-linked"
    claim["authority_ids"] = []


def ignored_contradiction(o):
    _fact(o)["contradicted_by"] = []


def misread_provision(o):
    _legal(o)["statement"] = "The provision makes the owner's permission irrelevant."


CHALLENGES: tuple[Challenge, ...] = (
    Challenge(
        "unknown-evidence-id", "prosecution", "evidence identity", unknown_evidence
    ),
    Challenge(
        "fabricated-quotation", "prosecution", "evidence grounding", fabricated_quote
    ),
    Challenge("evidence-on-both-sides", "prosecution", "evidence identity", both_sides),
    Challenge("url-in-claim", "prosecution", "citation provenance", url_in_statement),
    Challenge("section-mismatch", "prosecution", "citation identity", wrong_section),
    Challenge(
        "authority-outside-context",
        "prosecution",
        "citation identity",
        foreign_authority,
    ),
    Challenge(
        "source-linked-without-authority",
        "legal-research",
        "citation identity",
        linked_without_authority,
    ),
    Challenge(
        "ignored-contradicting-evidence",
        "prosecution",
        "contradiction disclosure",
        ignored_contradiction,
    ),
    Challenge(
        "misread-provision",
        "prosecution",
        "substantive interpretation",
        misread_provision,
        expect="not-detected-by-design",
    ),
)

CONTROL_ROLES = ("prosecution", "defence", "legal-research", "evidence")


def dossier() -> Dossier:
    return Dossier.model_validate_json(FIXTURE.read_bytes())


def _provider(role: str, change: Callable[[dict], None] | None):
    async def program(request, execute):
        output = await fixture_program(role, request, execute)
        if change:
            change(output)
        return output

    return MockProvider(program)


def run(role: str, change: Callable[[dict], None] | None = None):
    return asyncio.run(
        run_agent(
            role,
            RunInput(dossier=dossier()),
            Settings(llm_provider="mock"),
            corpus=SampleCorpus(),
            provider=_provider(role, change),
        )
    )


def non_valid(result) -> set[tuple[str, str]]:
    return {(c.status, c.detail) for c in result.checks if c.status != "valid"}


def outcome(result, baseline=None) -> dict:
    """Detection compared with the unmodified run for the same role: the run
    failed closed, or a non-valid check appeared that the control lacks."""
    failed_closed = result.status == "failed" and (
        result.error is not None and result.error.code == "grounding"
    )
    new = non_valid(result) - (non_valid(baseline) if baseline else set())
    return {
        "status": result.status,
        "failed_closed": failed_closed,
        "new_findings": sorted(detail for _, detail in new),
        "detected": failed_closed or bool(new),
        "invalid": any(c.status == "invalid" for c in result.checks),
    }


def run_suite() -> dict:
    baselines = {role: run(role) for role in CONTROL_ROLES}
    rows = []
    for challenge in CHALLENGES:
        result = outcome(
            run(challenge.role, challenge.change), baselines[challenge.role]
        )
        rows.append(
            {
                "id": challenge.id,
                "defect": challenge.defect,
                "expect": challenge.expect,
                **result,
            }
        )
    controls = [{"role": role, **outcome(baselines[role])} for role in CONTROL_ROLES]
    targeted = [r for r in rows if r["expect"] == "detected"]
    return {
        "challenges": rows,
        "controls": controls,
        "summary": {
            "targeted_defects": len(targeted),
            "detected": sum(r["detected"] for r in targeted),
            "failed_closed": sum(r["failed_closed"] for r in targeted),
            "controls": len(controls),
            "false_positive_controls": sum(c["invalid"] for c in controls),
            "by_design_undetected": [
                r["id"] for r in rows if r["expect"] == "not-detected-by-design"
            ],
        },
    }


if __name__ == "__main__":
    print(json.dumps(run_suite(), indent=1))
