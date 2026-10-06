import { describe, expect, it, vi } from "vitest";
import {
  createHttpApi,
  GROUPS_DEFAULT_LIMIT,
  GROUPS_MAX_LIMIT,
  LIST_DEFAULT_LIMIT,
  LIST_MAX_LIMIT,
} from "../api/client";
import { ApiError, assertApiPath, getJson } from "../api/http";
import type { JobType, ReportKind } from "../api/types";
import { page, READY } from "../test/fakeApi";

function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...headers },
  });
}

/** A fresh response per call, recording every request made. */
function stubFetch(make: () => Response | Error) {
  const fetchMock = vi.fn((..._args: unknown[]) => {
    const response = make();
    return response instanceof Error ? Promise.reject(response) : Promise.resolve(response);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function urls(fetchMock: ReturnType<typeof stubFetch>): string[] {
  return fetchMock.mock.calls.map((call) => String(call[0]));
}

describe("API client boundary", () => {
  it("issues only same-origin GET requests with no body", async () => {
    const fetchMock = stubFetch(() => jsonResponse(page([])));
    const api = createHttpApi();
    await api.readiness().catch(() => undefined);
    await api.attempts({});
    await api.scheduledGroups({});
    await api.reportSummaries({});
    await api.deliveries({});

    expect(fetchMock).toHaveBeenCalledTimes(5);
    for (const call of fetchMock.mock.calls) {
      const init = call[1] as RequestInit;
      expect(init.method).toBe("GET");
      expect(init.body).toBeUndefined();
      expect(init.credentials).toBe("same-origin");
      expect(init.headers).toEqual({ Accept: "application/json" });
    }
  });

  it("exposes read methods plus exactly one action", () => {
    expect(Object.keys(createHttpApi()).sort()).toEqual([
      "attempts",
      "collectionRuns",
      "deliveries",
      "info",
      "marketSeries",
      "marketSummary",
      "qualityIssues",
      "readiness",
      "reportSummaries",
      "researchRequests",
      "scheduledGroups",
      "specifications",
      "submitResearchRun",
    ]);
  });

  it.each([
    "https://example.com/health",
    "//example.com/health",
    "/health/../admin",
    "/scheduler/jobs",
    "/operationsx",
    "/healthz",
    "health",
  ])("refuses %s before touching the network", async (path) => {
    const fetchMock = stubFetch(() => jsonResponse({}));
    expect(() => assertApiPath(path)).toThrow(ApiError);
    await expect(getJson(path)).rejects.toMatchObject({ kind: "refused" });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("accepts the 503 body of a degraded readiness probe", async () => {
    const degraded = { ...READY, status: "degraded" };
    stubFetch(() => jsonResponse(degraded, 503));
    await expect(createHttpApi().readiness()).resolves.toEqual(degraded);
  });
});

describe("operations reads", () => {
  it("asks for attempts with repeated vocabulary filters", async () => {
    const fetchMock = stubFetch(() => jsonResponse(page([])));
    await createHttpApi().attempts({
      jobTypes: ["run_research", "build_report"],
      statuses: ["FAILED", "SKIPPED"],
      limit: 8,
    });
    expect(urls(fetchMock)).toEqual([
      "/operations/attempts?job_type=run_research&job_type=build_report&status=FAILED&status=SKIPPED&limit=8",
    ]);
  });

  it("drops any value outside the fixed vocabularies", async () => {
    const fetchMock = stubFetch(() => jsonResponse(page([])));
    await createHttpApi().attempts({
      jobTypes: ["run_research", "drop_tables" as JobType],
      statuses: ["FAILED", "PENDING" as "FAILED"],
    });
    await createHttpApi().reportSummaries({
      reportKinds: ["suitability", "payload" as ReportKind],
    });
    expect(urls(fetchMock)).toEqual([
      "/operations/attempts?job_type=run_research&status=FAILED",
      "/research/report-summaries?report_kind=suitability",
    ]);
  });

  it("keeps page sizes inside the backend's bounds", async () => {
    const fetchMock = stubFetch(() => jsonResponse(page([])));
    const api = createHttpApi();
    await api.attempts({ limit: 10_000 });
    await api.scheduledGroups({ limit: 10_000 });
    await api.deliveries({ limit: 0 });
    expect(urls(fetchMock)).toEqual([
      `/operations/attempts?limit=${LIST_MAX_LIMIT}`,
      `/operations/scheduled-groups?limit=${GROUPS_MAX_LIMIT}`,
      "/operations/deliveries?limit=1",
    ]);
  });

  it("passes a cursor back exactly as the backend issued it", async () => {
    const fetchMock = stubFetch(() => jsonResponse(page([])));
    const issued = "eyJ2IjoxLCJlIjoiYXR0ZW1wdHMiLCJrIjpbN119-_x";
    await createHttpApi().attempts({ cursor: issued });
    await createHttpApi().reportSummaries({ cursor: issued });
    for (const url of urls(fetchMock)) {
      expect(new URL(url, "http://local").searchParams.get("cursor")).toBe(issued);
    }
  });

  it("sends no report, recipient or time parameter to the deliveries read", async () => {
    const fetchMock = stubFetch(() => jsonResponse(page([])));
    await createHttpApi().deliveries({ limit: 5, cursor: "abc" });
    const params = [...new URL(urls(fetchMock)[0] ?? "", "http://local").searchParams.keys()];
    expect(params.sort()).toEqual(["cursor", "limit"]);
  });

  it("rejects a list answer without items", async () => {
    stubFetch(() => jsonResponse({ rows: [] }));
    await expect(createHttpApi().attempts({})).rejects.toMatchObject({ kind: "parse" });
  });
});

describe("P7S2C-02: page sizes on the wire", () => {
  const methods = ["attempts", "scheduledGroups", "reportSummaries", "deliveries"] as const;
  const declaredDefault = {
    attempts: LIST_DEFAULT_LIMIT,
    scheduledGroups: GROUPS_DEFAULT_LIMIT,
    reportSummaries: LIST_DEFAULT_LIMIT,
    deliveries: LIST_DEFAULT_LIMIT,
  } as const;

  it.each(methods.flatMap((method) => [Number.NaN, Infinity, -Infinity].map((limit) => [method, limit] as const)))(
    "%s never sends a non-finite limit (%s): it sends the declared default",
    async (method, limit) => {
      const fetchMock = stubFetch(() => jsonResponse(page([])));
      await createHttpApi()[method]({ limit });
      const sent = new URL(urls(fetchMock)[0] ?? "", "http://local").searchParams.get("limit");
      expect(sent).toBe(String(declaredDefault[method]));
      expect(urls(fetchMock)[0]).not.toMatch(/NaN|Infinity/);
    },
  );

  it.each([
    [0, "1"],
    [-1, "1"],
    [1.5, "1"],
    [201, String(LIST_MAX_LIMIT)],
  ])("keeps finite limits clamped as before (%s -> %s)", async (limit, expected) => {
    const fetchMock = stubFetch(() => jsonResponse(page([])));
    await createHttpApi().attempts({ limit });
    expect(new URL(urls(fetchMock)[0] ?? "", "http://local").searchParams.get("limit")).toBe(expected);
  });

  it("sends no limit when none is asked for", async () => {
    const fetchMock = stubFetch(() => jsonResponse(page([])));
    await createHttpApi().attempts({});
    expect(new URL(urls(fetchMock)[0] ?? "", "http://local").searchParams.has("limit")).toBe(false);
  });
});

describe("Step 3C market-data reads", () => {
  const backendSeries = { exchange: " binance", symbol: "Eth/usdt ", timeframe: "1M" };

  function params(url: string): [string, string][] {
    return [...new URL(url, "http://local").searchParams.entries()];
  }

  it("reads the market summary with no parameters", async () => {
    const fetchMock = stubFetch(() => jsonResponse({ configured_series: 0 }));
    await createHttpApi().marketSummary();
    expect(urls(fetchMock)).toEqual(["/operations/market-summary"]);
  });

  it("asks for market series with only the configured filter and paging", async () => {
    const fetchMock = stubFetch(() => jsonResponse(page([])));
    const api = createHttpApi();
    await api.marketSeries({});
    await api.marketSeries({ configured: true, limit: 25, cursor: "opaque_cursor-1" });
    await api.marketSeries({ configured: false });
    expect(urls(fetchMock)).toEqual([
      "/operations/market-series",
      "/operations/market-series?configured=true&limit=25&cursor=opaque_cursor-1",
      "/operations/market-series?configured=false",
    ]);
  });

  it.each([
    ["true", true, "true"],
    ["false", false, "false"],
  ])("P7S3C-01: sends configured=%s only for the boolean itself", async (_name, value, expected) => {
    const fetchMock = stubFetch(() => jsonResponse(page([])));
    await createHttpApi().marketSeries({ configured: value });
    expect(params(urls(fetchMock)[0] ?? "")).toEqual([["configured", expected]]);
  });

  it.each([
    ["the string yes", "yes"],
    ["the string no", "no"],
    ["the string false", "false"],
    ["the string true", "true"],
    ["one", 1],
    ["zero", 0],
    ["NaN", Number.NaN],
    ["null", null],
    ["an object", {}],
    ["an array", []],
    ["a boxed boolean", Object(true)],
  ])("P7S3C-01: omits configured when it is %s (types bypassed)", async (_name, value) => {
    const fetchMock = stubFetch(() => jsonResponse(page([])));
    await createHttpApi().marketSeries({ configured: value as unknown as boolean, limit: 5 });
    const sent = params(urls(fetchMock)[0] ?? "");
    expect(sent.find(([key]) => key === "configured")).toBeUndefined();
    expect(sent).toEqual([["limit", "5"]]);
  });

  it("sends a backend series triple exactly - no trim, no case folding", async () => {
    const fetchMock = stubFetch(() => jsonResponse(page([])));
    await createHttpApi().collectionRuns({ series: backendSeries });
    await createHttpApi().qualityIssues({ series: backendSeries });
    for (const url of urls(fetchMock)) {
      const sent = Object.fromEntries(params(url));
      expect([sent.exchange, sent.symbol, sent.timeframe]).toEqual([" binance", "Eth/usdt ", "1M"]);
    }
  });

  it("sends only fixed-list outcome, kind and severity values", async () => {
    const fetchMock = stubFetch(() => jsonResponse(page([])));
    await createHttpApi().collectionRuns({
      series: backendSeries,
      outcomes: ["unfinished", "healthy" as "failed"],
    });
    await createHttpApi().qualityIssues({
      series: backendSeries,
      kinds: ["out_of_order", "gap_detected" as "out_of_order"],
      severities: ["warning", "critical" as "warning"],
    });
    const [runs, issues] = urls(fetchMock).map(params);
    expect(runs?.filter(([key]) => key === "outcome")).toEqual([["outcome", "unfinished"]]);
    expect(issues?.filter(([key]) => ["kind", "severity"].includes(key))).toEqual([
      ["kind", "out_of_order"],
      ["severity", "warning"],
    ]);
  });

  it.each([Number.NaN, Infinity, -Infinity])(
    "never sends a non-finite limit (%s) on the new reads",
    async (limit) => {
      const fetchMock = stubFetch(() => jsonResponse(page([])));
      const api = createHttpApi();
      await api.marketSeries({ limit });
      await api.collectionRuns({ series: backendSeries, limit });
      await api.qualityIssues({ series: backendSeries, limit });
      for (const url of urls(fetchMock)) {
        expect(new URL(url, "http://local").searchParams.get("limit")).toBe(String(LIST_DEFAULT_LIMIT));
      }
    },
  );

  it("passes market-data cursors back exactly", async () => {
    const fetchMock = stubFetch(() => jsonResponse(page([])));
    const issued = "eyJ2IjoxLCJlIjoibWFya2V0LXNlcmllcyJ9-_Q";
    await createHttpApi().marketSeries({ cursor: issued });
    await createHttpApi().collectionRuns({ series: backendSeries, cursor: issued });
    await createHttpApi().qualityIssues({ series: backendSeries, cursor: issued });
    for (const url of urls(fetchMock)) {
      expect(new URL(url, "http://local").searchParams.get("cursor")).toBe(issued);
    }
  });
});

describe("error contract", () => {
  it.each(["invalid_limit", "invalid_cursor", "invalid_filter"])(
    "reads the top-level %s refusal",
    async (reason) => {
      stubFetch(() => jsonResponse({ reason, detail: "the cursor is malformed" }, 422));
      const error = await createHttpApi()
        .attempts({})
        .catch((caught: unknown) => caught);
      expect(error).toBeInstanceOf(ApiError);
      expect(error).toMatchObject({ kind: "http", status: 422, reason });
      expect((error as ApiError).message).toBe(
        `The API refused the request (${reason}): the cursor is malformed`,
      );
    },
  );

  it("does not show a 422 body that is not the approved refusal shape", async () => {
    stubFetch(() =>
      jsonResponse({ detail: [{ loc: ["query", "limit"], msg: "Input should be a valid int" }] }, 422),
    );
    const error = (await createHttpApi()
      .attempts({})
      .catch((caught: unknown) => caught)) as ApiError;
    expect(error.reason).toBeNull();
    expect(error.message).toBe("The API answered 422 for /operations/attempts.");
  });

  it("never surfaces a server error body, only its request id", async () => {
    stubFetch(() =>
      jsonResponse(
        { detail: "Traceback (most recent call last): File app/x.py" },
        500,
        { "x-request-id": "req-7" },
      ),
    );
    const error = (await createHttpApi()
      .reportSummaries({})
      .catch((caught: unknown) => caught)) as ApiError;
    expect(error).toMatchObject({ status: 500, requestId: "req-7", reason: null });
    expect(error.message).not.toMatch(/Traceback|app\/x\.py/);
  });

  it("points at the API process when a proxy answers 502", async () => {
    stubFetch(() => new Response("", { status: 502 }));
    await expect(createHttpApi().info()).rejects.toThrow("Check that the API is running.");
  });

  it("reports an unreachable API as a network error", async () => {
    stubFetch(() => new TypeError("Failed to fetch"));
    await expect(createHttpApi().deliveries({})).rejects.toMatchObject({ kind: "network" });
  });

  it("reports a non-JSON body as a parse error", async () => {
    stubFetch(() => new Response("<html>proxy error</html>", { status: 200 }));
    await expect(createHttpApi().info()).rejects.toMatchObject({ kind: "parse" });
  });
});
