"""Structured courtroom report and deterministic Markdown rendering.

The Markdown is derived only from the structured report. No model formats it.
"""

from collections import Counter

from judge_api.agents.registry import PROMPT_VERSION
from judge_api.agents.schemas import Submission
from judge_api.orchestration.schemas import (
    AuthorityEntry,
    CitationEntry,
    FinalAnalysis,
    FinalReport,
    ProfileSummary,
    SimulatedFinding,
    SubmissionDigest,
    WorkflowMetadata,
)

ASSISTANCE_LIMITS = [
    "Assistance mode: a neutral, source-linked analysis for independent human review.",
    "Not judicial reasons, a binding legal conclusion, or an approved real-world "
    "judicial decision-support workflow.",
    "No conviction, acquittal or sentencing recommendation is made.",
]
RESEARCH_LIMITS = [
    "Research mode: explicitly authorised simulation over a fictional or "
    "authorised offline benchmark dossier.",
    "Any simulated finding is a research artefact, not a judicial finding, and "
    "is withheld while material questions remain unresolved.",
    "Agreement between agents does not establish legal correctness. Model "
    "confidence is not the criminal standard of proof.",
]
COMMON_LIMITS = [
    "The legal corpus contains three registered Queensland Acts (Criminal Code "
    "Act 1899, Evidence Act 1977 and Justices Act 1886) at limited point-in-time "
    "versions. It does not provide comprehensive legislation, case law or "
    "judicial precedent.",
    "Reference checks establish citation identity and quotation traceability "
    "only. Substantive legal support requires human review.",
]


def digest(sub: Submission | None) -> SubmissionDigest | None:
    if sub is None:
        return None
    claim_fields = {row.origin.split("[")[0] for row in [*sub.facts, *sub.legal_claims]}
    claim_fields |= {row.origin.split("[")[0] for row in sub.issues}
    return SubmissionDigest(
        submission_id=sub.submission_id,
        role=sub.role,
        kind=sub.kind,
        round=sub.round,
        disposition=sub.disposition,
        facts=[f.model_dump(mode="json") for f in sub.facts],
        legal_claims=[c.model_dump(mode="json") for c in sub.legal_claims],
        issues=[i.model_dump(mode="json") for i in sub.issues],
        role_specific={
            k: v
            for k, v in sub.output.items()
            if k not in claim_fields and k != "disposition"
        },
        coverage_codes=sorted({n.code for n in sub.coverage}),
    )


