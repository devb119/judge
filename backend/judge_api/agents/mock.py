"""Deterministic fixture programs for offline smoke tests.

The programs use only supplied data and verified tool results. They exercise
the tool loop and every output contract. They are not legal analysis.
"""

import json

from judge_api.agents.schemas import EvidenceItem, Role
from judge_api.llm.base import Call, GenerationRequest, ToolExecutor

KINDS = {
    "allegation": "allegation",
    "testimony": "testimony",
    "document": "documented",
    "physical_record": "documented",
}
REVIEW = {
    "topic": "Research review",
    "question_for_review": (
        "Which supplied evidence and statutory qualifications require further review?"
    ),
}


def issue(topic: str, question: str) -> dict:
    return {"topic": topic[:1600], "question_for_review": question[:1600]}


def contrary(dossier: dict, evidence_id: str) -> list[str]:
    found = []
    for dispute in dossier["disputed_claims"]:
        for side, other in (
            (dispute["supporting"], dispute["contradicting"]),
            (dispute["contradicting"], dispute["supporting"]),
        ):
            if evidence_id in side:
                found += [item for item in other if item != evidence_id]
    return sorted(set(found))


def evidence_fact(dossier: dict, item: dict) -> dict:
    return {
        "statement": item["excerpt"],
        "classification": KINDS[item["kind"]],
        "evidence_ids": [item["id"]],
        "contradicted_by": contrary(dossier, item["id"]),
        "quote": {"source_id": item["id"], "text": item["excerpt"]},
    }


def side_items(dossier: dict, side: str) -> list[str]:
    ordered = []
    for dispute in dossier["disputed_claims"]:
        for item in dispute[side]:
            if item not in ordered:
                ordered.append(item)
    return ordered


def claim_index(submissions: list[dict]) -> dict[str, dict]:
    claims = {}
    for sub in submissions:
        for row in [*sub["facts"], *sub["legal_claims"]]:
            if "duplicate_of" not in row:
                claims[row["id"]] = row
    for sub in submissions:
        for row in [*sub["facts"], *sub["legal_claims"]]:
            if "duplicate_of" in row and row["duplicate_of"] in claims:
                claims[row["id"]] = claims[row["duplicate_of"]]
    return claims


def latest(submissions: list[dict], role: str, kind: str = "initial") -> dict | None:
    rows = [s for s in submissions if s["role"] == role and s["kind"] == kind]
    return rows[-1] if rows else None


