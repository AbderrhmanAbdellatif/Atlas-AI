/**
 * The backend path prefixes the dashboard may read from.
 *
 * Shared by the HTTP client (which refuses any other path) and the Vite dev
 * proxy (which forwards exactly these to the API). Frontend routes must never
 * start with one of them, or a browser navigation would be proxied to the API.
 */
export const API_PREFIXES = ["/health", "/info", "/research"] as const;

/** The read-only endpoints this step uses. Each exists in app/api/routes. */
export const ENDPOINTS = {
  readiness: "/health/ready",
  info: "/info",
  reports: "/research/reports",
} as const;
