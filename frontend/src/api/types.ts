/**
 * Response shapes of the existing backend endpoints, copied from the Pydantic
 * models in app/api/routes. These describe what the backend sends; the
 * dashboard derives nothing from them beyond display formatting.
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

/** GET /research/reports - ReportView. ``payload`` is not shown on the dashboard. */
export interface ReportView {
  report_id: string;
  report_kind: string;
  schema_version: string;
  as_of: string;
  report_hash: string;
  hash_verified: boolean;
  aggregator_version: string;
  code_version: string | null;
  generated_at: string;
  simulated: boolean;
  payload: Record<string, unknown>;
}
