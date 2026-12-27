# Courtroom workflow

Phase 6 coordinates the six standalone agents in one bounded, observable and reproducible simulation. A deterministic Python orchestrator in `backend/judge_api/orchestration/` controls execution, permissions, state transitions, budgets and termination with native `asyncio`. The Judge Agent identifies unresolved questions and proposes clarification. The orchestrator validates each proposal and decides what runs. No orchestration framework is used: the existing runner, provider contract and handoff contracts are sufficient.

The workflow supports human review. It does not produce judicial reasons, binding legal conclusions or an approved real-world decision-support process. The legal corpus contains three registered Queensland Acts (Criminal Code Act 1899, Evidence Act 1977 and Justices Act 1886) at limited point-in-time versions. It does not provide comprehensive legislation, case law or judicial precedent coverage.

## Stages and dependencies

| Stage | Agents | Runs after | Concurrency | Failure policy |
| --- | --- | --- | --- | --- |
| 0. Case preparation | None | Start | — | Invalid dossier, mode or consent fails the workflow before any agent runs |
| 1. Independent research | Evidence, Legal Research | Stage 0 | Parallel, independent | Degradable: continue with a material limitation |
| 2. Party submissions | Prosecution, Defence | Stage 1 | Parallel, all-or-none reservation | Critical: one failure leaves a one-sided, partial report |
| 3. Preliminary analysis | Judge (`preliminary`) | Stage 2 | — | Optional: skip clarification |
| 4. Clarification | Targeted roles, then Judge (`clarification-review`) | Stage 3 | Answers in parallel | Optional: failed answers stay unresolved |
| 5. Rebuttal | Prosecution, Defence (`rebuttal`) | Stages 2 and 4 | Parallel, all-or-none reservation | Optional: needs both party submissions |
| 6. Verification | Verification Agent and workflow checks | All earlier stages | — | Degradable: workflow checks still run; the report cannot be fully verified |
| 7. Final synthesis | Judge (`final`) | Stage 6 | — | Critical: one bounded repair, otherwise partial |
| Final verification | None | Stage 7 | — | Invalid output is never published as a success |

Stage 0 freezes the dossier as canonical bytes with a SHA-256 fingerprint. Every agent receives a fresh copy, and every submission is bound to the fingerprint. Missing dates, evidence and charges stay missing and become limitations. Adversarial profiles reject `real` dossiers. Research mode requires a fictional dossier or an authorised offline benchmark, plus explicit authorisation. Remote generation requires consent and a public fictional dossier. Remote embedding has its own consent.

Prosecution and Defence receive the same immutable dossier and the same Stage 1 submissions. The context layer never selects the opposing party for an initial submission, and the runner refuses such inputs (`INPUT_ROLES` in `agents/runner.py`). The `stage.independence` event records both input sets.

## State machine

`orchestration/state.py` defines the permitted transitions. Profiles skip stages only through listed shortcuts. Any running stage may move to `report` so that cancellation, failure or budget exhaustion still assembles a report.

```text
pending → case_preparation → independent_research → party_submissions
        → preliminary_analysis → clarification → rebuttal → verification
        → final_synthesis → final_verification → report → finished
shortcuts: case_preparation → final_synthesis (single-agent)
           party_submissions → verification (independent)
           preliminary_analysis → rebuttal | verification
           clarification → verification
```

Workflow statuses are `pending`, `running`, `completed`, `completed_with_limitations`, `partial`, `failed`, `cancelled` and `budget_exhausted`. Execution status is separate from the legal analysis: `metadata.analysis_status` reports `unresolved-issues-remain`, `no-unresolved-issues-recorded` or `not-produced`. A technically complete workflow normally leaves legal and factual questions unresolved.

| Status | Meaning |
| --- | --- |
| `completed` | Every stage succeeded, the final output passed verification, and no limitation or material finding was recorded |
| `completed_with_limitations` | The final output passed verification. Degradable failures, material findings, coverage gaps or a deliberation budget limit were recorded |
| `partial` | A critical dependency failed (one-sided submissions, rejected final output) or a critical limitation was recorded. Outputs are preserved |
| `failed` | Preparation failed or nothing usable was produced |
| `cancelled` | Cancellation was requested. Completed records are preserved |
| `budget_exhausted` | A critical stage could not run within the wall-clock, execution or token budget |

