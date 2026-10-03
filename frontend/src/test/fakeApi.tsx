import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { App } from "../App";
import type { AtlasApi } from "../api/client";
import { ApiProvider } from "../api/context";
import type {
  AttemptView,
  DeliveryView,
  InfoResponse,
  Page,
  ReadinessResponse,
  ReportSummaryView,
  ScheduledGroupView,
  StageView,
} from "../api/types";

export const READY: ReadinessResponse = {
  status: "ok",
  version: "0.1.0",
  components: {
    database: { status: "ok", detail: null },
    telegram: { status: "disabled", detail: null },
    llm: { status: "disabled", detail: null },
    scheduler: {
      status: "ok",
      detail: null,
      last_attempt_status: "SUCCEEDED",
      last_attempt_age_seconds: 240,
    },
  },
};

export const INFO: InfoResponse = {
  app: "Atlas AI",
  version: "0.1.0",
  environment: "development",
  dry_run_only: true,
  live_trading_supported: false,
  config: {},
};

export function attempt(overrides: Partial<AttemptView> = {}): AttemptView {
  return {
    job_attempt_id: "attempt-uuid-0001",
    scheduled_job_id: "job-uuid-0001",
    job_type: "collect_market_data",
    scheduled_for: "2026-10-01T12:00:00Z",
    attempt: 1,
    status: "SUCCEEDED",
    error_class: null,
    started_at: "2026-10-01T12:00:01Z",
    finished_at: "2026-10-01T12:00:09Z",
    report_id: null,
    correlation_id: "correlation-uuid-0001",
    ...overrides,
  };
}

export const ATTEMPTS: AttemptView[] = [
  attempt({
    job_attempt_id: "a-3",
    job_type: "deliver_report",
    status: "SKIPPED",
    error_class: "delivery_unconfirmed",
  }),
  attempt({
    job_attempt_id: "a-2",
    job_type: "run_research",
    attempt: 2,
    status: "FAILED",
    error_class: "research_refused",
  }),
  attempt({ job_attempt_id: "a-1" }),
];

function stage(
  name: StageView["stage"],
  state: StageView["state"],
  counts: Partial<StageView["counts"]>,
): StageView {
  return {
    stage: name,
    state,
    counts: { failed: 0, running: 0, no_attempt: 0, skipped: 0, succeeded: 0, ...counts },
    jobs: [],
  };
}

/** A mixed group: the backend's states, deliberately not derivable from counts alone. */
export const GROUP: ScheduledGroupView = {
  scheduled_for_key: "2026-10-01T12:00:00+00:00",
  scheduled_for: "2026-10-01T12:00:00Z",
  stages: [
    stage("collection", "succeeded", { succeeded: 1 }),
    stage("research", "failed", { failed: 1, succeeded: 1 }),
    stage("report", "skipped", { skipped: 1, succeeded: 2 }),
    stage("delivery", "not_scheduled", {}),
  ],
  report_ids: ["report-uuid-0001"],
};

export function summary(overrides: Partial<ReportSummaryView> = {}): ReportSummaryView {
  return {
    report_id: "report-uuid-0001",
    report_kind: "walk_forward_summary",
    schema_version: "1",
    as_of: "2026-09-30T00:00:00Z",
    generated_at: "2026-09-30T00:05:00Z",
    report_hash: "abcdef0123456789".repeat(4),
    simulated: true,
    aggregator_version: "agg-1",
    code_version: null,
    market: { exchange: "binance", symbol: "BTC/USDT", timeframe: "1h" },
    scope: {
      specification_hash: null,
      split_role: "validation",
      exchange: "binance",
      symbol: null,
      timeframe: null,
    },
    produced_by_fire_count: 3,
    latest_produced_for: "2026-10-01T12:00:00Z",
    deliveries: { total: 3, confirmed: 1, unknown: 1, failed: 0, in_progress: 0, no_attempt: 1 },
    ...overrides,
  };
}

export function delivery(overrides: Partial<DeliveryView> = {}): DeliveryView {
  return {
    delivery_id: "delivery-uuid-0001",
    report_id: "report-uuid-0001",
    channel: "telegram",
    created_at: "2026-10-01T12:01:00Z",
    attempt_count: 2,
    state: "unknown",
    latest_attempt: {
      attempt: 2,
      status: "UNKNOWN",
      error_class: "transport_timeout",
      started_at: "2026-10-01T12:02:00Z",
      finished_at: "2026-10-01T12:02:30Z",
    },
    last_activity_at: "2026-10-01T12:02:30Z",
    ...overrides,
  };
}

export function page<T>(items: T[], nextCursor: string | null = null, limit = 50): Page<T> {
  return { items, next_cursor: nextCursor, limit };
}

/** A promise that never settles: the loading state stays on screen. */
export function pending<T>(): Promise<T> {
  return new Promise<T>(() => undefined);
}

export function fakeApi(overrides: Partial<AtlasApi> = {}): AtlasApi {
  return {
    readiness: () => Promise.resolve(READY),
    info: () => Promise.resolve(INFO),
    attempts: () => Promise.resolve(page(ATTEMPTS)),
    scheduledGroups: () => Promise.resolve(page([GROUP], null, 10)),
    reportSummaries: () => Promise.resolve(page([summary()])),
    deliveries: () => Promise.resolve(page([delivery()])),
    ...overrides,
  };
}

export function renderAt(path: string, api: AtlasApi = fakeApi()) {
  return render(
    <ApiProvider api={api}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </ApiProvider>,
  );
}