def build_report(workflow) -> FinalReport:
    state = workflow.state
    config = workflow.config
    dossier = state.snapshot.dossier()
    subs = list(state.submissions.values())
    final = state.final_submission
    questioned = {
        c for f in state.findings if f.basis == "advisory" for c in f.claim_ids
    }

    citations: list[CitationEntry] = []
    cited_evidence: dict[str, set[str]] = {}
    cited_authorities: dict[str, set[str]] = {}
    for sub in subs:
        for kind, rows in (("fact", sub.facts), ("legal", sub.legal_claims)):
            for row in rows:
                authority_ids = getattr(row, "authority_ids", [])
                citations.append(
                    CitationEntry(
                        claim_id=row.id,
                        submission_id=sub.submission_id,
                        role=sub.role,
                        kind=kind,
                        reference_status=row.reference_status,
                        support_status=(
                            "questioned"
                            if row.id in questioned
                            else getattr(row, "support_status", None)
                        ),
                        evidence_ids=row.evidence_ids,
                        contradicted_by=row.contradicted_by,
                        authority_ids=authority_ids,
                    )
                )
                for item in [*row.evidence_ids, *row.contradicted_by]:
                    cited_evidence.setdefault(item, set()).add(row.id)
                for item in authority_ids:
                    cited_authorities.setdefault(item, set()).add(row.id)

    authorities = {}
    for sub in subs:
        for locator in sub.authority_locators:
            citation = locator.citation
            authorities.setdefault(
                locator.id,
                AuthorityEntry(
                    id=locator.id,
                    act_title=citation.act_title if citation else None,
                    provision_path=locator.provision_path,
                    section_number=citation.section_number if citation else None,
                    version_id=locator.version_id,
                    official_version_id=citation.official_version_id
                    if citation
                    else None,
                    effective_from=citation.effective_from if citation else None,
                    effective_to=citation.effective_to if citation else None,
                    citation_url=citation.citation_url if citation else None,
                    status=locator.status,
                    cited_by=sorted(cited_authorities.get(locator.id, set())),
                ),
            )

    evidence_sub = state.latest("evidence")
    evidence_summary = [
        {
            "evidence_id": item.id,
            "kind": item.kind,
            "label": item.label,
            "source": item.source,
            "cited_by": sorted(cited_evidence.get(item.id, set())),
        }
        for item in dossier.evidence
    ]
    if evidence_sub:
        evidence_summary.append(
            {
                "evidence_agent_inconsistencies": evidence_sub.output.get(
                    "inconsistencies", []
                )
            }
        )

    output = final.output if final else {}
    agreements = output.get("agreed", [])
    disagreements = [
        *({"disputed_fact": row} for row in output.get("disputed", [])),
        *(
            {"competing_interpretation": row}
            for row in output.get("competing_interpretations", [])
        ),
        *(
            {"rebuttal_disagreement": row.model_dump(), "role": r.role}
            for r in state.rebuttals
            for row in r.disagreements
        ),
    ]
    responses = {r.question_id: r for r in state.responses}
    clarifications = [
        {
            "question_id": record.request.id,
            "round": record.request.round,
            "target_role": record.request.target_role,
            "question": record.request.question,
            "reason": record.request.reason,
            "claim_ids": record.request.claim_ids,
            "status": record.status,
            "rejection_reasons": record.rejection_reasons,
            "response": responses[record.request.id].model_dump(mode="json")
            if record.request.id in responses
            else None,
        }
        for record in state.clarifications
    ]
    unresolved = [
        {
            "source": f"{sub.role}:{sub.kind}",
            "submission_id": str(sub.submission_id),
            "issue_id": issue.id,
            "topic": issue.topic,
            "question_for_review": issue.question_for_review,
        }
        for sub in subs
        for issue in sub.issues
        if issue.origin.startswith(
            ("unresolved", "unresolved_factual", "unresolved_legal", "remaining")
        )
    ]
    if final:
        for field in ("unresolved_factual", "unresolved_legal"):
            for row in output.get(field, []):
                unresolved.append({"source": f"final:{field}", **row})

    simulated = None
    if config.mode == "research":
        value = output.get("simulated_finding", "undetermined")
        simulated = SimulatedFinding(
            value=value
            if state.final_status == "verified-structure"
            else "undetermined",
            permitted=state.simulation_permitted,
            gating_reasons=state.simulation_gates,
        )

    budget = workflow.ledger.snapshot()
    by_role = Counter(e.role for e in state.executions if e.status != "skipped")
    context_by_role = Counter()
    for e in state.executions:
        context_by_role[e.role] += len(e.context.included_submission_ids)

    has_unresolved = bool(unresolved) or any(
        r.resolution != "resolved" for r in state.responses
    )
    metadata = WorkflowMetadata(
        run_id=workflow.run_id,
        case_id=dossier.case_id,
        dossier_fingerprint=state.snapshot.fingerprint,
        dossier_kind=dossier.kind,
        jurisdiction="Queensland",
        as_of_date=dossier.as_of_date,
        profile=config.profile,
        mode=config.mode,
        status=state.status,
        termination_reason=state.termination,
        analysis_status=(
            "not-produced"
            if final is None
            else (
                "unresolved-issues-remain"
                if has_unresolved
                else "no-unresolved-issues-recorded"
            )
        ),
        provider=config.provider,
        model=config.model if config.provider != "mock" else "judge-fixture-v1",
        prompt_version=PROMPT_VERSION,
        started_at=workflow.started_at,
        finished_at=workflow.finished_at,
    )
    return FinalReport(
        metadata=metadata,
        use_limitations=(
            RESEARCH_LIMITS if config.mode == "research" else ASSISTANCE_LIMITS
        )
        + COMMON_LIMITS,
        charges=dossier.charges,
        evidence_summary=evidence_summary,
        authorities=sorted(authorities.values(), key=lambda a: a.id),
        prosecution=digest(state.latest("prosecution")),
        defence=digest(state.latest("defence")),
        agreements=agreements,
        disagreements=disagreements,
        clarifications=clarifications,
        rebuttals=state.rebuttals,
        verification_findings=state.findings,
        unresolved_issues=unresolved,
        final_analysis=FinalAnalysis(
            status=state.final_status,
            submission_id=final.submission_id if final else None,
            attempts=state.final_attempts,
            output=output if final else None,
            findings=state.final_findings,
        ),
        simulated_finding=simulated,
        limitations=state.limitations,
        executions=[
            {
                "execution_id": str(e.execution_id),
                "role": e.role,
                "task": e.task,
                "stage": e.stage,
                "round": e.round,
                "attempt": e.attempt,
                "status": e.status,
                "error_code": e.error_code,
                "usage_basis": e.usage_basis,
                "input_tokens": e.usage.input_tokens,
                "output_tokens": e.usage.output_tokens,
                "estimated_input_tokens": e.estimated_usage.input_tokens,
                "estimated_output_tokens": e.estimated_usage.output_tokens,
                "tool_calls": sum(t.ok + t.error for t in e.tools),
                "duration_ms": e.duration_ms,
                "omitted_context": len(e.context.omitted),
            }
            for e in state.executions
        ],
        budget=budget,
        profile_summary=ProfileSummary(
            profile=config.profile,
            stages=[
                s for s in state.history if s not in {"pending", "report", "finished"}
            ],
            executions_by_role=dict(sorted(by_role.items())),
            tool_calls=budget.tool_calls,
            estimated_input_tokens=budget.estimated_input_tokens,
            reported_input_tokens=budget.reported_input_tokens,
            context_submissions_by_role=dict(sorted(context_by_role.items())),
        ),
        citation_index=citations,
    )


