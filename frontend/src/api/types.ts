/**
 * Named aliases for the generated OpenAPI contract.
 *
 * Every domain type comes from `generated/schema.ts`, which
 * `npm run api:types` regenerates from the FastAPI schema. Only the loosely
 * typed report and output fields the backend declares as plain objects get
 * narrow local shapes below, and those are read defensively.
 */
import type { components, paths } from './generated/schema'

type Schemas = components['schemas']

export type Paths = paths

export type CaseCreate = Schemas['CaseCreate']
export type CaseUpdate = Schemas['CaseUpdate']
export type CaseDetail = Schemas['CaseDetail']
export type CaseSummary = Schemas['CaseSummary']
export type CasePage = Schemas['CasePage']
export type CaseDeletion = Schemas['CaseDeletion']
export type CaseClassification = CaseDetail['classification']
export type ResearchUse = CaseDetail['research_use']
export type CaseStatus = CaseDetail['status']

export type Dossier = Schemas['Dossier']
export type EvidenceItem = Schemas['EvidenceItem']
export type EvidenceKind = EvidenceItem['kind']
export type Dispute = Schemas['Dispute']
export type AllegedCharge = Schemas['AllegedCharge']

export type RevisionCreate = Schemas['RevisionCreate']
export type RevisionSummary = Schemas['RevisionSummary']
export type RevisionDetail = Schemas['RevisionDetail']
export type RevisionResult = Schemas['RevisionResult']
export type RevisionChanges = Schemas['RevisionChanges']
export type EvidenceMetadata = Schemas['EvidenceMetadata']
export type EvidenceRecord = Schemas['EvidenceRecord']
export type EvidenceUpsert = Schemas['EvidenceUpsert']
export type EvidenceRemoval = Schemas['EvidenceRemoval']

export type WorkflowConfig = Schemas['WorkflowConfig']
export type WorkflowBudgets = Schemas['WorkflowBudgets']
export type DeliberationPolicy = Schemas['DeliberationPolicy']
export type ProfileName = NonNullable<WorkflowConfig['profile']>
export type OperatingMode = NonNullable<WorkflowConfig['mode']>
export type ProviderName = NonNullable<WorkflowConfig['provider']>
export type RetrievalMode = NonNullable<WorkflowConfig['retrieval_mode']>

export type RunCreate = Schemas['RunCreate']
export type RunRerun = Schemas['RunRerun']
export type RunSummary = Schemas['RunSummary']
export type RunDetail = Schemas['RunDetail']
export type RunPage = Schemas['RunPage']
export type RunStatus = RunDetail['status']
export type CancelResult = Schemas['CancelResult']
export type Overview = Schemas['Overview']

export type ExecutionSummary = Schemas['ExecutionSummary']
export type ExecutionDetail = Schemas['ExecutionDetail']
export type AgentExecution = Schemas['AgentExecution']
export type Role = AgentExecution['role']
export type TaskKind = AgentExecution['task']
export type WorkflowStage = AgentExecution['stage']
export type ExecutionStatus = AgentExecution['status']
export type Check = Schemas['Check']
export type ToolSummary = Schemas['ToolSummary']
export type ContextManifest = Schemas['ContextManifest']

export type SubmissionEntry = Schemas['SubmissionEntry']
export type SubmissionPage = Schemas['SubmissionPage']
export type Submission = Schemas['Submission']
export type IdentifiedFact = Schemas['IdentifiedFact']
export type IdentifiedLegalClaim = Schemas['IdentifiedLegalClaim']
export type IdentifiedIssue = Schemas['IdentifiedIssue']
export type AuthorityLocator = Schemas['AuthorityLocator']
export type Citation = Schemas['Citation']
export type CoverageNotice = Schemas['CoverageNotice']
export type Quote = Schemas['Quote']

export type WorkflowEvent = Schemas['WorkflowEvent']
export type EventPage = Schemas['EventPage']

export type ReportEnvelope = Schemas['ReportEnvelope']
export type FinalReport = Schemas['FinalReport']
export type WorkflowMetadata = Schemas['WorkflowMetadata']
export type AuthorityEntry = Schemas['AuthorityEntry']
export type CitationEntry = Schemas['CitationEntry']
export type VerificationFinding = Schemas['VerificationFinding']
export type RebuttalRecord = Schemas['RebuttalRecord']
export type Challenge = Schemas['Challenge']
export type FinalAnalysis = Schemas['FinalAnalysis']
export type SimulatedFinding = Schemas['SimulatedFinding']
export type Limitation = Schemas['Limitation']
export type BudgetState = Schemas['BudgetState']
export type ProfileSummary = Schemas['ProfileSummary']
export type SubmissionDigest = Schemas['SubmissionDigest']

export type WorkflowProfile = Schemas['WorkflowProfile']
export type ProviderInfo = Schemas['ProviderInfo']
export type Capabilities = Schemas['Capabilities']
export type SystemStatus = Schemas['SystemStatus']
export type ComponentStatus = Schemas['ComponentStatus']
export type InfoResponse = Schemas['InfoResponse']

export type DocumentView = Schemas['DocumentView']
export type DocumentPage = Schemas['Page_DocumentView_']
export type VersionView = Schemas['VersionView']
export type VersionPage = Schemas['Page_VersionView_']
export type ProvisionView = Schemas['ProvisionView']
export type ProvisionPage = Schemas['ProvisionPage']
export type SearchRequest = Schemas['SearchRequest']
export type LookupRequest = Schemas['LookupRequest']
export type SearchResponse = Schemas['SearchResponse']
export type RankedPassage = Schemas['RankedPassage']
export type SourceSegment = Schemas['SourceSegment']
export type HierarchyRequest = Schemas['HierarchyRequest']
export type HierarchyPage = Schemas['HierarchyPage']
export type RetrievalStatus = Schemas['RetrievalStatus']

