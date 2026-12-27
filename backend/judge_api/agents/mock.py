import json

from judge_api.agents.schemas import EvidenceItem, Role
from judge_api.llm.base import Call, GenerationRequest, ToolExecutor


async def fixture_program(
    role: Role, request: GenerationRequest, execute: ToolExecutor
) -> dict:
    """Use supplied data and verified tool results in deterministic smoke tests."""
    payload = json.loads(request.messages[0].content)
    dossier = payload["dossier"]
    if role == "verification":
        return {
            "observations": [
                {
                    "concern": "claim_support",
                    "question_for_review": (
                        "Does the cited text support the stated "
                        "interpretation in context?"
                    ),
                }
            ]
        }

    count = 0

    async def call(name: str, arguments: dict) -> dict:
        nonlocal count
        count += 1
        return await execute(Call(f"fixture-{count}", name, json.dumps(arguments)))

    facts = []
    evidence = dossier["evidence"]
    if role != "legal-research" and evidence:
        fetched = await call("get_evidence_item", {"evidence_id": evidence[0]["id"]})
        if fetched.get("evidence"):
            item = EvidenceItem.model_validate(fetched["evidence"])
            facts.append(
                {
                    "statement": item.excerpt,
                    "classification": {
                        "allegation": "allegation",
                        "testimony": "testimony",
                        "document": "documented",
                        "physical_record": "documented",
                    }[item.kind],
                    "evidence_ids": [item.id],
                    "contradicted_by": [],
                    "quote": {"source_id": item.id, "text": item.excerpt},
                }
            )
    legal = []
    if role != "evidence":
        references = [
            charge
            for charge in dossier["charges"]
            if charge["act"] and charge["section"]
        ]
        if references:
            ref = references[0]
            retrieved = await call(
                "lookup_legal_provision",
                {
                    "act": ref["act"],
                    "section": ref["section"],
                    "schedule": ref["schedule"],
                },
            )
        elif dossier["legal_questions"]:
            retrieved = await call(
                "search_legislation", {"query": dossier["legal_questions"][0][:250]}
            )
        else:
            retrieved = {"authorities": []}
        authorised = next(
            (
                row
                for row in retrieved.get("authorities", [])
                if row["status"] == "resolved"
            ),
            None,
        )
        legal.append(
            {
                "statement": (
                    "The supplied statutory reference resolves to a source excerpt."
                )
                if authorised
                else (
                    "Applicability of the alleged offence provisions "
                    "remains unresolved."
                ),
                "basis": "source-linked" if authorised else "unsupported",
                "authority_ids": [authorised["id"]] if authorised else [],
                "evidence_ids": [],
                "contradicted_by": [],
                "quote": None,
            }
        )
    issue = {
        "topic": "Research review",
        "question_for_review": (
            "Which supplied evidence and statutory "
            "qualifications require further review?"
        ),
    }
    result = {
        "disposition": "review"
        if facts or any(c["basis"] == "source-linked" for c in legal)
        else "abstained",
        "facts": facts,
        "legal_claims": legal,
        "unresolved": [issue],
    }
    if role == "evidence":
        result["inconsistencies"] = [
            {
                "topic": item["issue"],
                "question_for_review": "What would resolve the competing evidence?",
            }
            for item in dossier["disputed_claims"][:3]
        ]
    elif role == "legal-research":
        result["corpus_questions"] = [issue]
    elif role == "prosecution":
        result["elements_to_assess"] = [issue]
    elif role == "defence":
        result["alternative_interpretations"] = [
            {
                "statement": "An innocent explanation remains open.",
                "classification": "inference",
                "evidence_ids": [item["id"] for item in evidence[:1]],
                "contradicted_by": [],
                "quote": None,
            }
        ]
    elif role == "judge":
        result.update(
            agreed=[],
            disputed=[],
            comparison=[
                {
                    "topic": "Submitted positions",
                    "question_for_review": "Where do the supplied submissions disagree?"
                    if payload["submissions"]
                    else (
                        "What competing positions can be assessed when "
                        "submissions are supplied?"
                    ),
                }
            ],
        )
        if payload["mode"] == "research":
            result["simulated_finding"] = "undetermined"
    return result
