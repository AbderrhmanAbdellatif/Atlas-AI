import { ApiError, getJson } from "./http";
import { ENDPOINTS } from "./paths";
import type { InfoResponse, ReadinessResponse, ReportView } from "./types";

/**
 * Everything the dashboard can ask the backend. Pages depend on this
 * interface, never on fetch or URLs, so tests substitute a fake and a later
 * step adds an action only by adding a method here.
 *
 * Every method reads. None accepts an identifier, a time or an evidence value
 * that the backend would otherwise derive itself.
 */
export interface AtlasApi {
  readiness(signal?: AbortSignal): Promise<ReadinessResponse>;
  info(signal?: AbortSignal): Promise<InfoResponse>;
  /** The backend returns reports oldest first; see the Step 2 gap list. */
  reports(limit: number, signal?: AbortSignal): Promise<ReportView[]>;
}

/** Matches MAX_LIMIT in app/api/routes/research.py. */
export const REPORTS_MAX_LIMIT = 500;

function expectObject<T>(path: string, value: unknown): T {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    throw new ApiError("parse", path, `The API answered ${path} with an unexpected shape.`);
  }
  return value as T;
}

function expectArray<T>(path: string, value: unknown): T[] {
  if (!Array.isArray(value)) {
    throw new ApiError("parse", path, `The API answered ${path} with an unexpected shape.`);
  }
  return value as T[];
}

export function createHttpApi(): AtlasApi {
  return {
    async readiness(signal) {
      // A degraded backend answers 503 with the same body; that is a reading,
      // not a failure to read.
      const body = await getJson<unknown>(ENDPOINTS.readiness, {
        signal,
        acceptStatuses: [503],
      });
      return expectObject<ReadinessResponse>(ENDPOINTS.readiness, body);
    },
    async info(signal) {
      const body = await getJson<unknown>(ENDPOINTS.info, { signal });
      return expectObject<InfoResponse>(ENDPOINTS.info, body);
    },
    async reports(limit, signal) {
      const bounded = Math.min(Math.max(1, Math.trunc(limit)), REPORTS_MAX_LIMIT);
      const body = await getJson<unknown>(ENDPOINTS.reports, {
        signal,
        query: { limit: bounded },
      });
      return expectArray<ReportView>(ENDPOINTS.reports, body);
    },
  };
}