## Agent communication contracts

The handoff contract is `Submission` version 2.0 in `agents/schemas.py`, built by `agents/handoff.py`.

| Field group | Content |
| --- | --- |
| Identity | `submission_id`, `run_id`, `case_id`, `dossier_fingerprint`, `role`, `kind`, `stage`, `round`, `question_id`, `reviewed_submission_ids` |
| Complete output | `output_schema` and the full role output in `output`, including role-specific fields, qualifications and alternative interpretations |
| Claims | `facts`, `legal_claims` and `issues`, each with a stable ID (`K-…` or `I-…`) derived from the submission ID and its origin path |
| Status | `disposition` (including `abstained`), per-claim `reference_status`, legal `support_status` (always `unassessed` unless advisory review questions it) |
| Sources | `evidence_ids`, `authority_locators` with status and full citation provenance, `coverage`, `warnings`, `checks` |
| Execution | `provider`, `model`, `prompt_version`, `digest` (SHA-256 over the record) |

`check_handoff` re-validates the contract, the fingerprint, the digest, the preserved output and every claim ID. A non-Verification role refuses an invalid prior submission. The Verification Agent records it as a finding instead. A failed run never returns a submission. The agent CLI still accepts Phase 5 submissions, but flags them `legacy_unbound` and reports an unresolved integrity check.

Task-specific contracts are `PreliminaryJudgment`, `ClarificationRequest` and `ClarificationAnswer`, `RebuttalOutput` with targeted `Challenge` records, `JudgeFinal` and `JudgeFinalResearch` with `verification_responses`, and `VerificationFinding`. Workflow records are typed in `orchestration/schemas.py`: `WorkflowConfig`, `WorkflowInput`, `AgentExecution`, `ClarificationRecord`, `ClarificationResponse`, `RebuttalRecord`, `BudgetState`, `WorkflowEvent`, `FinalReport` and `WorkflowResult`.

## Judge-centric clarification

The preliminary Judge identifies agreed and disputed facts, competing interpretations by claim ID, unsupported claim IDs, missing authorities and qualifications, and evidentiary inconsistencies. It may propose clarification requests. It never produces a verdict at this stage. The orchestrator assigns IDs (`Q-<round>-<n>`) and rejects a request that:

- targets a role other than Prosecution, Defence, Evidence or Legal Research;
- references an unknown claim, submission, evidence item or authority, or a claim outside its referenced submissions;
- asks for invented, assumed or supplementary evidence;
- asks for unrestricted tools, browsing, code execution or delegation, or names a tool outside the target's allowlist;
- has no claim, submission or evidence target;
- repeats an earlier question to the same role, unless it gives a justification and the earlier answer failed;
- exceeds the per-round limit (by priority) or the remaining execution budget.

Each answer is a new submission that references its question ID. It records the answer, sources, any revised interpretation, remaining uncertainty, and whether the question was resolved. Earlier submissions are never overwritten. After each round with rounds remaining, the Judge reviews the answers and may propose further questions.

## Deliberation policies and termination

| Setting | Default | CLI option |
| --- | ---: | --- |
| Clarification rounds | 2 | `--max-rounds` |
| Questions per round | 4 | `--max-questions` |
| Rebuttal rounds | 1 | `--rebuttal-rounds` |
| Final repair attempts | 1 | `--no-repair` |
| Agent executions | 24 | `--max-agent-runs` |
| Concurrent executions | 2 | `--max-concurrency` |

These are engineering defaults, not validated optimal settings. Deliberation ends with a recorded reason: `no_further_clarification`, `repeated_question` (every proposal repeated an earlier one), `all_requests_rejected`, `max_rounds`, `max_agent_executions`, `token_budget`, `preliminary_unavailable`, `time_budget`, `cancelled` or `critical_failure`. Disagreement alone never extends deliberation, and no loop is unbounded.

