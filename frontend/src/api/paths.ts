/**
 * The backend path prefixes the dashboard may read from.
 *
 * Shared by the HTTP client (which refuses any other path) and the Vite dev
 * proxy (which forwards exactly these to the API). Frontend routes must never
 * start with one of them, or a browser navigation would be proxied to the API.
 */
export const API_PREFIXES = ["/health", "/info", "/research", "/operations"] as const;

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
} as const;
