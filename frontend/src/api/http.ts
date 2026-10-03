import { API_PREFIXES } from "./paths";

/**
 * The only module in the dashboard that touches the network.
 *
 * It can issue GET requests and nothing else: there is no method parameter,
 * no request body and no way to send a header beyond Accept. A path must be
 * relative to the dashboard's own origin and sit under one of the approved
 * backend prefixes, so a component cannot point the client anywhere else.
 */

export type ApiErrorKind = "http" | "network" | "parse" | "refused";

/** The Step 2B refusal codes (`{"reason": ..., "detail": ...}` with HTTP 422). */
export type RefusalReason = "invalid_limit" | "invalid_cursor" | "invalid_filter";
const REFUSAL_REASONS: readonly string[] = ["invalid_limit", "invalid_cursor", "invalid_filter"];
const MAX_DETAIL_LENGTH = 200;

export class ApiError extends Error {
  readonly kind: ApiErrorKind;
  readonly path: string;
  readonly status: number | null;
  readonly requestId: string | null;
  /** Set only when the backend answered with the approved refusal body. */
  readonly reason: RefusalReason | null;

  constructor(
    kind: ApiErrorKind,
    path: string,
    message: string,
    status: number | null = null,
    requestId: string | null = null,
    reason: RefusalReason | null = null,
  ) {
    super(message);
    this.name = "ApiError";
    this.kind = kind;
    this.path = path;
    this.status = status;
    this.requestId = requestId;
    this.reason = reason;
  }
}

export type QueryValue = string | number | readonly string[] | undefined;

export interface GetOptions {
  signal?: AbortSignal;
  /** Array values are sent as repeated parameters (`status=A&status=B`). */
  query?: Record<string, QueryValue>;
  /** Non-2xx statuses whose JSON body is still a valid answer (503 readiness). */
  acceptStatuses?: readonly number[];
}

export function assertApiPath(path: string): void {
  const allowed =
    path.startsWith("/") &&
    !path.startsWith("//") &&
    !path.includes("..") &&
    API_PREFIXES.some((prefix) => path === prefix || path.startsWith(`${prefix}/`));
  if (!allowed) {
    throw new ApiError("refused", path, `Refused to request ${path}: not an approved API path.`);
  }
}

function buildUrl(path: string, query: Record<string, QueryValue> | undefined): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value === undefined) continue;
    if (typeof value === "string" || typeof value === "number") {
      search.append(key, String(value));
    } else {
      for (const item of value) search.append(key, item);
    }
  }
  return search.size > 0 ? `${path}?${search.toString()}` : path;
}

/**
 * The approved refusal body, exactly: two string fields and a known reason.
 * Anything else - a FastAPI validation list, an HTML proxy page, a 500 body -
 * is not shown, so no backend internals can reach the screen.
 */
function readRefusal(body: unknown): { reason: RefusalReason; detail: string } | null {
  if (body === null || typeof body !== "object" || Array.isArray(body)) return null;
  const record = body as Record<string, unknown>;
  const keys = Object.keys(record).sort();
  if (keys.length !== 2 || keys[0] !== "detail" || keys[1] !== "reason") return null;
  const { reason, detail } = record;
  if (typeof reason !== "string" || !REFUSAL_REASONS.includes(reason)) return null;
  if (typeof detail !== "string") return null;
  return { reason: reason as RefusalReason, detail: detail.slice(0, MAX_DETAIL_LENGTH) };
}

export async function getJson<T>(path: string, options: GetOptions = {}): Promise<T> {
  assertApiPath(path);
  const url = buildUrl(path, options.query);

  let response: Response;
  try {
    response = await fetch(url, {
      method: "GET",
      headers: { Accept: "application/json" },
      credentials: "same-origin",
      signal: options.signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError("network", path, `Could not reach the API at ${path}.`);
  }

  const requestId = response.headers.get("x-request-id");
  const accepted = response.ok || (options.acceptStatuses ?? []).includes(response.status);
  if (!accepted) {
    if (response.status === 422) {
      const refusal = readRefusal(await response.json().catch(() => null));
      if (refusal !== null) {
        throw new ApiError(
          "http",
          path,
          `The API refused the request (${refusal.reason}): ${refusal.detail}`,
          422,
          requestId,
          refusal.reason,
        );
      }
    }
    // 502/504 come from a proxy in front of the API, not from the API itself.
    const hint = response.status === 502 || response.status === 504 ? " Check that the API is running." : "";
    throw new ApiError(
      "http",
      path,
      `The API answered ${response.status} for ${path}.${hint}`,
      response.status,
      requestId,
    );
  }

  try {
    return (await response.json()) as T;
  } catch {
    throw new ApiError(
      "parse",
      path,
      `The API answered ${path} with a body that is not JSON.`,
      response.status,
      requestId,
    );
  }
}