Rebuttals target opposing initial claim IDs and may record unsupported assertions, interpretive challenges, contradictory evidence and concessions, plus unresolved disagreements. Both rebuttals run or neither does. Consensus is never required.

## Verification

Stage 6 combines three sources of findings, each with a stable `VF-…` ID, severity (`critical`, `material`, `advisory`), basis (`deterministic` or `advisory`) and linked claim and submission IDs:

1. Verification Agent reference checks over every submission: evidence IDs, authority identity, source versions, provision paths, quotations, partial-excerpt qualification risks and unacknowledged contradicting evidence.
2. Workflow checks: snapshot fingerprint, handoff integrity of every submission, cross-submission claim ID uniqueness, reviewed-record references, clarification and rebuttal targets.
3. Optional advisory review (`--assisted-verification`) linked to claim IDs. It marks claims as `questioned` in the citation index and never changes deterministic findings.

Labels such as an explicit inference are advisory. Nothing is repaired or removed.

## Final synthesis and final verification

The final Judge receives the dossier, initial and rebuttal submissions, all critical and material findings, and the latest judicial review and clarification answers as the context budget permits. It must respond to every material finding by ID. Before publication, `final_checks` verifies the handoff, finding responses, references to both parties' claims (or a recorded one-sided limitation), the presence of unresolved questions where inputs remain unresolved, and research restrictions. If a check fails, one repair attempt receives the problems as `repair_notes`. A rejected output is withheld from the report (`final_analysis.output` is null) and the workflow becomes `partial`.

## Assistance and Research Mode

Assistance Mode is the default. Judge contracts carry typed observations (`legal-concept`, `party-position`, `review-question`). `agents/safeguards.py` applies layered checks. Directive recommendations ("should be convicted", "recommend a fine", "should the court not simply convict?") are refused in every register except an attributed party summary. Outcome assertions in the Judge's own voice ("the charge is made out", "the only reasonable conclusion") are refused in declarative text but allowed in review questions. Verbatim dossier excerpts are treated as evidence. Neutral terminology such as "a conviction requires proof of each element" is permitted. These checks reduce risk. They cannot guarantee compliance or replace human review.

Research Mode requires `research --authorised-research` and an eligible dossier. Only the labelled `simulated_finding` field can carry an outcome, with `undetermined` always available. The orchestrator permits a non-undetermined value only when every party and research submission exists, independent verification completed, and no material finding, limitation, unresolved clarification, coverage gap or dossier dispute remains. The report lists the gating reasons. Agreement between agents is not treated as correctness, and model confidence is not the standard of proof.

## Context management

`orchestration/context.py` selects records by role and task instead of passing the transcript. Critical records are always included: the dossier, research and party submissions for the relevant stage, the question being answered, the opposing submission for a rebuttal, and material findings. Optional records (earlier reviews, older answers, advisory findings) are added in priority order until the budget (`--context-budget`, default 10,000 local tokens) is reached. Each execution's `context` manifest lists included IDs, estimated tokens and omitted IDs with reasons. If critical context does not fit, the run is skipped with an explicit limitation, never truncated. The runner's model-facing view keeps all identifiers and collapses repeated claims to `duplicate_of` references. Generated text, original evidence and retrieved legal text keep separate fields.

## Budgets and concurrency

`BudgetLedger` enforces agent executions, tool calls, input and output tokens, wall-clock time and an optional estimated cost. Capacity is reserved atomically before tasks launch, and slots for later critical stages are held back so that deliberation cannot consume them. An `asyncio.Semaphore` limits concurrency, and each agent has its own timeout. `DatabaseCorpus` opens a separate session for every tool call, so concurrent agents never share a session.