class Session:
    def __init__(self, execute: ToolExecutor, dossier: dict) -> None:
        self.execute = execute
        self.dossier = dossier
        self.count = 0

    async def call(self, name: str, arguments: dict) -> dict:
        self.count += 1
        return await self.execute(
            Call(f"fixture-{self.count}", name, json.dumps(arguments))
        )

    async def fact(self, evidence_id: str) -> dict | None:
        fetched = await self.call("get_evidence_item", {"evidence_id": evidence_id})
        if not fetched.get("evidence"):
            return None
        item = EvidenceItem.model_validate(fetched["evidence"]).model_dump()
        return evidence_fact(self.dossier, item)

    async def legal(self, *, qualify: bool = False) -> tuple[dict, dict | None]:
        dossier = self.dossier
        references = [c for c in dossier["charges"] if c["act"] and c["section"]]
        if references:
            ref = references[0]
            retrieved = await self.call(
                "lookup_legal_provision",
                {
                    "act": ref["act"],
                    "section": ref["section"],
                    "schedule": ref["schedule"],
                },
            )
        elif dossier["legal_questions"]:
            retrieved = await self.call(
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
        if authorised and authorised["partial"] and qualify:
            await self.call(
                "get_related_legal_context", {"authority_id": authorised["id"]}
            )
        statement = (
            "The supplied statutory reference resolves to a source excerpt."
            if authorised
            else "Applicability of the alleged offence provisions remains unresolved."
        )
        return (
            {
                "statement": statement,
                "basis": "source-linked" if authorised else "unsupported",
                "authority_ids": [authorised["id"]] if authorised else [],
                "evidence_ids": [],
                "contradicted_by": [],
                "quote": None,
            },
            authorised,
        )


def base(facts: list, legal: list, unresolved: list) -> dict:
    return {
        "disposition": "review"
        if facts or any(c["basis"] == "source-linked" for c in legal)
        else "abstained",
        "facts": facts,
        "legal_claims": legal,
        "unresolved": unresolved,
    }


async def initial(role: Role, payload: dict, session: Session) -> dict:
    dossier = payload["dossier"]
    evidence = dossier["evidence"]
    facts = []
    if role == "evidence":
        for item in evidence[:3]:
            facts.append(evidence_fact(dossier, item))
            await session.call("get_evidence_item", {"evidence_id": item["id"]})
    elif role in {"prosecution", "defence", "judge"} and evidence:
        preferred = side_items(
            dossier, "contradicting" if role == "defence" else "supporting"
        )
        chosen = preferred[0] if preferred else evidence[0]["id"]
        fact = await session.fact(chosen)
        if fact:
            facts.append(fact)
    legal = []
    if role != "evidence":
        claim, _ = await session.legal(qualify=role == "legal-research")
        legal.append(claim)
    unresolved = [REVIEW]
    if not evidence:
        unresolved.append(
            issue(
                "Missing evidence",
                "What evidence would be needed to assess the allegation?",
            )
        )
    result = base(facts, legal, unresolved)
    if role == "evidence":
        result["inconsistencies"] = [
            issue(row["issue"], "What would resolve the competing evidence?")
            for row in dossier["disputed_claims"][:3]
        ]
    elif role == "legal-research":
        result["corpus_questions"] = [REVIEW]
    elif role == "prosecution":
        result["elements_to_assess"] = [REVIEW]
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
                issue(
                    "Submitted positions",
                    "Where do the supplied submissions disagree?"
                    if payload["submissions"]
                    else "What competing positions can be assessed when "
                    "submissions are supplied?",
                )
            ],
            analysis=[
                {
                    "kind": "legal-concept",
                    "attributed_to": None,
                    "text": "Each element of an alleged offence requires separate "
                    "assessment against the cited provision.",
                    "claim_ids": [],
                    "authority_ids": [],
                }
            ],
        )
        if payload["mode"] == "research":
            result["simulated_finding"] = "undetermined"
    return result


async def clarification(role: Role, payload: dict, session: Session) -> dict:
    dossier = payload["dossier"]
    question = payload["task"]["question"]
    facts, legal = [], []
    resolution = "partially-resolved"
    if role == "evidence":
        for evidence_id in question["evidence_ids"][:3]:
            fact = await session.fact(evidence_id)
            if fact:
                facts.append(fact)
        cited = set(question["evidence_ids"])
        if (
            any(
                cited & set(d["supporting"]) and cited & set(d["contradicting"])
                for d in dossier["disputed_claims"]
            )
            or not facts
        ):
            resolution = "unresolved"
        answer = (
            "The supplied items record competing accounts. The dossier does not "
            "resolve the question."
            if resolution == "unresolved"
            else "The referenced items are reproduced without further inference."
        )
    elif role == "legal-research":
        claim, authorised = await session.legal(qualify=True)
        legal.append(claim)
        resolution = "partially-resolved" if authorised else "unresolved"
        answer = (
            "The provision resolves to a stored version. Its qualifications "
            "require human review."
            if authorised
            else "No resolvable provision was found in the available corpus."
        )
    else:
        side = side_items(
            dossier, "contradicting" if role == "defence" else "supporting"
        )
        if side:
            fact = await session.fact(side[0])
            if fact:
                facts.append(fact)
        answer = "The earlier submission is maintained without new evidence."
    remaining = [
        issue("Remaining uncertainty", "What independent review is still required?")
    ]
    return base(facts, legal, remaining if resolution != "resolved" else []) | {
        "disposition": "review",
        "question_id": question["id"],
        "answer": answer,
        "resolution": resolution,
        "revised_interpretation": None,
        "remaining_uncertainty": remaining if resolution != "resolved" else [],
    }


