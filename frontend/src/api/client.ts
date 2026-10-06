import { ApiError, getJson, postResearchRun, type ActionAnswer } from "./http";
import { ENDPOINTS } from "./paths";
import {
  ACTION_REFUSAL_REASONS,
  ATTEMPT_STATUSES,
  COLLECTION_OUTCOMES,
  ISSUE_KINDS,
  ISSUE_SEVERITIES,
  JOB_TYPES,
  REPORT_KINDS,
  RUN_REQUEST_STATUSES,
  SPLIT_ROLES,
  type ActionRefusalReason,
  type AttemptView,
  type CollectionOutcome,
  type CollectionRunView,
  type IssueKind,
  type IssueSeverity,
  type MarketSeriesView,
  type MarketSummaryView,
  type QualityIssueView,
  type SeriesRef,
  type DeliveryView,
  type InfoResponse,
  type JobAttemptStatus,
  type JobType,
  type Page,
  type ReadinessResponse,
  type ReportKind,
  type ReportSummaryView,
  type ResearchRequestView,
  type ResearchRunSubmission,
  type ScheduledGroupView,
  type SpecificationView,
  type SubmissionResult,
} from "./types";

/**
 * Everything the dashboard can ask the backend. Pages depend on this
 * interface, never on fetch or URLs, so tests substitute a fake.
 *
 * Every method reads, except `submitResearchRun` - the one action (Phase 7
 * step 5C). No read accepts a time, an identifier, a recipient or an evidence
 * value: the only inputs are filters from fixed vocabularies, a page size and
 * a cursor exactly as the backend issued it. The action accepts a
 * specification row's id and version, a fixed-list role and a request key.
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
  marketSummary(signal?: AbortSignal): Promise<MarketSummaryView>;
  marketSeries(query: MarketSeriesQuery, signal?: AbortSignal): Promise<Page<MarketSeriesView>>;
  collectionRuns(
    query: CollectionRunsQuery,
    signal?: AbortSignal,
  ): Promise<Page<CollectionRunView>>;
  qualityIssues(query: QualityIssuesQuery, signal?: AbortSignal): Promise<Page<QualityIssueView>>;
  specifications(query: PageQuery, signal?: AbortSignal): Promise<Page<SpecificationView>>;
  researchRequests(query: PageQuery, signal?: AbortSignal): Promise<Page<ResearchRequestView>>;
  /**
   * POST /actions/research-runs. Never throws for an answer: a definitive
   * refusal and an unreadable outcome are results. Accepted is not succeeded.
   */
  submitResearchRun(submission: ResearchRunSubmission, idempotencyKey: string): Promise<SubmissionResult>;
}

export interface MarketSeriesQuery extends PageQuery {
  configured?: boolean;
}

/**
 * A series filter is always a SeriesRef that came back from market-series:
 * its three strings are sent exactly as received - never trimmed, case-folded
 * or typed by a user.
 */
export interface SeriesScopedQuery extends PageQuery {
  series: SeriesRef;
}

export interface CollectionRunsQuery extends SeriesScopedQuery {
  outcomes?: readonly CollectionOutcome[];
}