Usage is never assumed to be zero. Reported provider usage is used when present, including for failed requests. The mock provider reports no tokens, so the ledger enforces with local estimates and labels them `estimated`. A remote request without reported usage is `unknown` and makes the cost unknown. Generative and embedding usage are tracked separately. Cost is `offline-no-charge` for the mock provider. For OpenAI it is estimated only from caller-supplied prices (`--price-input-per-million`, `--price-output-per-million`). JUDGE ships no price table. A cost limit (`--max-cost-usd`) needs prices for a remote provider. Without them, the ledger refuses remote executions instead of guessing. A partial failure never triggers an automatic workflow retry.

## Failure handling

| Failure | Behaviour |
| --- | --- |
| Evidence or Legal Research | Continue. Material limitation. No research verdict |
| Prosecution or Defence | Continue one-sided. Critical `one_sided` limitation, rebuttal skipped, final output must record the gap, status `partial` |
| Preliminary Judge | Clarification skipped (`preliminary_unavailable`) |
| Clarification answer | Recorded as failed and unresolved |
| Verification Agent | Workflow checks still run. Material limitation. No research verdict |
| Final Judge | One bounded repair, then `partial` with explicit findings |
| Rate limit, invalid output, timeout | Agent failure with error code and retryable flag. No automatic retry |
| Database unavailable | Tool results report `index_unavailable`. Legal claims stay unsupported |
| Coverage gap | Preserved in submissions, events, findings and report |
| Budget exhausted | Deliberation stops with a reason. A critical stage that cannot run yields `budget_exhausted` |
| Cancellation | Running agents are cancelled, records are preserved, status `cancelled` |

## Events

`orchestration/events.py` emits typed `WorkflowEvent` records with a deterministic event ID, run ID, monotonic sequence, UTC timestamp, stage, optional role and round, record IDs and structured metadata. Types include `workflow.started`, `stage.started`, `agent.started`, `agent.completed`, `agent.failed`, `submission.created`, `clarification.requested`, `clarification.rejected`, `clarification.completed`, `rebuttal.completed`, `verification.completed`, `budget.updated`, `workflow.warning`, `stage.completed`, `workflow.completed`, `workflow.failed` and `workflow.cancelled`.

Events carry identifiers, counts, statuses, error codes and tool summaries. They never carry API keys, prompts, provider reasoning or evidence text. `EventBus.subscribe()` returns an async iterator with a bounded queue that drops the oldest event when a consumer falls behind. Synchronous callbacks that raise are removed. The full trace is kept for JSONL export.

Since Phase 7, API runs persist every event in PostgreSQL. `EventBus(start_sequence=…)` continues numbering after the persisted `workflow.queued` event, so a run's sequence stays contiguous from 1. The background manager adds three lifecycle events of the same shape: `workflow.queued`, `workflow.cancellation_requested` and `workflow.interrupted`. Every run ends with exactly one terminal event. `GET /api/v1/runs/{id}/stream` serves the persisted events over SSE with Last-Event-ID replay and at-least-once delivery. See the [API reference](API.md#server-sent-events).

## Phase 7 robustness fixes

- An unexpected exception inside the orchestrator now ends the run as `failed` with termination `critical_failure`, an `internal_error` limitation, a report and a `workflow.failed` event. Before, it escaped without a terminal state.
- If an agent task crashes, its budget reservation is settled as unknown usage instead of being released. A failed paid request is never counted as free.
- A submission is recorded only for a completed execution. One that fails the integrity check marks the execution `failed` with code `integrity`, and no `submission.created` event is emitted.
- `AgentExecution.checks` keeps up to 300 grounding and integrity checks for each execution.

## Report

`FinalReport` (JSON) contains: metadata, mode limitations, charges, evidence summary, authorities with provenance, the prosecution and defence submissions, agreements, disagreements, clarifications and responses, rebuttals, verification findings, unresolved issues, the final analysis and its verification, the simulated finding (research only), limitations, executions, budget and usage, a profile summary, and a citation index linking every claim ID to evidence and authority IDs. `render_markdown` produces an 18-section Markdown report from the structured report alone.

## Execution profiles

| Profile | Stages | Purpose |
| --- | --- | --- |
| `single-agent` | Preparation, final Judge, final verification | Baseline from the dossier and legal tools alone |
| `independent` | Research, independent parties, verification, final Judge | Adversarial inputs without deliberation |
| `judge-centric` | All stages | Full bounded clarification and rebuttal (default) |

