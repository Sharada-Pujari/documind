/** Shapes returned by the DocuMind API (mirrors `backend/app/schemas`). */

/** The role is stored in the database. The UI uses it to choose screens, but the server decides what is allowed. */
export type Role = "admin" | "employee";

export interface User {
  id: string;
  name: string;
  email: string;
  role: Role;
  department: string | null;
  is_active: boolean;
  created_at: string;
}

export interface LoginResult {
  token: string;
  role: Role;
}

export interface AuthConfig {
  registration_enabled: boolean;
}

export interface DocumentOut {
  id: string;
  filename: string;
  file_type: string;
  size_bytes: number;
  status: "pending" | "processing" | "ready" | "failed";
  error_message: string | null;
  page_count: number | null;
  chunk_count: number;
  page_basis: "native" | "estimated" | null;
  version: number;
  created_at: string;
  processed_at: string | null;
}

export interface UploadResult {
  filename: string;
  outcome: "accepted" | "duplicate" | "rejected";
  document: DocumentOut | null;
  error: string | null;
}

export interface ChunkOut {
  id: string;
  chunk_index: number;
  document_id: string;
  document_name: string;
  text: string;
  page_start: number;
  page_end: number;
  extra: Record<string, unknown>;
}

export interface AnswerSource {
  id: number;
  cited: boolean;
  document_id: string;
  document_name: string;
  chunk_id: string;
  page_start: number;
  page_end: number;
  page_basis: "native" | "estimated" | null;
  section: string | null;
  excerpt: string;
  rerank_score: number | null;
  dense_rank: number | null;
  keyword_rank: number | null;
  document_deleted: boolean;
  /** The viewer can no longer read this document, so the excerpt was removed from the saved answer. */
  access_revoked: boolean;
}

export interface RetrievalInfo {
  mode: string;
  top_k: number;
  reranked: boolean;
  top_rerank_score: number | null;
  min_rerank_score: number;
  candidates: Record<string, number | boolean> | null;
  timings: Record<string, number>;
  took_ms: number;
  standalone_question: string | null;
  rewrite_failed: boolean;
}

export interface GenerationInfo {
  provider: string;
  model: string;
  llm_ms: number;
  input_tokens: number | null;
  output_tokens: number | null;
  finish_reason: string | null;
  context_chunks: number;
  context_chars: number;
}

/** no_evidence | low_relevance | model_declined | uncited_answer (| too_few_documents for comparisons) */
export type InsufficientReason = string;

export interface ChatResponse {
  question: string;
  answer: string;
  sufficient_evidence: boolean;
  insufficient_reason: InsufficientReason | null;
  sources: AnswerSource[];
  retrieval: RetrievalInfo;
  generation: GenerationInfo | null;
  cached: boolean;
}

export interface ConversationReply extends ChatResponse {
  conversation_id: string;
  conversation_title: string;
  user_message_id: string;
  message_id: string;
}

export interface ConversationOut {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  message_count: number;
}

export interface MessageOut {
  id: string;
  position: number;
  role: "user" | "assistant";
  content: string;
  created_at: string;
  sufficient_evidence: boolean | null;
  insufficient_reason: InsufficientReason | null;
  sources: AnswerSource[];
  retrieval: RetrievalInfo | null;
  generation: GenerationInfo | null;
}

export interface ConversationDetail extends ConversationOut {
  messages: MessageOut[];
}

export interface CompareDocument {
  document_id: string;
  document_name: string;
  included: boolean;
  reason: string | null;
  top_rerank_score: number | null;
  chunks_retrieved: number;
}

export interface CompareResponse {
  topic: string;
  answer: string;
  sufficient_evidence: boolean;
  insufficient_reason: InsufficientReason | null;
  documents: CompareDocument[];
  sources: AnswerSource[];
  documents_cited: number;
  generation: GenerationInfo | null;
  took_ms: number;
}

export interface DependencyStatus {
  ok: boolean;
  error: string | null;
}

export interface Readiness {
  status: "ready" | "degraded";
  postgres: DependencyStatus;
  qdrant: DependencyStatus;
}

export interface Health {
  status: string;
  app: string;
  version: string;
}

// ----------------------------------------------------------------------------- evaluation
export interface RetrievalModeMetrics {
  label: string;
  n_questions?: number;
  "precision@1"?: number | null;
  "precision@3"?: number | null;
  "precision@5"?: number | null;
  "recall@1"?: number | null;
  "recall@3"?: number | null;
  "recall@5"?: number | null;
  mrr?: number | null;
  mean_latency_ms?: number | null;
  not_computed?: string;
}

export interface GateSweepRow {
  threshold: number;
  refusal_precision: number | null;
  refusal_recall: number | null;
  false_refusal_rate: number | null;
}

export interface GateMetrics {
  threshold: number;
  n_answerable: number;
  n_unanswerable: number;
  true_refusals: number;
  missed_refusals: number;
  false_refusals: number;
  true_answers: number;
  refusal_precision: number | null;
  refusal_recall: number | null;
  false_refusal_rate: number | null;
  lowest_answerable_score: number | null;
  highest_unanswerable_score: number | null;
  margin?: number;
  sweep: GateSweepRow[];
}