/* Report fields the backend declares as plain objects. */

export type ReportFact = {
  statement?: string
  classification?: string
  evidence_ids?: string[]
  contradicted_by?: string[]
  quote?: Quote | null
  id?: string
}

export type ReportEvidenceSummary = {
  evidence_id?: string
  kind?: string
  label?: string
  source?: string
  cited_by?: string[]
}

/** The backend appends this row to `evidence_summary` when the Evidence agent ran. */
export type ReportEvidenceInconsistency = {
  topic?: string
  question_for_review?: string
  [key: string]: unknown
}

export type ReportEvidenceRow = ReportEvidenceSummary & {
  evidence_agent_inconsistencies?: ReportEvidenceInconsistency[]
}

/** Separate dossier evidence rows from the Evidence agent's inconsistency row. */
export function splitEvidenceSummary(rows: readonly unknown[]): {
  evidence: ReportEvidenceSummary[]
  inconsistencies: ReportEvidenceInconsistency[]
} {
  const evidence: ReportEvidenceSummary[] = []
  const inconsistencies: ReportEvidenceInconsistency[] = []
  for (const raw of rows) {
    if (!raw || typeof raw !== 'object') continue
    const row = raw as ReportEvidenceRow
    if (Array.isArray(row.evidence_agent_inconsistencies)) {
      inconsistencies.push(...row.evidence_agent_inconsistencies)
    } else if (typeof row.evidence_id === 'string') {
      evidence.push(row)
    }
  }
  return { evidence, inconsistencies }
}

export type ReportDisagreement = {
  disputed_fact?: ReportFact
  competing_interpretation?: Record<string, unknown>
  rebuttal_disagreement?: { topic?: string; question_for_review?: string }
  role?: string
}

export type ClarificationResponse = {
  role?: string
  round?: number
  answer?: string
  status?: string
  resolution?: string
  question_id?: string
  evidence_ids?: string[]
  authority_ids?: string[]
  execution_id?: string | null
  submission_id?: string | null
  remaining_uncertainty?: { topic?: string; question_for_review?: string }[]
  revised_interpretation?: string | null
}

export type ReportClarification = {
  round?: number
  question_id?: string
  question?: string
  target_role?: string
  reason?: string
  status?: string
  claim_ids?: string[]
  rejection_reasons?: string[]
  response?: ClarificationResponse | null
}

export type ReportIssue = {
  issue_id?: string
  topic?: string
  question_for_review?: string
  source?: string
  submission_id?: string
}

export type ReportExecution = {
  execution_id?: string
  role?: string
  task?: string
  round?: number
  stage?: string
  status?: string
  attempt?: number
  error_code?: string | null
  tool_calls?: number
  duration_ms?: number
  usage_basis?: string
  input_tokens?: number | null
  output_tokens?: number | null
  estimated_input_tokens?: number
  estimated_output_tokens?: number
  omitted_context?: number
}

/* Scientific evaluation (Phase 9) */
export type DatasetSummary = Schemas['DatasetSummary']
export type DatasetDetail = Schemas['DatasetDetail']
export type DatasetCase = Schemas['DatasetCase']
export type ConditionCatalogue = Schemas['ConditionCatalogue']
export type EvaluationCondition = Schemas['Condition']
export type ExperimentSummary = Schemas['ExperimentSummary']
export type ExperimentDetail = Schemas['ExperimentDetail']
export type ExperimentPage = Schemas['ExperimentPage']
export type ExperimentView = Schemas['ExperimentView']
export type ExperimentUsage = Schemas['ExperimentUsage']
export type ExperimentStatus = ExperimentDetail['status']
export type ObservationRecord = Schemas['ObservationRecord']
export type ResultsView = Schemas['ResultsView']
export type Comparability = Schemas['Comparability']
export type ComparabilityDifference = Schemas['Difference']
export type ExperimentSpec = Schemas['ExperimentSpec']

/** Loosely typed analysis payload (`analysis-1.0`), read defensively. */
export type MetricSummary = {
  n: number
  mean: number | null
  median: number | null
  q1: number | null
  q3: number | null
  minimum: number | null
  maximum: number | null
  missing: number
  pooled?: { numerator: number; denominator: number; value: number | null }
}
export type AnalysisComparison = {
  metric: string
  condition_a: string
  condition_b: string
  n_pairs: number
  n_clusters: number
  mean_a: number | null
  mean_b: number | null
  mean_difference: number | null
  ci_low: number | null
  ci_high: number | null
  wilcoxon_p: number | null
  permutation_p: number | null
  mcnemar_p: number | null
  holm_p: number | null
  note: string | null
  family: string
  direction: number
}
export type Analysis = {
  analysis_version: string
  stage: string
  evidence_label: string
  evidence_label_reasons: string[]
  weakest_annotation_status: string | null
  unit_of_analysis: string
  accounting: {
    planned: number
    excluded: { observation_key: string; reason: string }[]
    by_status: Record<string, number>
    not_run: { observation_key: string; reason: string | null }[]
    without_report: string[]
  }
  conditions: Record<
    string,
    { observations: number; metrics: Record<string, MetricSummary> }
  >
  comparisons: AnalysisComparison[]
  manipulation_checks?: {
    condition: string
    reference: string
    factor: string | null
    paired_cases: number
    cases_with_workflow_change: number
    effective: boolean | null
    note: string | null
  }[]
  pareto: Record<string, number | string | null>[]
  notes: string[]
}