def _cell(value) -> str:
    text = "" if value is None else str(value)
    return text.replace("|", "\\|").replace("\n", " ")


def trow(*cells) -> str:
    return "| " + " | ".join(str(cell) for cell in cells) + " |"


def header(*names) -> list[str]:
    return [trow(*names), trow(*["---"] * len(names))]


def ids(values) -> str:
    return ", ".join(f"`{value}`" for value in values)


def _claims(lines: list[str], digest: SubmissionDigest) -> None:
    lines.append(
        f"Submission `{digest.submission_id}` · disposition: {digest.disposition}"
    )
    lines.append("")
    if digest.facts:
        lines += header(
            "Claim",
            "Classification",
            "Statement",
            "Evidence",
            "Contradicted by",
            "References",
        )
        for fact in digest.facts:
            lines.append(
                trow(
                    f"`{fact['id']}`",
                    fact["classification"],
                    _cell(fact["statement"]),
                    ", ".join(fact["evidence_ids"]),
                    ", ".join(fact["contradicted_by"]),
                    fact["reference_status"],
                )
            )
        lines.append("")
    if digest.legal_claims:
        lines.append(
            "| Claim | Basis | Statement | Authorities | References | Support |"
        )
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for claim in digest.legal_claims:
            lines.append(
                trow(
                    f"`{claim['id']}`",
                    claim["basis"],
                    _cell(claim["statement"]),
                    ids(claim["authority_ids"]),
                    claim["reference_status"],
                    claim["support_status"],
                )
            )
        lines.append("")
    for issue in digest.issues:
        topic, question = _cell(issue["topic"]), _cell(issue["question_for_review"])
        lines.append(f"- `{issue['id']}` {topic}: {question}")
    if digest.issues:
        lines.append("")


