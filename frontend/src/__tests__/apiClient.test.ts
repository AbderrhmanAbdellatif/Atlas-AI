import { describe, expect, it, vi } from "vitest";
import { createHttpApi, REPORTS_MAX_LIMIT } from "../api/client";
import { ApiError, assertApiPath, getJson } from "../api/http";
import { READY } from "../test/fakeApi";

function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...headers },
  });
}

function stubFetch(response: Response | Error) {
  const fetchMock = vi.fn((..._args: unknown[]) =>
    response instanceof Error ? Promise.reject(response) : Promise.resolve(response),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("API client boundary", () => {
  it("issues only same-origin GET requests with no body", async () => {
    const fetchMock = stubFetch(jsonResponse(READY));
    await createHttpApi().readiness();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/health/ready");
    expect(init.method).toBe("GET");
    expect(init.body).toBeUndefined();
    expect(init.credentials).toBe("same-origin");
    expect(init.headers).toEqual({ Accept: "application/json" });
  });

  it.each([
    "https://example.com/health",
    "//example.com/health",
    "/health/../admin",
    "/scheduler/jobs",
    "/healthz",
    "health",
  ])("refuses %s before touching the network", async (path) => {
    const fetchMock = stubFetch(jsonResponse({}));
    expect(() => assertApiPath(path)).toThrow(ApiError);
    await expect(getJson(path)).rejects.toMatchObject({ kind: "refused" });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("accepts the 503 body of a degraded readiness probe", async () => {
    const degraded = { ...READY, status: "degraded" };
    stubFetch(jsonResponse(degraded, 503));
    await expect(createHttpApi().readiness()).resolves.toEqual(degraded);
  });

  it("does not accept 503 from any other endpoint", async () => {
    stubFetch(jsonResponse({ detail: "x" }, 503));
    await expect(createHttpApi().info()).rejects.toMatchObject({ kind: "http", status: 503 });
  });

  it("reports an HTTP error with the backend's request id", async () => {
    stubFetch(jsonResponse({ detail: "Internal server error" }, 500, { "x-request-id": "req-7" }));
    await expect(createHttpApi().reports(10)).rejects.toMatchObject({
      kind: "http",
      status: 500,
      requestId: "req-7",
      path: "/research/reports",
    });
  });

  it("points at the API process when a proxy answers 502", async () => {
    stubFetch(new Response("", { status: 502 }));
    await expect(createHttpApi().info()).rejects.toThrow("Check that the API is running.");
  });

  it("reports an unreachable API as a network error", async () => {
    stubFetch(new TypeError("Failed to fetch"));
    await expect(createHttpApi().info()).rejects.toMatchObject({ kind: "network" });
  });

  it("reports a non-JSON body as a parse error", async () => {
    stubFetch(new Response("<html>proxy error</html>", { status: 200 }));
    await expect(createHttpApi().info()).rejects.toMatchObject({ kind: "parse" });
  });

  it("rejects a response of the wrong shape", async () => {
    stubFetch(jsonResponse({ not: "a list" }));
    await expect(createHttpApi().reports(10)).rejects.toMatchObject({ kind: "parse" });
  });

  it("keeps the reports limit inside the backend's bounds", async () => {
    const fetchMock = vi.fn((..._args: unknown[]) => Promise.resolve(jsonResponse([])));
    vi.stubGlobal("fetch", fetchMock);
    const api = createHttpApi();
    await api.reports(10_000);
    await api.reports(0);
    const urls = fetchMock.mock.calls.map((call) => call[0]);
    expect(urls).toEqual([`/research/reports?limit=${REPORTS_MAX_LIMIT}`, "/research/reports?limit=1"]);
  });

  it("exposes read methods only", () => {
    expect(Object.keys(createHttpApi()).sort()).toEqual(["info", "readiness", "reports"]);
  });
});