async def rebuttal(role: Role, payload: dict, session: Session) -> dict:
    dossier = payload["dossier"]
    targets = set(payload["task"]["rebut_submission_ids"])
    opposing = [s for s in payload["submissions"] if s["submission_id"] in targets]
    claims = claim_index(payload["submissions"])
    challenges = []
    for sub in opposing:
        for row in sub["legal_claims"]:
            original = claims.get(row["id"], row)
            challenges.append(
                {
                    "target_claim_id": row["id"],
                    "kind": "unsupported-assertion"
                    if original.get("basis") == "unsupported"
                    else "interpretation",
                    "explanation": "The cited provision's qualifications require "
                    "review before this mapping is accepted.",
                    "authority_ids": [],
                    "evidence_ids": [],
                }
            )
        for row in sub["facts"]:
            original = claims.get(row["id"], row)
            ids = original.get("evidence_ids", [])
            against = sorted({c for e in ids for c in contrary(dossier, e)})
            if against:
                challenges.append(
                    {
                        "target_claim_id": row["id"],
                        "kind": "contradictory-evidence",
                        "explanation": "The dossier records evidence that "
                        "contradicts this account.",
                        "authority_ids": [],
                        "evidence_ids": against[:6],
                    }
                )
            elif original.get("classification") == "documented":
                challenges.append(
                    {
                        "target_claim_id": row["id"],
                        "kind": "concession",
                        "explanation": "The documented record is accepted as "
                        "accurately reproduced.",
                        "authority_ids": [],
                        "evidence_ids": [],
                    }
                )
    challenges = challenges[:14]
    side = side_items(dossier, "contradicting" if role == "defence" else "supporting")
    facts = []
    if side:
        fact = await session.fact(side[0])
        if fact:
            facts.append(fact)
    disagreements = [
        issue(row["issue"], "Which account does the supplied evidence support?")
        for row in dossier["disputed_claims"][:5]
    ]
    return base(facts, [], disagreements or [REVIEW]) | {
        "disposition": "review",
        "challenges": challenges,
        "disagreements": disagreements,
    }


def judicial_common(payload: dict) -> dict:
    dossier = payload["dossier"]
    submissions = payload["submissions"]
    claims = claim_index(submissions)
    evidence = {item["id"]: item for item in dossier["evidence"]}
    prosecution = latest(submissions, "prosecution")
    defence = latest(submissions, "defence")

    def cited(sub):
        if not sub:
            return set()
        return {
            e
            for row in sub["facts"]
            for e in claims.get(row["id"], row).get("evidence_ids", [])
        }

    agreed_ids = sorted(cited(prosecution) & cited(defence))
    agreed = [
        evidence_fact(dossier, evidence[e])
        for e in agreed_ids
        if e in evidence and not contrary(dossier, e)
    ][:10]
    disputed = []
    for row in dossier["disputed_claims"][:10]:
        if row["supporting"]:
            disputed.append(evidence_fact(dossier, evidence[row["supporting"][0]]))
    legal_ids = {
        role: [r["id"] for r in sub["legal_claims"]]
        for role, sub in (("prosecution", prosecution), ("defence", defence))
        if sub
    }
    competing = []
    if len(legal_ids) == 2:
        competing.append(
            {
                "issue": "Application of the alleged offence provision",
                "claim_ids": (legal_ids["prosecution"] + legal_ids["defence"])[:8],
            }
        )
    unsupported = sorted(
        {cid for cid, row in claims.items() if row.get("basis") == "unsupported"}
    )[:20]
    analysis = [
        {
            "kind": "legal-concept",
            "attributed_to": None,
            "text": "Each element of an alleged offence requires separate "
            "assessment against the cited provision.",
            "claim_ids": [],
            "authority_ids": [],
        }
    ]
    for role, sub, text in (
        (
            "prosecution",
            prosecution,
            "The prosecution submits that the supplied "
            "evidence maps to the alleged elements.",
        ),
        (
            "defence",
            defence,
            "The defence submits that an innocent explanation remains open.",
        ),
    ):
        if sub:
            analysis.append(
                {
                    "kind": "party-position",
                    "attributed_to": role,
                    "text": text,
                    "claim_ids": [r["id"] for r in sub["facts"] + sub["legal_claims"]][
                        :8
                    ],
                    "authority_ids": [],
                }
            )
    analysis.append(
        {
            "kind": "review-question",
            "attributed_to": None,
            "text": "Which disputed facts would change the assessment of the "
            "alleged elements?",
            "claim_ids": [],
            "authority_ids": [],
        }
    )
    codes = {n["code"] for sub in submissions for n in sub["coverage"]}
    gaps = codes & {
        "legislation_unavailable",
        "historical_version_unavailable",
        "version_unavailable",
        "reference_unavailable",
        "index_unavailable",
    }
    partial = any(
        row.get("basis") == "source-linked" and row.get("reference_status") != "valid"
        for row in claims.values()
    )
    return {
        "claims": claims,
        "prosecution": prosecution,
        "defence": defence,
        "agreed": agreed,
        "disputed": disputed,
        "competing": competing,
        "unsupported": unsupported,
        "analysis": analysis,
        "gaps": sorted(gaps),
        "partial": partial,
    }