Profiles share the provider, model configuration, corpus and contracts. Each report's `profile_summary` records executions by role, tool calls, token estimates and context sizes. Profiles differ in resources, so comparisons are not controlled experiments until those differences are accounted for.

## CLI

Run from the repository root with the backend virtual environment activated. Outputs default to `data/runs/<run-id>/`, which Git ignores.

```sh
python -m judge_api.orchestration.cli run --case-file data/case_samples/example.json --dry-run
python -m judge_api.orchestration.cli run --case-file data/case_samples/example.json --provider mock --no-corpus --output-dir data/runs/example
python -m judge_api.orchestration.cli run --case-file data/case_samples/scenarios/contradictory-witnesses.json --profile independent
python -m judge_api.orchestration.cli run --case-file data/case_samples/example.json --max-rounds 1 --rebuttal-rounds 0 --max-agent-runs 12 --assisted-verification --events stderr
python -m judge_api.orchestration.cli research --authorised-research --case-file data/case_samples/example.json --provider mock
```

Other options select the model, retrieval mode (`--retrieval-mode`, `--no-lexical-fallback`), token, time, tool and cost budgets, concurrency, context budget, a fixed `--run-id` for reproducible identifiers, remote generation consent (`--confirm-remote`) and separate remote embedding consent (`--confirm-remote-embedding`). `--dry-run` prints the plan and limits without running agents or making requests. The command writes `result.json`, `events.jsonl` and `report.md`.

A mock run of the contradictory-witness scenario (`--no-corpus`) produced 13 agent executions: two research agents, two parties, the preliminary Judge, three clarification answers, one Judge review, two rebuttals, Verification and the final Judge. The Judge's second-round questions repeated unresolved ones and were rejected, ending deliberation with `repeated_question`. The run took 81 events, 14 tool calls and about 27,900 locally estimated input tokens, with no provider requests and no charge.

```text
1  workflow.started         pending
6  agent.started            independent_research  evidence
9  agent.started            independent_research  legal-research
15 agent.started            party_submissions     prosecution
18 agent.started            party_submissions     defence
22 stage.independence       party_submissions
31 clarification.requested  clarification         evidence        round 1
47 agent.started            clarification         judge           round 1 (review)
51 clarification.rejected   clarification         evidence        round 2 [repeated_question]
63 rebuttal.completed       rebuttal              prosecution
70 verification.completed   verification          {material: 1, advisory: 5}
79 verification.completed   final_verification    judge  {final_status: verified-structure}
81 workflow.completed       finished              {status: completed_with_limitations}
```

## Fictional scenarios

`data/case_samples/scenarios/` contains invented dossiers: a straightforward case, contradictory witness accounts, a possible honest-claim-of-right exception, legislation outside the corpus, and missing evidence. The failed-agent scenario is injected in tests with a scripted provider. Tests confirm that each scenario ends with unresolved issues preserved instead of a forced conclusion.

## Known limitations

- The mock provider exercises contracts and control flow. It is not legal analysis, and its token counts are local estimates.
- Live OpenAI generation and embeddings have not been verified with authorised credentials.
- Outcome safeguards are pattern-based and can miss paraphrased recommendations or flag unusual wording. Human review remains required.
- Clarification duplicate detection uses normalised text and word overlap, not semantic similarity.
- Rebuttal rounds after the first still target the opposing initial submission.
- Context sizes use JUDGE's local token rule, not a provider tokenizer.
- The CLI keeps workflow state in memory and JSON files. The Phase 7 API persists runs in PostgreSQL, but it has no user authentication. It is limited to loopback clients or a shared execution token. See [case management](CASE_MANAGEMENT.md).
- A run interrupted by a process failure is marked `interrupted` and is not resumed. Restarting it means starting a new run.
- The corpus covers three Queensland Acts and no case law. Coverage notices and partial-excerpt warnings mark gaps but cannot enumerate every missing exception.
