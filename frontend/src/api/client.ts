import { ApiError, getJson } from "./http";
import { ENDPOINTS } from "./paths";
import {
  ATTEMPT_STATUSES,
  JOB_TYPES,
  REPORT_KINDS,
  type AttemptView,
  type DeliveryView,
  type InfoResponse,
  type JobAttemptStatus,
  type JobType,
  type Page,
  type ReadinessResponse,
  type ReportKind,
  type ReportSummaryView,
  type ScheduledGroupView,
} from "./types";

/**
 * Everything the dashboard can ask the backend. Pages depend on this
 * interface, never on fetch or URLs, so tests substitute a fake.
 *
 * Every method reads. None accepts a time, an identifier, a recipient or an
 * evidence value: the only inputs are filters from fixed vocabularies, a page
 * size and a cursor exactly as the backend issued it.
 */
export interface AtlasApi {
  readiness(signal?: AbortSignal): Promise<ReadinessResponse>;
  info(signal?: AbortSignal): Promise<InfoResponse>;
  attempts(query: AttemptsQuery, signal?: AbortSignal): Promise<Page<AttemptView>>;
  scheduledGroups(query: PageQuery, signal?: AbortSignal): Promise<Page<ScheduledGroupView>>;
  reportSummaries(
    query: ReportSummariesQuery,
    signal?: AbortSignal,
  ): Promise<Page<ReportSummaryView>>;
  deliveries(query: PageQuery, signal?: AbortSignal): Promise<Page<DeliveryView>>;
}

export interface PageQuery {
  limit?: number;
  /** A `next_cursor` from the previous page, unchanged. */
  cursor?: string;
}

export interface AttemptsQuery extends PageQuery {
  jobTypes?: readonly JobType[];
  statuses?: readonly JobAttemptStatus[];
}

export interface ReportSummariesQuery extends PageQuery {
  reportKinds?: readonly ReportKind[];
}

/** The backend's page-size bounds and defaults (app/database/operations_read.py). */
export const LIST_MAX_LIMIT = 200;
export const LIST_DEFAULT_LIMIT = 50;
export const GROUPS_MAX_LIMIT = 50;
export const GROUPS_DEFAULT_LIMIT = 10;

function expectObject<T>(path: string, value: unknown): T {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    throw new ApiError("parse", path, `The API answered ${path} with an unexpected shape.`);
  }
  return value as T;
}

function expectPage<T>(path: string, value: unknown): Page<T> {
  const page = expectObject<Page<T>>(path, value);
  if (!Array.isArray(page.items)) {
    throw new ApiError("parse", path, `The API answered ${path} with an unexpected shape.`);
  }
  return page;
}

/**
 * The page size to send, or undefined to send none.
 *
 * A finite value is truncated and clamped into 1..maximum. A non-finite one
 * (NaN, +/-Infinity) is replaced by the endpoint's declared default page size
 * - the same default the backend applies when no limit is sent - so a valid
 * integer always goes on the wire and `limit=NaN` or `limit=Infinity` never
 * does (P7S2C-02).
 */
export function boundedLimit(
  limit: number | undefined,
  maximum: number,
  fallback: number,
): number | undefined {
  if (limit === undefined) return undefined;
  if (!Number.isFinite(limit)) return fallback;
  return Math.min(Math.max(1, Math.trunc(limit)), maximum);
}

/** Only values from the fixed vocabularies reach the query string. */
function vocabulary<T extends string>(values: readonly T[] | undefined, allowed: readonly string[]) {
  return values?.filter((value) => allowed.includes(value));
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
    async attempts(query, signal) {
      const body = await getJson<unknown>(ENDPOINTS.attempts, {
        signal,
        query: {
          job_type: vocabulary(query.jobTypes, JOB_TYPES),
          status: vocabulary(query.statuses, ATTEMPT_STATUSES),
          limit: boundedLimit(query.limit, LIST_MAX_LIMIT, LIST_DEFAULT_LIMIT),
          cursor: query.cursor,
        },
      });
      return expectPage<AttemptView>(ENDPOINTS.attempts, body);
    },
    async scheduledGroups(query, signal) {
      const body = await getJson<unknown>(ENDPOINTS.scheduledGroups, {
        signal,
        query: { limit: boundedLimit(query.limit, GROUPS_MAX_LIMIT, GROUPS_DEFAULT_LIMIT), cursor: query.cursor },
      });
      return expectPage<ScheduledGroupView>(ENDPOINTS.scheduledGroups, body);
    },
    async reportSummaries(query, signal) {
      const body = await getJson<unknown>(ENDPOINTS.reportSummaries, {
        signal,
        query: {
          report_kind: vocabulary(query.reportKinds, REPORT_KINDS),
          limit: boundedLimit(query.limit, LIST_MAX_LIMIT, LIST_DEFAULT_LIMIT),
          cursor: query.cursor,
        },
      });
      return expectPage<ReportSummaryView>(ENDPOINTS.reportSummaries, body);
    },
    async deliveries(query, signal) {
      const body = await getJson<unknown>(ENDPOINTS.deliveries, {
        signal,
        query: { limit: boundedLimit(query.limit, LIST_MAX_LIMIT, LIST_DEFAULT_LIMIT), cursor: query.cursor },
      });
      return expectPage<DeliveryView>(ENDPOINTS.deliveries, body);
    },
  };
}
