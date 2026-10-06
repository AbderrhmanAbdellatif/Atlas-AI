/**
 * The backend path prefixes the dashboard may read from with GET.
 *
 * The HTTP client refuses a GET to any other path. Frontend routes must never
 * start with one of these (or with ACTION_PREFIX), or a browser navigation
 * would be proxied to the API.
 */
export const READ_PREFIXES = ["/health", "/info", "/research", "/operations"] as const;

/**
 * The action prefix. Exactly one request is ever sent under it - the POST in
 * src/api/http.ts to RESEARCH_RUN_ACTION. Nothing reads from it.
 */
export const ACTION_PREFIX = "/actions";

/** Every prefix the Vite dev proxy forwards to the loopback API. */
export const API_PREFIXES = [...READ_PREFIXES, ACTION_PREFIX] as const;

/** The read-only endpoints the dashboard uses. Each exists in app/api/routes. */
export const ENDPOINTS = {
  readiness: "/health/ready",
  info: "/info",
  attempts: "/operations/attempts",
  scheduledGroups: "/operations/scheduled-groups",
  deliveries: "/operations/deliveries",
  reportSummaries: "/research/report-summaries",
  // Phase 7 step 3B: Assets and Market Data.
  marketSummary: "/operations/market-summary",
  marketSeries: "/operations/market-series",
  collectionRuns: "/operations/collection-runs",
  qualityIssues: "/operations/quality-issues",
  // Phase 7 step 5C: Run Research.
  specifications: "/research/specifications",
  researchRequests: "/operations/research-requests",
} as const;

/** Phase 7 step 5C: the dashboard's one mutation, POST only (app/api/routes/actions.py). */
export const RESEARCH_RUN_ACTION = "/actions/research-runs";
