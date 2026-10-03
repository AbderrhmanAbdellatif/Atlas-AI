/**
 * Response shapes of the backend endpoints, copied from the Pydantic models in
 * app/api/routes. They describe what the backend sends; the dashboard derives
 * nothing from them beyond display formatting. Fields the backend never sends
 * (recipients, payloads, evidence, internal row ids) do not exist here.
 */

/** app/api/routes/health.py ComponentHealth */
export interface ComponentHealth {
  status: "ok" | "error" | "disabled" | "degraded";
  detail?: string | null;
}

export type JobAttemptStatus = "RUNNING" | "SUCCEEDED" | "FAILED" | "SKIPPED";

/** app/api/routes/health.py SchedulerHealth */
export interface SchedulerHealth extends ComponentHealth {
  status: "ok" | "degraded" | "disabled";
  last_attempt_status?: JobAttemptStatus | null;
  last_attempt_age_seconds?: number | null;
}

/** GET /health/ready (200 when ok, 503 when degraded; same body either way). */
export interface ReadinessResponse {
  status: "ok" | "degraded";
  version: string;
  components: {
    scheduler?: SchedulerHealth;
    [name: string]: ComponentHealth | SchedulerHealth | undefined;
  };
}

/** GET /info */
export interface InfoResponse {
  app: string;
  version: string;
  environment: string;
  dry_run_only: boolean;
  live_trading_supported: false;
  config: Record<string, unknown>;
}

// ---- Step 2B operational reads (app/api/routes/operations.py) -------------

export const JOB_TYPES = [
  "collect_market_data",
  "run_research",
  "build_report",
  "deliver_report",
] as const;
export type JobType = (typeof JOB_TYPES)[number];

export const ATTEMPT_STATUSES = ["RUNNING", "SUCCEEDED", "FAILED", "SKIPPED"] as const;

export const REPORT_KINDS = [
  "walk_forward_summary",
  "selection_ranking",
  "suitability",
  "provenance",
] as const;
export type ReportKind = (typeof REPORT_KINDS)[number];

/** Every list endpoint answers one page and an opaque cursor for the next. */
export interface Page<T> {
  items: T[];
  /** Opaque. Passed back exactly as received; never decoded or built. */
  next_cursor: string | null;
  limit: number;
}

/** GET /operations/attempts - AttemptView */
export interface AttemptView {
  job_attempt_id: string;
  scheduled_job_id: string;
  job_type: JobType;
  scheduled_for: string;
  attempt: number;
  status: JobAttemptStatus;
  error_class: string | null;
  started_at: string;
  finished_at: string | null;
  report_id: string | null;
  correlation_id: string;
}

export interface AttemptSummaryView {
  attempt: number;
  status: JobAttemptStatus;
  error_class: string | null;
  started_at: string;
  finished_at: string | null;
  report_id: string | null;
}

export interface JobSubjectView {
  specification_id: string | null;
  specification_version: number | null;
  specification_hash: string | null;
  split_role: string | null;
  report_kind: string | null;
}

export interface GroupJobView {
  scheduled_job_id: string;
  job_type: JobType;
  subject: JobSubjectView;
  attempt_count: number;
  latest_attempt: AttemptSummaryView | null;
}

export type StageName = "collection" | "research" | "report" | "delivery";
export type StageState =
  | "not_scheduled"
  | "failed"
  | "running"
  | "no_attempt"
  | "skipped"
  | "succeeded";

export interface StageCounts {
  failed: number;
  running: number;
  no_attempt: number;
  skipped: number;
  succeeded: number;
}

export interface StageView {
  stage: StageName;
  /** Decided by the backend. The dashboard displays it and never recomputes it. */
  state: StageState;
  counts: StageCounts;
  jobs: GroupJobView[];
}

/** GET /operations/scheduled-groups - ScheduledGroupView */
export interface ScheduledGroupView {
  /** A presentation grouping key for an exact scheduled time - not a run identity. */
  scheduled_for_key: string;
  scheduled_for: string;
  stages: StageView[];
  report_ids: string[];
}

export interface MarketRef {
  exchange: string;
  symbol: string;
  timeframe: string;
}

export interface DeliveryRollup {
  total: number;
  confirmed: number;
  unknown: number;
  failed: number;
  in_progress: number;
  no_attempt: number;
}

/** GET /research/report-summaries - ReportSummaryView (no payload, no evidence). */
export interface ReportSummaryView {
  report_id: string;
  report_kind: string;
  schema_version: string;
  as_of: string;
  generated_at: string;
  report_hash: string;
  simulated: boolean;
  aggregator_version: string;
  code_version: string | null;
  market: MarketRef | null;
  scope: {
    specification_hash: string | null;
    split_role: string | null;
    exchange: string | null;
    symbol: string | null;
    timeframe: string | null;
  };
  produced_by_fire_count: number;
  latest_produced_for: string | null;
  deliveries: DeliveryRollup;
}

export type DeliveryState = "confirmed" | "unknown" | "failed" | "in_progress" | "no_attempt";

/** GET /operations/deliveries - DeliveryView (no recipient of any kind). */
export interface DeliveryView {
  delivery_id: string;
  report_id: string;
  channel: "telegram";
  created_at: string;
  attempt_count: number;
  state: DeliveryState;
  latest_attempt: {
    attempt: number;
    status: "RUNNING" | "CONFIRMED_SUCCESS" | "FAILED" | "UNKNOWN";
    error_class: string | null;
    started_at: string;
    finished_at: string | null;
  } | null;
  last_activity_at: string | null;
}