def render_markdown(report: FinalReport) -> str:
    m = report.metadata
    lines = [
        f"# Courtroom workflow report: {m.case_id}",
        "",
        "## 1. Case and workflow metadata",
        "",
        "| Field | Value |",
        "| --- | --- |",
    ]
    for key in (
        "run_id",
        "status",
        "termination_reason",
        "analysis_status",
        "profile",
        "mode",
        "dossier_kind",
        "dossier_fingerprint",
        "jurisdiction",
        "as_of_date",
        "provider",
        "model",
        "prompt_version",
    ):
        lines.append(f"| {key} | {_cell(getattr(m, key))} |")
    lines += ["", "## 2. Operating mode and limitations", ""]
    lines += [f"- {text}" for text in report.use_limitations]
    lines += ["", "## 3. Alleged charges", ""]
    for charge in report.charges:
        ref = " ".join(
            part
            for part in (
                charge.act,
                f"schedule {charge.schedule}" if charge.schedule else None,
                f"section {charge.section}" if charge.section else None,
            )
            if part
        )
        lines.append(
            f"- **{charge.id}** {_cell(charge.allegation)} ({ref or 'no reference'})"
        )
    if not report.charges:
        lines.append("- None supplied.")
    lines += ["", "## 4. Evidence summary", ""]
    lines += [
        "| Evidence | Kind | Label | Cited by claims |",
        "| --- | --- | --- | --- |",
    ]
    for row in report.evidence_summary:
        if "evidence_id" in row:
            lines.append(
                f"| {row['evidence_id']} | {row['kind']} | {_cell(row['label'])} "
                f"| {', '.join(f'`{c}`' for c in row['cited_by'])} |"
            )
    lines += ["", "## 5. Relevant legal authorities", ""]
    if report.authorities:
        lines += header(
            "Authority",
            "Act",
            "Provision",
            "Version",
            "Valid from",
            "Status",
            "Cited by",
        )
        for a in report.authorities:
            lines.append(
                f"| `{a.id}` | {_cell(a.act_title)} | {_cell(a.provision_path)} "
                f"| {_cell(a.official_version_id)} | {_cell(a.effective_from)} "
                f"| {a.status} | {', '.join(f'`{c}`' for c in a.cited_by)} |"
            )
    else:
        lines.append("No authority was resolved.")
    for number, title, digest_ in (
        (6, "Prosecution submission", report.prosecution),
        (7, "Defence submission", report.defence),
    ):
        lines += ["", f"## {number}. {title}", ""]
        if digest_ is None:
            lines.append("**Unavailable.** The analysis is one-sided and not balanced.")
        else:
            _claims(lines, digest_)
    lines += ["", "## 8. Material points of agreement", ""]
    lines += [
        f"- {_cell(row.get('statement'))} ({', '.join(row.get('evidence_ids', []))})"
        for row in report.agreements
    ] or ["- None recorded."]
    lines += ["", "## 9. Material disagreements", ""]
    for row in report.disagreements:
        if "disputed_fact" in row:
            fact = row["disputed_fact"]
            lines.append(
                f"- Disputed: {_cell(fact['statement'])} (supporting "
                f"{', '.join(fact['evidence_ids'])}; contradicted by "
                f"{', '.join(fact['contradicted_by']) or 'none'})"
            )
        elif "competing_interpretation" in row:
            item = row["competing_interpretation"]
            lines.append(
                f"- Competing interpretations: {_cell(item['issue'])} "
                f"({', '.join(f'`{c}`' for c in item['claim_ids'])})"
            )
        else:
            item = row["rebuttal_disagreement"]
            lines.append(f"- {row['role']} rebuttal: {_cell(item['topic'])}")
    if not report.disagreements:
        lines.append("- None recorded.")
    lines += ["", "## 10. Clarification questions and responses", ""]
    for row in report.clarifications:
        lines.append(
            f"- **{row['question_id']}** → {row['target_role']} ({row['status']}"
            + (
                f": {', '.join(row['rejection_reasons'])}"
                if row["rejection_reasons"]
                else ""
            )
            + f"): {_cell(row['question'])}"
        )
        response = row["response"]
        if response:
            lines.append(
                f"  - Response ({response['status']}, {response['resolution']}): "
                f"{_cell(response['answer'])}"
            )
    if not report.clarifications:
        lines.append("- No clarification was requested.")
    lines += ["", "## 11. Rebuttals", ""]
    for r in report.rebuttals:
        lines.append(f"- **{r.role}** round {r.round} ({r.status}):")
        for c in r.challenges:
            lines.append(
                f"  - {c.kind} → `{c.target_claim_id}`: {_cell(c.explanation)}"
            )
    if not report.rebuttals:
        lines.append("- No rebuttal was run.")
    lines += ["", "## 12. Verification findings", ""]
    if report.verification_findings:
        lines += [
            "| Finding | Basis | Severity | Category | Claims | Detail |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for f in report.verification_findings:
            lines.append(
                f"| `{f.id}` | {f.basis} | {f.severity} | {f.category} "
                f"| {', '.join(f'`{c}`' for c in f.claim_ids)} | {_cell(f.detail)} |"
            )
    else:
        lines.append("No verification finding was recorded.")
    lines += ["", "## 13. Unresolved issues", ""]
    for item in report.unresolved_issues:
        topic, question = _cell(item["topic"]), _cell(item["question_for_review"])
        lines.append(f"- [{item['source']}] {topic}: {question}")
    if not report.unresolved_issues:
        lines.append("- None recorded. This does not establish that none exist.")
    final = report.final_analysis
    lines += [
        "",
        "## 14. Final judicial analysis",
        "",
        f"Status: **{final.status}** after {final.attempts} attempt(s).",
    ]
    if final.output:
        for row in final.output.get("analysis", []):
            label = row["kind"] + (
                f" ({row['attributed_to']})" if row["attributed_to"] else ""
            )
            lines.append(f"- {label}: {_cell(row['text'])}")
        for item in final.output.get("verification_responses", []):
            response = _cell(item["response"])
            lines.append(
                f"- Finding `{item['finding_id']}`: {item['effect']}. {response}"
            )
    for f in final.findings:
        lines.append(f"- Final verification `{f.id}`: {_cell(f.detail)}")
    lines += ["", "## 15. Simulated finding", ""]
    if report.simulated_finding is None:
        lines.append("Not applicable in assistance mode.")
    else:
        s = report.simulated_finding
        lines.append(f"**{s.value}** · permitted: {s.permitted} · {s.label}")
        lines += [f"- Withheld because: {_cell(reason)}" for reason in s.gating_reasons]
    lines += ["", "## 16. Execution failures and limitations", ""]
    for row in report.limitations:
        lines.append(f"- **{row.severity}** `{row.code}`: {_cell(row.detail)}")
    if not report.limitations:
        lines.append("- None recorded.")
    b = report.budget
    cost = "unknown" if b.estimated_cost_usd is None else b.estimated_cost_usd
    lines += ["", "## 17. Usage, timing and cost", "", *header("Measure", "Value")]
    lines += [
        trow("Agent executions", f"{b.agent_executions} of {b.max_agent_executions}"),
        trow("Tool calls", f"{b.tool_calls} of {b.max_tool_calls}"),
        trow(
            "Reported input / output tokens",
            f"{b.reported_input_tokens} / {b.reported_output_tokens}",
        ),
        trow(
            "Locally estimated input / output tokens",
            f"{b.estimated_input_tokens} / {b.estimated_output_tokens}",
        ),
        trow("Executions with unknown usage", b.unknown_usage_executions),
        trow("Generative requests", b.generative_requests),
        trow(
            "Embedding requests (unknown usage)",
            f"{b.embedding_requests} ({b.embedding_unknown_requests})",
        ),
        trow("Elapsed seconds", b.elapsed_seconds),
        trow("Estimated cost (USD)", f"{cost} ({b.cost_basis})"),
        "",
        *header(
            "Execution", "Role", "Task", "Round", "Status", "Usage basis", "Tools", "ms"
        ),
    ]
    for e in report.executions:
        lines.append(
            f"| `{e['execution_id'][:8]}` | {e['role']} | {e['task']} | {e['round']} "
            f"| {e['status']}{' (' + e['error_code'] + ')' if e['error_code'] else ''} "
            f"| {e['usage_basis']} | {e['tool_calls']} | {e['duration_ms']} |"
        )
    lines += [
        "",
        f"_{report.profile_summary.note}_",
        "",
        "## 18. Source provenance and citation index",
        "",
    ]
    lines += [
        "| Claim | Role | Kind | Evidence | Authorities | References | Support |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for c in report.citation_index:
        lines.append(
            f"| `{c.claim_id}` | {c.role} | {c.kind} | {', '.join(c.evidence_ids)} "
            f"| {', '.join(f'`{a}`' for a in c.authority_ids)} | {c.reference_status} "
            f"| {c.support_status or ''} |"
        )
    lines.append("")
    return "\n".join(lines)