def question_text(topic: str) -> str:
    text = f"What does the supplied material show about: {topic.rstrip('.?! ')}"
    return text[:1500] + "?"


def proposals(payload: dict, common: dict) -> list[dict]:
    dossier = payload["dossier"]
    submissions = payload["submissions"]
    task = payload["task"]
    if task["kind"] == "clarification-review":
        # Ask again only where an answer stayed unresolved. The orchestrator is
        # expected to reject these as repeated questions without new information.
        judges = [s for s in submissions if s["role"] == "judge"]
        asked = {
            q["question"]: q
            for s in judges
            for q in s["role_specific"].get("clarification_requests", [])
        }
        repeats = []
        for sub in submissions:
            spec = sub["role_specific"]
            if (
                sub["kind"] == "clarification"
                and spec.get("resolution") == "unresolved"
            ):
                for text, q in asked.items():
                    if q["target_role"] == sub["role"]:
                        repeats.append(q)
        return list({q["question"]: q for q in repeats}.values())[:4]
    requests = []
    evidence_sub = latest(submissions, "evidence")
    for row in dossier["disputed_claims"][:1]:
        ids = row["supporting"] + row["contradicting"]
        claim_ids = [
            f["id"]
            for f in (evidence_sub or {"facts": []})["facts"]
            if set(common["claims"].get(f["id"], f).get("evidence_ids", [])) & set(ids)
        ]
        requests.append(
            {
                "target_role": "evidence",
                "question": question_text(row["issue"]),
                "reason": "The submissions rely on competing evidence for this issue.",
                "claim_ids": claim_ids[:8],
                "submission_ids": [evidence_sub["submission_id"]]
                if evidence_sub
                else [],
                "evidence_ids": ids[:8],
                "authority_ids": [],
                "requested_tools": ["get_evidence_item"],
                "priority": "high",
                "justification_if_repeated": None,
            }
        )
    unsupported = common["unsupported"]
    if unsupported:
        owner = next(
            s
            for s in submissions
            for r in s["legal_claims"]
            if r["id"] == unsupported[0]
        )
        requests.append(
            {
                "target_role": "legal-research",
                "question": "Which retrieved provisions, exceptions or qualifications "
                "bear on the unsupported legal claim?",
                "reason": "A legal claim has no resolved authority.",
                "claim_ids": unsupported[:1],
                "submission_ids": [owner["submission_id"]],
                "evidence_ids": [],
                "authority_ids": [],
                "requested_tools": ["lookup_legal_provision"],
                "priority": "medium",
                "justification_if_repeated": None,
            }
        )
    defence = common["defence"]
    if defence and defence["facts"]:
        requests.append(
            {
                "target_role": "defence",
                "question": "Which supplied evidence supports the alternative "
                "interpretation advanced by the defence?",
                "reason": "The alternative interpretation is labelled as an inference.",
                "claim_ids": [defence["facts"][-1]["id"]],
                "submission_ids": [defence["submission_id"]],
                "evidence_ids": [],
                "authority_ids": [],
                "requested_tools": [],
                "priority": "medium",
                "justification_if_repeated": None,
            }
        )
    return requests[:4]


