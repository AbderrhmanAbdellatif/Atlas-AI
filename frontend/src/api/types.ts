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

/**
 * app/api/routes/health.py InfoConfig (Step 4B0): the closed allowlist of the
 * API process's settings. No other setting is ever published, so none is
 * modelled here.
 */
export interface InfoConfig {
  exchange_id: string;
  market_symbols: string[];
  market_timeframes: string[];
  collection_interval_seconds: number;
  scheduler_enabled: boolean;
  scheduler_timezone: string;
  scheduler_collection_enabled: boolean;
  scheduler_pipeline_interval_seconds: number | null;
  scheduler_reconciliation_interval_seconds: number | null;
  scheduler_misfire_grace_seconds: number;
  max_test_consultations_per_specification: number;
  atlas_allow_new_test_consultation: boolean;
}

/** GET /info */
export interface InfoResponse {
  app: string;
  version: string;
  environment: string;
  dry_run_only: boolean;
  live_trading_supported: false;
  config: InfoConfig;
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

export const ATTEMPT_TRIGGERS = ["scheduled", "manual"] as const;
export type AttemptTrigger = (typeof ATTEMPT_TRIGGERS)[number];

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
  /** Step 5B1a: "manual" when a research run request became this job. */
  trigger: AttemptTrigger;
  /** The public id of that request; null for a scheduled job. */
  run_request_id: string | null;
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

// ---- Step 3B market-data reads (app/api/routes/operations.py) -------------
// Only the fields the backend sends. There is no market metadata payload, no
// issue detail or context, no row id and no candle price anywhere here.

export const COLLECTION_OUTCOMES = ["succeeded", "partial", "failed", "unfinished"] as const;
export type CollectionOutcome = (typeof COLLECTION_OUTCOMES)[number];

/** The backend's DataQualityKind values, in its order. */
export const ISSUE_KINDS = [
  "duplicate_candle",
  "malformed_row",
  "missing_interval",
  "invalid_timestamp",
  "unaligned_timestamp",
  "inconsistent_ohlc",
  "negative_volume",
  "non_positive_price",
  "stale_series",
  "incomplete_candle",
  "out_of_order",
] as const;
export type IssueKind = (typeof ISSUE_KINDS)[number];

export const ISSUE_SEVERITIES = ["rejected", "warning"] as const;
export type IssueSeverity = (typeof ISSUE_SEVERITIES)[number];

/** A series exactly as the backend returned it. Never built from user input. */
export interface SeriesRef {
  exchange: string;
  symbol: string;
  timeframe: string;
}

/** GET /operations/market-summary */
export interface MarketSummaryView {
  configured_series: number;
  series_with_candles: number;
  series_with_collection_runs: number;
  persisted_markets: number;
  latest_collection_outcomes: Record<CollectionOutcome, number>;
  configuration_source: "api_settings";
}

export interface StoredMarketView {
  base: string;
  quote: string;
  market_type: string;
  /** The exchange's own flag when the market was last read. */
  active_on_exchange: boolean;
  retrieved_at: string;
}

export interface CandleCoverageView {
  count: number;
  oldest_open_time: string | null;
  newest_open_time: string | null;
}

export interface CollectionOutcomeView {
  /** Decided by the backend; shown as sent, never recomputed. */
  outcome: CollectionOutcome;
  started_at: string;
  finished_at: string | null;
  candles_fetched: number;
  candles_stored: number;
  duplicates_skipped: number;
  pages_fetched: number;
  error_code: string | null;
}

export interface LatestIssueView {
  kind: string;
  severity: IssueSeverity;
  detected_at: string;
  open_time: string | null;
}

/** GET /operations/market-series */
export interface MarketSeriesView {
  series: SeriesRef;
  configured: boolean;
  market: StoredMarketView | null;
  candles: CandleCoverageView;
  latest_collection: CollectionOutcomeView | null;
  /** The most recently recorded issue (highest insertion id). */
  latest_recorded_issue: LatestIssueView | null;
}

/** GET /operations/collection-runs */
export interface CollectionRunView extends CollectionOutcomeView {
  series: SeriesRef;
  requested_since: string | null;
  source: string;
}

/** GET /operations/quality-issues */
export interface QualityIssueView {
  series: SeriesRef;
  kind: string;
  severity: IssueSeverity;
  detected_at: string;
  open_time: string | null;
  collection_started_at: string | null;
}

// ---- Step 5C manual research runs -----------------------------------------
// GET /research/specifications, GET /operations/research-requests and
// POST /actions/research-runs. The request body has three fields; everything
// else about a run - its time, its job, its identity - is the server's.

/** The in-sample roles a manual run may use. There is no held-out role here. */
export const SPLIT_ROLES = ["development", "validation"] as const;
export type SplitRole = (typeof SPLIT_ROLES)[number];

/** GET /research/specifications - SpecificationView (accepted versions only). */
export interface SpecificationView {
  specification_id: string;
  specification_version: number;
  timeframe: string;
  symbols: string[];
  created_at: string;
}

/** The backend's derived request status: queued until claimed, then the attempt's. */
export const RUN_REQUEST_STATUSES = ["queued", "running", "succeeded", "skipped", "failed"] as const;
export type RunRequestStatus = (typeof RUN_REQUEST_STATUSES)[number];

/** GET /operations/research-requests and the POST answer - ResearchRequestView. */
export interface ResearchRequestView {
  run_request_id: string;
  status: RunRequestStatus;
  requested_at: string;
  specification_id: string;
  specification_version: number;
  split_role: SplitRole;
  /** The public id of the latest attempt; null while queued. */
  job_attempt_id: string | null;
}

/** The whole POST body. Built from a backend specification row and a fixed role. */
export interface ResearchRunSubmission {
  specification_id: string;
  specification_version: number;
  split_role: SplitRole;
}

/** The action's closed refusal vocabulary (app/api/routes/actions.py RefusalReason). */
export const ACTION_REFUSAL_REASONS = [
  "host_not_allowed",
  "origin_not_allowed",
  "actions_disabled",
  "unsupported_media_type",
  "invalid_idempotency_key",
  "request_too_large",
  "invalid_request",
  "unknown_specification",
  "specification_not_runnable",
  "idempotency_key_reused",
  "run_already_pending",
  "queue_full",
] as const;
export type ActionRefusalReason = (typeof ACTION_REFUSAL_REASONS)[number];

/**
 * What one submission came to. Accepted is not succeeded: `request.status`
 * says where the run is. Uncertain means the answer could not be read - the
 * request may or may not be stored, and only a retry with the same key is safe.
 */
export type SubmissionResult =
  | { outcome: "accepted"; replayed: boolean; request: ResearchRequestView }
  | { outcome: "refused"; reason: ActionRefusalReason; pendingRunRequestId: string | null }
  | { outcome: "uncertain"; requestId: string | null };
