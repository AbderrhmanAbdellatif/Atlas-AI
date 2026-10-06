import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { App } from "../App";
import type { AtlasApi } from "../api/client";
import { ApiProvider } from "../api/context";
import type {
  AttemptView,
  CollectionRunView,
  MarketSeriesView,
  MarketSummaryView,
  QualityIssueView,
  DeliveryView,
  InfoResponse,
  Page,
  ReadinessResponse,
  ReportSummaryView,
  ResearchRequestView,
  ScheduledGroupView,
  SpecificationView,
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
  config: {
    exchange_id: "binance",
    market_symbols: ["BTC/USDT", "ETH/USDT"],
    market_timeframes: ["1h", "4h"],
    collection_interval_seconds: 900,
    scheduler_enabled: true,
    scheduler_timezone: "UTC",
    scheduler_collection_enabled: true,
    scheduler_pipeline_interval_seconds: 3600,
    scheduler_reconciliation_interval_seconds: null,
    scheduler_misfire_grace_seconds: 60,
    max_test_consultations_per_specification: 1,
    atlas_allow_new_test_consultation: false,
  },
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
    trigger: "scheduled",
    run_request_id: null,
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

// ---- Step 3C market data ------------------------------------------------

/**
 * Values that must never reach the screen. The backend does not send them;
 * these fixtures add them anyway, as a hostile or future backend might, to
 * prove the UI renders only the fields it declares.
 */
export const HIDDEN = {
  metadata_snapshot: { raw: "SENTINEL-METADATA-SNAPSHOT", url: "https://user:SENTINEL-PASS@x.io" },
  detail: "SENTINEL-ISSUE-DETAIL",
  context: { note: "SENTINEL-ISSUE-CONTEXT" },
  id: 975318642,
  collection_run_id: 864209753,
  market_id: 531975,
  open: "98765.4321",
  close: "98765.4321",
  volume: "13579.2468",
  api_key: "SENTINEL-API-KEY",
  raw_response: "SENTINEL-RAW-EXCHANGE-RESPONSE",
  status: "succeeded",
  tracked: true,
  healthy: true,
  resolved: false,
} as const;
export const HIDDEN_TEXT = [
  "SENTINEL", "975318642", "864209753", "531975", "98765.4321", "13579.2468", "user:", "https://",
];

function withHidden<T>(value: T): T {
  return { ...value, ...HIDDEN } as T;
}

export const MARKET_SUMMARY: MarketSummaryView = withHidden({
  configured_series: 2,
  series_with_candles: 1,
  series_with_collection_runs: 3,
  persisted_markets: 4,
  latest_collection_outcomes: { succeeded: 1, partial: 1, failed: 0, unfinished: 1 },
  configuration_source: "api_settings",
});

export function seriesRow(overrides: Partial<MarketSeriesView> = {}): MarketSeriesView {
  return withHidden({
    series: { exchange: "binance", symbol: "BTC/USDT", timeframe: "1h" },
    configured: true,
    market: withHidden({
      base: "BTC",
      quote: "USDT",
      market_type: "spot",
      active_on_exchange: true,
      retrieved_at: "2026-09-01T00:00:00Z",
    }),
    candles: { count: 4, oldest_open_time: "2026-09-01T00:00:00Z", newest_open_time: "2026-09-01T09:00:00Z" },
    latest_collection: withHidden({
      outcome: "unfinished" as const,
      started_at: "2026-09-02T00:00:00Z",
      finished_at: null,
      candles_fetched: 10,
      candles_stored: 9,
      duplicates_skipped: 1,
      pages_fetched: 2,
      error_code: null,
    }),
    latest_recorded_issue: withHidden({
      kind: "missing_interval",
      severity: "warning" as const,
      detected_at: "2026-09-01T00:00:00Z",
      open_time: "2026-08-31T23:00:00Z",
    }),
    ...overrides,
  });
}

/** A series nobody configured, with no stored market, candles, run or issue. */
export const BARE_ROW: MarketSeriesView = seriesRow({
  series: { exchange: " binance", symbol: "eth/usdt", timeframe: "1M" },
  configured: false,
  market: null,
  candles: { count: 0, oldest_open_time: null, newest_open_time: null },
  latest_collection: null,
  latest_recorded_issue: null,
});

export function runRow(overrides: Partial<CollectionRunView> = {}): CollectionRunView {
  return withHidden({
    series: { exchange: "binance", symbol: "BTC/USDT", timeframe: "1h" },
    outcome: "failed" as const,
    started_at: "2026-09-02T00:00:00Z",
    finished_at: "2026-09-02T00:00:30Z",
    requested_since: "2026-09-01T00:00:00Z",
    candles_fetched: 0,
    candles_stored: 0,
    duplicates_skipped: 0,
    pages_fetched: 1,
    error_code: "market_data_unavailable",
    source: "ccxt",
    ...overrides,
  });
}

export function issueRow(overrides: Partial<QualityIssueView> = {}): QualityIssueView {
  return withHidden({
    series: { exchange: "binance", symbol: "BTC/USDT", timeframe: "1h" },
    kind: "out_of_order",
    severity: "rejected" as const,
    detected_at: "2026-09-02T00:00:00Z",
    open_time: null,
    collection_started_at: "2026-09-02T00:00:00Z",
    ...overrides,
  });
}

// ---- Step 5C run research ---------------------------------------------------

export function specification(overrides: Partial<SpecificationView> = {}): SpecificationView {
  return {
    specification_id: "spec-uuid-0001",
    specification_version: 1,
    timeframe: "1h",
    symbols: ["BTC/USDT", "ETH/USDT"],
    created_at: "2026-09-20T08:00:00Z",
    ...overrides,
  };
}

export const SPECIFICATIONS: SpecificationView[] = [
  specification({ specification_id: "spec-uuid-0002", specification_version: 3, timeframe: "4h", symbols: ["SOL/USDT"] }),
  specification(),
];

export function researchRequest(overrides: Partial<ResearchRequestView> = {}): ResearchRequestView {
  return {
    run_request_id: "6f1c2d3e-4a5b-4c6d-8e7f-0a1b2c3d4e5f",
    status: "queued",
    requested_at: "2026-10-05T09:00:00Z",
    specification_id: "spec-uuid-0001",
    specification_version: 1,
    split_role: "development",
    job_attempt_id: null,
    ...overrides,
  };
}

export const RESEARCH_REQUESTS: ResearchRequestView[] = [
  researchRequest(),
  researchRequest({
    run_request_id: "0b9a8c7d-6e5f-4a3b-9c2d-1e0f9a8b7c6d",
    status: "succeeded",
    requested_at: "2026-10-04T09:00:00Z",
    split_role: "validation",
    job_attempt_id: "a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d",
  }),
];

/**
 * Step 5C: values a hostile or future backend might add to a specification,
 * a run request, the action's answer or a refusal. None may be held or shown.
 */
export const SENTINEL_FIELDS = {
  idempotency_key: "SENTINEL-IDEMPOTENCY-KEY-0001",
  request_fingerprint: "SENTINEL-FINGERPRINT",
  logical_job_key: "SENTINEL-LOGICAL-JOB-KEY",
  correlation_id: "SENTINEL-CORRELATION-ID",
  config_identity: "SENTINEL-CONFIG-IDENTITY",
  id: 97531864,
  detail: "SENTINEL-DETAIL",
  traceback: "Traceback (most recent call last): SENTINEL-TRACEBACK",
  database_url: "postgresql://atlas:SENTINEL-DB-PASSWORD@db.internal:5432/atlas",
  token: "SENTINEL-TOKEN",
  recipient: "SENTINEL-RECIPIENT",
  credential_url: "https://user:SENTINEL-CREDENTIAL@example.invalid/",
  arbitrary_future_setting: "SENTINEL-FUTURE-SETTING",
} as const;

/** Fragments of SENTINEL_FIELDS that must never appear in text, HTML or attributes. */
export const SENTINEL_TEXT = ["SENTINEL", "97531864", "postgresql://", "https://", "Traceback"];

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
    marketSummary: () => Promise.resolve(MARKET_SUMMARY),
    marketSeries: () => Promise.resolve(page([seriesRow(), BARE_ROW])),
    collectionRuns: () => Promise.resolve(page([runRow(), runRow({ outcome: "unfinished", finished_at: null, error_code: null })])),
    qualityIssues: () => Promise.resolve(page([issueRow()])),
    specifications: () => Promise.resolve(page(SPECIFICATIONS)),
    researchRequests: () => Promise.resolve(page(RESEARCH_REQUESTS)),
    submitResearchRun: (submission) =>
      Promise.resolve({
        outcome: "accepted",
        replayed: false,
        request: researchRequest({ ...submission, requested_at: "2026-10-05T10:00:00Z" }),
      }),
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