export interface GenerationMetrics {
  status: "computed" | "not_computed";
  reason?: string;
  provider?: string;
  model?: string;
  judge?: string;
  faithfulness?: number | null;
  faithfulness_n?: number;
  faithfulness_judge_failures?: number;
  answer_relevancy?: number | null;
  answer_relevancy_n?: number;
  answer_relevancy_judge_failures?: number;
  answerable_answered?: number;
  answerable_total?: number;
  unanswerable_refused?: number;
  unanswerable_total?: number;
  model_errors?: number;
}

export interface EvaluationMetrics {
  retrieval: Record<string, RetrievalModeMetrics>;
  context: { top_k: number; n_questions: number; precision: number | null; recall: number | null };
  gate: GateMetrics;
  generation: GenerationMetrics;
}

export interface EvaluationSummary {
  dataset: string;
  questions_total: number;
  questions_scored: number;
  answerable: number;
  unanswerable: number;
  skipped: { id: string; reason: string }[];
  documents: string[];
  chunks: number;
}

export interface EvaluationRetrievedItem {
  document: string;
  chunk_index: number;
  pages: [number, number];
  relevant: boolean;
  rerank_score: number | null;
}

export interface EvaluationQuestionResult {
  id: string;
  question: string;
  answerable: boolean;
  evidence_count: number;
  modes: Record<
    string,
    { reciprocal_rank?: number; retrieved?: EvaluationRetrievedItem[]; not_computed?: string }
  >;
  gate: { best_rerank_score: number | null; refused: boolean; reason: string | null };
  generation?: {
    answered: boolean;
    answer?: string;
    faithfulness?: number;
    answer_relevancy?: number;
    error?: string;
    faithfulness_error?: string;
    answer_relevancy_error?: string;
  };
}

export interface EvaluationRun {
  id: string;
  status: "pending" | "running" | "completed" | "failed";
  dataset: string;
  config: Record<string, string | number | boolean | null>;
  summary: EvaluationSummary | null;
  metrics: EvaluationMetrics | null;
  notes: string[] | null;
  error_message: string | null;
  progress_done: number;
  progress_total: number;
  created_at: string;
  completed_at: string | null;
  per_question?: EvaluationQuestionResult[] | null;
}

// ----------------------------------------------------------------------------- admin
export type Visibility = "company" | "restricted";

export interface Activity {
  id: string;
  action: string;
  message: string;
  actor_name: string | null;
  actor_role: string | null;
  target_label: string | null;
  created_at: string;
}

export interface Dashboard {
  documents_total: number;
  documents_ready: number;
  documents_processing: number;
  documents_failed: number;
  chunks_total: number;
  employees_total: number;
  employees_active: number;
  questions_total: number;
  questions_last_7_days: number;
  recent_activity: Activity[];
}

export interface EmployeeBrief {
  id: string;
  name: string;
  email: string;
  department: string | null;
}

export interface AdminDocument extends DocumentOut {
  visibility: Visibility;
  uploaded_by_name: string | null;
  granted_users: number;
  granted_departments: number;
}

export interface AdminDocumentDetail extends AdminDocument {
  times_cited: number;
  users: EmployeeBrief[];
  departments: string[];
}

export interface AdminUploadResult {
  filename: string;
  outcome: "accepted" | "duplicate" | "rejected";
  document: AdminDocument | null;
  error: string | null;
}

export interface Permissions {
  document_id: string;
  visibility: Visibility;
  users: EmployeeBrief[];
  departments: string[];
}

export interface Employee {
  id: string;
  name: string;
  email: string;
  department: string | null;
  is_active: boolean;
  created_at: string;
  last_login_at: string | null;
  questions_asked: number;
  accessible_documents: number;
}

export interface EmployeeList {
  items: Employee[];
  total: number;
  departments: string[];
}

export interface EmployeeDetail extends Employee {
  documents: DocumentOut[];
  recent_questions: number;
}

export interface EmployeeCreateBody {
  name: string;
  email: string;
  password: string;
  department: string | null;
}

export interface EmployeePatchBody {
  name?: string;
  department?: string | null;
  is_active?: boolean;
  new_password?: string;
}

export interface DayCount {
  day: string;
  questions: number;
}

export interface Analytics {
  days: number;
  questions_total: number;
  answered: number;
  unanswered: number;
  questions_per_day: DayCount[];
  most_used_documents: { document_id: string; filename: string; citations: number }[];
  least_used_documents: { document_id: string; filename: string; citations: number }[];
  most_active_employees: { id: string; name: string; email: string; questions: number; last_active: string | null }[];
  processing: {
    ready: number;
    failed: number;
    in_progress: number;
    total_size_bytes: number;
    total_pages: number;
    avg_chunks_per_document: number | null;
  };
  recent_activity: Activity[];
  events_considered: number;
  truncated: boolean;
}

// ----------------------------------------------------------------------------- employee
export interface EmployeeDocument {
  id: string;
  filename: string;
  file_type: string;
  size_bytes: number;
  page_count: number | null;
  version: number;
  updated_at: string;
  shared_with_you: boolean;
}

export interface EmployeeDashboard {
  name: string;
  department: string | null;
  accessible_documents: number;
  questions_asked: number;
  conversations_total: number;
  recent_conversations: ConversationOut[];
}

/** The smallest description of a document the pickers need. */
export interface PickableDocument {
  id: string;
  filename: string;
}