export interface QualityIssuesQuery extends SeriesScopedQuery {
  kinds?: readonly IssueKind[];
  severities?: readonly IssueSeverity[];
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

/**
 * The configured filter, only when it is exactly `true` or `false`. Any other
 * runtime value - a string, a number, null, an object - is omitted rather
 * than coerced, like every other fixed-list filter (P7S3C-01).
 */
function configuredParam(value: unknown): "true" | "false" | undefined {
  if (value === true) return "true";
  if (value === false) return "false";
  return undefined;
}

/** The three series strings exactly as the backend returned them. */
function seriesQuery(series: SeriesRef) {
  return { exchange: series.exchange, symbol: series.symbol, timeframe: series.timeframe };
}

// ---- Phase 7 step 5C: specifications, run requests and the action ---------------
// These are read field by field into fresh objects: whatever else a response
// carries - a request key, a fingerprint, a job key, a future field - is never
// held, so it can never be rendered.

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function oneOf<T extends string>(value: unknown, allowed: readonly T[]): value is T {
  return typeof value === "string" && (allowed as readonly string[]).includes(value);
}

function readSpecification(value: unknown): SpecificationView | null {
  if (!isRecord(value)) return null;
  const { specification_id, specification_version, timeframe, symbols, created_at } = value;
  if (
    typeof specification_id !== "string" ||
    !Number.isInteger(specification_version) ||
    typeof timeframe !== "string" ||
    !Array.isArray(symbols) ||
    !symbols.every((symbol) => typeof symbol === "string") ||
    typeof created_at !== "string"
  ) {
    return null;
  }
  return {
    specification_id,
    specification_version: specification_version as number,
    timeframe,
    symbols: [...(symbols as string[])],
    created_at,
  };
}

/** The seven approved fields of a run request, or null when any is missing or wrong. */
export function readResearchRequest(value: unknown): ResearchRequestView | null {
  if (!isRecord(value)) return null;
  const { run_request_id, status, requested_at, specification_id, specification_version, split_role, job_attempt_id } =
    value;
  if (
    typeof run_request_id !== "string" ||
    !oneOf(status, RUN_REQUEST_STATUSES) ||
    typeof requested_at !== "string" ||
    typeof specification_id !== "string" ||
    !Number.isInteger(specification_version) ||
    !oneOf(split_role, SPLIT_ROLES) ||
    !(job_attempt_id === null || typeof job_attempt_id === "string")
  ) {
    return null;
  }
  return {
    run_request_id,
    status,
    requested_at,
    specification_id,
    specification_version: specification_version as number,
    split_role,
    job_attempt_id,
  };
}

/** A page whose every item reads; one unreadable item fails the page rather than showing part of it. */
function readPage<T>(path: string, value: unknown, readItem: (item: unknown) => T | null): Page<T> {
  const page = expectPage<unknown>(path, value);
  const items = page.items.map(readItem);
  if (items.some((item) => item === null)) {
    throw new ApiError("parse", path, `The API answered ${path} with an unexpected shape.`);
  }
  return {
    items: items as T[],
    next_cursor: typeof page.next_cursor === "string" ? page.next_cursor : null,
    limit: page.limit,
  };
}

/** Each refusal's HTTP status (app/api/routes/actions.py). A mismatch is not a refusal. */
const REFUSAL_STATUS: Record<ActionRefusalReason, number> = {
  host_not_allowed: 403,
  origin_not_allowed: 403,
  actions_disabled: 403,
  unsupported_media_type: 415,
  invalid_idempotency_key: 422,
  request_too_large: 413,
  invalid_request: 422,
  unknown_specification: 422,
  specification_not_runnable: 422,
  idempotency_key_reused: 409,
  run_already_pending: 409,
  queue_full: 409,
};

const PUBLIC_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * What an action answer means. 202 is a new request, 200 a replay of the same
 * key and body; a known refusal at its own status is definitive; everything
 * else - no answer, a 5xx, an unreadable body - is uncertain. The refusal's
 * detail text is never kept: the page words each reason itself.
 */
export function interpretActionAnswer(answer: ActionAnswer): SubmissionResult {
  if (!answer.reached) return { outcome: "uncertain", requestId: null };
  const { status, body, requestId } = answer;
  if (status === 200 || status === 202) {
    const request = readResearchRequest(body);
    return request === null
      ? { outcome: "uncertain", requestId }
      : { outcome: "accepted", replayed: status === 200, request };
  }
  if (isRecord(body) && oneOf(body.reason, ACTION_REFUSAL_REASONS) && REFUSAL_STATUS[body.reason] === status) {
    const pending = body.reason === "run_already_pending" ? body.run_request_id : undefined;
    return {
      outcome: "refused",
      reason: body.reason,
      pendingRunRequestId: typeof pending === "string" && PUBLIC_ID.test(pending) ? pending : null,
    };
  }
  return { outcome: "uncertain", requestId };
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
    async marketSummary(signal) {
      const body = await getJson<unknown>(ENDPOINTS.marketSummary, { signal });
      return expectObject<MarketSummaryView>(ENDPOINTS.marketSummary, body);
    },
    async marketSeries(query, signal) {
      const body = await getJson<unknown>(ENDPOINTS.marketSeries, {
        signal,
        query: {
          configured: configuredParam(query.configured),
          limit: boundedLimit(query.limit, LIST_MAX_LIMIT, LIST_DEFAULT_LIMIT),
          cursor: query.cursor,
        },
      });
      return expectPage<MarketSeriesView>(ENDPOINTS.marketSeries, body);
    },
    async collectionRuns(query, signal) {
      const body = await getJson<unknown>(ENDPOINTS.collectionRuns, {
        signal,
        query: {
          ...seriesQuery(query.series),
          outcome: vocabulary(query.outcomes, COLLECTION_OUTCOMES),
          limit: boundedLimit(query.limit, LIST_MAX_LIMIT, LIST_DEFAULT_LIMIT),
          cursor: query.cursor,
        },
      });
      return expectPage<CollectionRunView>(ENDPOINTS.collectionRuns, body);
    },
    async qualityIssues(query, signal) {
      const body = await getJson<unknown>(ENDPOINTS.qualityIssues, {
        signal,
        query: {
          ...seriesQuery(query.series),
          kind: vocabulary(query.kinds, ISSUE_KINDS),
          severity: vocabulary(query.severities, ISSUE_SEVERITIES),
          limit: boundedLimit(query.limit, LIST_MAX_LIMIT, LIST_DEFAULT_LIMIT),
          cursor: query.cursor,
        },
      });
      return expectPage<QualityIssueView>(ENDPOINTS.qualityIssues, body);
    },
    async deliveries(query, signal) {
      const body = await getJson<unknown>(ENDPOINTS.deliveries, {
        signal,
        query: { limit: boundedLimit(query.limit, LIST_MAX_LIMIT, LIST_DEFAULT_LIMIT), cursor: query.cursor },
      });
      return expectPage<DeliveryView>(ENDPOINTS.deliveries, body);
    },
    async specifications(query, signal) {
      const body = await getJson<unknown>(ENDPOINTS.specifications, {
        signal,
        query: { limit: boundedLimit(query.limit, LIST_MAX_LIMIT, LIST_DEFAULT_LIMIT), cursor: query.cursor },
      });
      return readPage(ENDPOINTS.specifications, body, readSpecification);
    },
    async researchRequests(query, signal) {
      const body = await getJson<unknown>(ENDPOINTS.researchRequests, {
        signal,
        query: { limit: boundedLimit(query.limit, LIST_MAX_LIMIT, LIST_DEFAULT_LIMIT), cursor: query.cursor },
      });
      return readPage(ENDPOINTS.researchRequests, body, readResearchRequest);
    },
    async submitResearchRun(submission, idempotencyKey) {
      return interpretActionAnswer(await postResearchRun(submission, idempotencyKey));
    },
  };
}
