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

export class ApiError extends Error {
  readonly kind: ApiErrorKind;
  readonly path: string;
  readonly status: number | null;
  readonly requestId: string | null;

  constructor(
    kind: ApiErrorKind,
    path: string,
    message: string,
    status: number | null = null,
    requestId: string | null = null,
  ) {
    super(message);
    this.name = "ApiError";
    this.kind = kind;
    this.path = path;
    this.status = status;
    this.requestId = requestId;
  }
}

export interface GetOptions {
  signal?: AbortSignal;
  query?: Record<string, string | number | undefined>;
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

export async function getJson<T>(path: string, options: GetOptions = {}): Promise<T> {
  assertApiPath(path);
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(options.query ?? {})) {
    if (value !== undefined) search.set(key, String(value));
  }
  const url = search.size > 0 ? `${path}?${search.toString()}` : path;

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