async def judicial(payload: dict, session: Session) -> dict:
    dossier = payload["dossier"]
    task = payload["task"]
    common = judicial_common(payload)
    inconsistencies = [
        issue(row["issue"], "What would resolve the competing evidence?")
        for row in dossier["disputed_claims"][:10]
    ]
    result = {
        "disposition": "review",
        "facts": [],
        "legal_claims": [],
        "unresolved": [REVIEW],
        "agreed": common["agreed"],
        "disputed": common["disputed"],
        "competing_interpretations": common["competing"],
        "analysis": common["analysis"],
    }
    if task["kind"] in {"preliminary", "clarification-review"}:
        return result | {
            "unsupported_claim_ids": common["unsupported"],
            "missing_authorities": [
                issue("Corpus coverage", f"How should the {code} notice be resolved?")
                for code in common["gaps"]
            ][:10],
            "missing_qualifications": [
                issue(
                    "Statutory qualifications",
                    "Which exceptions or qualifications are omitted from partial "
                    "excerpts?",
                )
            ]
            if common["partial"]
            else [],
            "evidentiary_inconsistencies": inconsistencies,
            "clarification_requests": proposals(payload, common),
        }
    effects = {
        "claim-label": "noted-not-material",
        "authority-reference": "reference-unavailable",
    }
    responses = [
        {
            "finding_id": finding["id"],
            "effect": "claim-treated-as-unsupported"
            if finding["status"] == "invalid"
            else effects.get(finding["category"], "issue-remains-unresolved"),
            "response": "The finding is preserved for human review.",
        }
        for finding in task["findings"]
    ][:40]
    unresolved_factual = [
        issue(row["issue"], "Which account does the supplied evidence support?")
        for row in dossier["disputed_claims"][:10]
    ]
    for sub in payload["submissions"]:
        spec = sub["role_specific"]
        if sub["kind"] == "clarification" and spec.get("resolution") == "unresolved":
            unresolved_factual.append(
                issue(
                    f"Clarification {sub['question_id']}",
                    "Which independent inquiry could resolve this question?",
                )
            )
    unresolved_legal = [
        issue("Unsupported legal claim", "Which authority would support this claim?")
        for _ in common["unsupported"][:1]
    ]
    if common["partial"]:
        unresolved_legal.append(
            issue(
                "Statutory qualifications",
                "Do omitted exceptions or qualifications affect the cited provision?",
            )
        )
    limitations = [
        issue("Workflow limitation", f"How does this affect review: {note[:300]}?")
        for note in task["context_notes"][:6]
    ] + [
        issue("Corpus coverage", f"How should the {code} notice be resolved?")
        for code in common["gaps"][:4]
    ]
    result |= {
        "comparison": [
            issue("Submitted positions", "Where do the supplied submissions disagree?")
        ],
        "verification_responses": responses,
        "unresolved_factual": unresolved_factual[:10],
        "unresolved_legal": unresolved_legal[:10],
        "limitations": limitations[:10],
    }
    if payload["mode"] == "research":
        result["simulated_finding"] = "undetermined"
    return result


async def fixture_program(
    role: Role, request: GenerationRequest, execute: ToolExecutor
) -> dict:
    """Use supplied data and verified tool results in deterministic smoke tests."""
    payload = json.loads(request.messages[0].content)
    if role == "verification":
        claims = [
            row["id"]
            for sub in payload["submissions"]
            for row in sub.get("legal_claims", [])
        ]
        return {
            "observations": [
                {
                    "concern": "claim_support",
                    "question_for_review": (
                        "Does the cited text support the stated "
                        "interpretation in context?"
                    ),
                    "claim_ids": claims[:8],
                }
            ]
        }
    session = Session(execute, payload["dossier"])
    kind = payload["task"]["kind"]
    if kind == "clarification":
        return await clarification(role, payload, session)
    if kind == "rebuttal":
        return await rebuttal(role, payload, session)
    if kind in {"preliminary", "clarification-review", "final"}:
        return await judicial(payload, session)
    return await initial(role, payload, session)
