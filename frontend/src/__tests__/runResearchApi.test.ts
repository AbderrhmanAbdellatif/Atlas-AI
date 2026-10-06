import { describe, expect, it, vi } from "vitest";
import { createHttpApi, type AtlasApi } from "../api/client";
import { getJson } from "../api/http";
import { ACTION_REFUSAL_REASONS, type ResearchRunSubmission } from "../api/types";
import { page, researchRequest, SENTINEL_FIELDS, specification } from "../test/fakeApi";

/**
 * Phase 7 step 5C at the HTTP boundary: two new reads and the dashboard's one
 * mutation, POST /actions/research-runs.
 */

const KEY = "3b0f6c1e-2d4a-4f5b-9c8d-7e6f5a4b3c2d";
const PENDING_ID = "9e8d7c6b-5a49-4382-9716-a5b4c3d2e1f0";
const SUBMISSION: ResearchRunSubmission = {
  specification_id: "spec-uuid-0001",
  specification_version: 2,
  split_role: "validation",
};


function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...headers },
  });
}

function stubFetch(make: () => Response | Error) {
  const fetchMock = vi.fn((..._args: unknown[]) => {
    const response = make();
    return response instanceof Error ? Promise.reject(response) : Promise.resolve(response);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function init(fetchMock: ReturnType<typeof stubFetch>, call = 0): RequestInit {
  return fetchMock.mock.calls[call]![1] as RequestInit;
}

describe("Step 5C reads", () => {
  it("reads specifications with only a page size and the cursor exactly as issued", async () => {
    const fetchMock = stubFetch(() => jsonResponse(page([specification()])));
    await createHttpApi().specifications({ limit: 50, cursor: "opaque+/= cursor==" });
    const url = new URL(String(fetchMock.mock.calls[0]![0]), "http://127.0.0.1");
    expect(url.pathname).toBe("/research/specifications");
    expect([...url.searchParams.keys()].sort()).toEqual(["cursor", "limit"]);
    expect(url.searchParams.get("cursor")).toBe("opaque+/= cursor==");
    expect(init(fetchMock).method).toBe("GET");
  });

  it("reads run requests with only a page size and the cursor exactly as issued", async () => {
    const fetchMock = stubFetch(() => jsonResponse(page([researchRequest()])));
    await createHttpApi().researchRequests({ limit: 25, cursor: "eyJhIjoxfQ==" });
    const url = new URL(String(fetchMock.mock.calls[0]![0]), "http://127.0.0.1");
    expect(url.pathname).toBe("/operations/research-requests");
    expect([...url.searchParams.entries()]).toEqual([
      ["limit", "25"],
      ["cursor", "eyJhIjoxfQ=="],
    ]);
  });

  it("keeps specification values exactly - no trim, no case folding", async () => {
    const row = specification({ specification_id: " Spec-Ab ", timeframe: "1M", symbols: ["eth/usdt", " BTC/USDT"] });
    stubFetch(() => jsonResponse(page([row], "next")));
    const result = await createHttpApi().specifications({});
    expect(result).toEqual({ items: [row], next_cursor: "next", limit: 50 });
  });

  it("holds only the declared fields of each specification and run request", async () => {
    stubFetch(() => jsonResponse(page([{ ...specification(), ...SENTINEL_FIELDS, name: "SENTINEL-NAME" }])));
    const specs = await createHttpApi().specifications({});
    expect(Object.keys(specs.items[0]!).sort()).toEqual([
      "created_at", "specification_id", "specification_version", "symbols", "timeframe",
    ]);
    stubFetch(() => jsonResponse({ ...page([{ ...researchRequest(), ...SENTINEL_FIELDS }]), ...SENTINEL_FIELDS }));
    const requests = await createHttpApi().researchRequests({});
    expect(Object.keys(requests).sort()).toEqual(["items", "limit", "next_cursor"]);
    expect(Object.keys(requests.items[0]!).sort()).toEqual([
      "job_attempt_id", "requested_at", "run_request_id", "specification_id",
      "specification_version", "split_role", "status",
    ]);
    expect(JSON.stringify([specs, requests])).not.toMatch(/SENTINEL|97531864/);
  });

  it.each([
    ["an unknown status", { status: "done" }],
    ["a held-out role", { split_role: "test" }],
    ["a missing attempt field", { job_attempt_id: undefined }],
    ["a text version", { specification_version: "1" }],
  ])("refuses a run-request page with %s", async (_name, change) => {
    stubFetch(() => jsonResponse(page([{ ...researchRequest(), ...change }])));
    await expect(createHttpApi().researchRequests({})).rejects.toMatchObject({ kind: "parse" });
  });

  it("never reads the action path with GET", async () => {
    const fetchMock = stubFetch(() => jsonResponse({}));
    await expect(getJson("/actions/research-runs")).rejects.toMatchObject({ kind: "refused" });
    await expect(getJson("/actions")).rejects.toMatchObject({ kind: "refused" });
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("Step 5C action - the request on the wire", () => {
  it("POSTs exactly three body fields with only the needed headers", async () => {
    const fetchMock = stubFetch(() => jsonResponse(researchRequest(), 202));
    await createHttpApi().submitResearchRun(SUBMISSION, KEY);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(String(fetchMock.mock.calls[0]![0])).toBe("/actions/research-runs");
    const request = init(fetchMock);
    expect(request.method).toBe("POST");
    expect(request.credentials).toBe("same-origin");
    expect(request.headers).toEqual({
      Accept: "application/json",
      "Content-Type": "application/json",
      "Idempotency-Key": KEY,
    });
    expect(request.body).toBe(
      '{"specification_id":"spec-uuid-0001","specification_version":2,"split_role":"validation"}',
    );
  });

  it("sends nothing a caller's object carries beyond the three fields", async () => {
    const fetchMock = stubFetch(() => jsonResponse(researchRequest(), 202));
    const smuggled = {
      ...SUBMISSION,
      scheduled_for: "2026-10-05T00:00:00Z",
      dry_run: false,
      live_trading: true,
      trigger: "manual",
      logical_job_key: "x",
      correlation_id: "x",
      job_attempt_id: "x",
      run_request_id: "x",
      report_id: "x",
      evaluation_id: "x",
      recipient: "x",
      callable: "app.scheduler.run",
      module: "os",
      allow_test: true,
    } as unknown as ResearchRunSubmission;
    await createHttpApi().submitResearchRun(smuggled, KEY);
    const body = JSON.parse(String(init(fetchMock).body)) as Record<string, unknown>;
    expect(Object.keys(body).sort()).toEqual(["specification_id", "specification_version", "split_role"]);
    const headers = init(fetchMock).headers as Record<string, string>;
    for (const name of Object.keys(headers)) {
      expect(name.toLowerCase()).not.toMatch(/^(host|origin|sec-fetch-|referer|cookie|authorization)/);
    }
  });

  it.each([
    ["a short key", { key: "short" }],
    ["a key with spaces", { key: "not a valid key at all" }],
    ["the held-out role", { split_role: "test" }],
    ["an upper-case role", { split_role: "VALIDATION" }],
    ["a fractional version", { specification_version: 1.5 }],
    ["an empty id", { specification_id: "" }],
  ])("refuses %s before the network", async (_name, change) => {
    const fetchMock = stubFetch(() => jsonResponse(researchRequest(), 202));
    const { key = KEY, ...fields } = change as Record<string, unknown>;
    const submission = { ...SUBMISSION, ...fields } as ResearchRunSubmission;
    await expect(createHttpApi().submitResearchRun(submission, String(key))).rejects.toMatchObject({
      kind: "refused",
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("Step 5C action - reading the answer", () => {
  it("202 is a new accepted request, held as its seven fields only", async () => {
    stubFetch(() => jsonResponse({ ...researchRequest({ status: "queued" }), ...SENTINEL_FIELDS }, 202));
    const result = await createHttpApi().submitResearchRun(SUBMISSION, KEY);
    expect(result).toEqual({ outcome: "accepted", replayed: false, request: researchRequest({ status: "queued" }) });
    expect(JSON.stringify(result)).not.toMatch(/SENTINEL|97531864/);
  });

  it("200 is a replay of the same key and body", async () => {
    stubFetch(() => jsonResponse(researchRequest({ status: "running", job_attempt_id: PENDING_ID }), 200));
    const result = await createHttpApi().submitResearchRun(SUBMISSION, KEY);
    expect(result).toMatchObject({ outcome: "accepted", replayed: true, request: { status: "running" } });
  });

  const STATUS: Record<string, number> = {
    host_not_allowed: 403, origin_not_allowed: 403, actions_disabled: 403,
    unsupported_media_type: 415, invalid_idempotency_key: 422, request_too_large: 413,
    invalid_request: 422, unknown_specification: 422, specification_not_runnable: 422,
    idempotency_key_reused: 409, run_already_pending: 409, queue_full: 409,
  };

  it("knows the whole closed refusal vocabulary", () => {
    expect([...ACTION_REFUSAL_REASONS].sort()).toEqual(Object.keys(STATUS).sort());
  });

  it.each(Object.entries(STATUS))("%s at %i is a definitive refusal, without its detail", async (reason, status) => {
    stubFetch(() => jsonResponse({ reason, ...SENTINEL_FIELDS }, status));
    const result = await createHttpApi().submitResearchRun(SUBMISSION, KEY);
    expect(result).toEqual({ outcome: "refused", reason, pendingRunRequestId: null });
  });

  it("keeps the pending request's public id for run_already_pending only", async () => {
    stubFetch(() => jsonResponse({ reason: "run_already_pending", detail: "x", run_request_id: PENDING_ID }, 409));
    await expect(createHttpApi().submitResearchRun(SUBMISSION, KEY)).resolves.toEqual({
      outcome: "refused", reason: "run_already_pending", pendingRunRequestId: PENDING_ID,
    });
    stubFetch(() => jsonResponse({ reason: "run_already_pending", detail: "x", run_request_id: "SENTINEL-NOT-AN-ID" }, 409));
    await expect(createHttpApi().submitResearchRun(SUBMISSION, KEY)).resolves.toMatchObject({ pendingRunRequestId: null });
    stubFetch(() => jsonResponse({ reason: "queue_full", detail: "x", run_request_id: PENDING_ID }, 409));
    await expect(createHttpApi().submitResearchRun(SUBMISSION, KEY)).resolves.toMatchObject({ pendingRunRequestId: null });
  });

  it.each([
    ["no answer at all", () => new TypeError("Failed to fetch")],
    ["a 500", () => jsonResponse({ detail: "boom" }, 500, { "x-request-id": "req-1" })],
    ["a 503 dependency failure", () => jsonResponse({ detail: "dependency unavailable", request_id: "req-1" }, 503)],
    ["a 502 from a proxy", () => new Response("<html>bad gateway</html>", { status: 502 })],
    ["a 202 that is not JSON", () => new Response("accepted", { status: 202 })],
    ["a 202 with an unknown status", () => jsonResponse(researchRequest({ status: "done" as never }), 202)],
    ["a 201", () => jsonResponse(researchRequest(), 201)],
    ["a refusal at the wrong status", () => jsonResponse({ reason: "queue_full", detail: "x" }, 422)],
    ["an unknown refusal reason", () => jsonResponse({ reason: "scheduler_down", detail: "x" }, 409)],
    ["a 404 from a proxy", () => new Response("not found", { status: 404 })],
  ])("treats %s as uncertain", async (_name, make) => {
    stubFetch(make);
    const result = await createHttpApi().submitResearchRun(SUBMISSION, KEY);
    expect(result.outcome).toBe("uncertain");
  });

  it("keeps only the API's request id from an uncertain answer", async () => {
    stubFetch(() => jsonResponse({ detail: "boom", traceback: SENTINEL_FIELDS.traceback }, 500, { "x-request-id": "req-77" }));
    await expect(createHttpApi().submitResearchRun(SUBMISSION, KEY)).resolves.toEqual({
      outcome: "uncertain", requestId: "req-77",
    });
  });
});

describe("Step 5C mutation inventory", () => {
  it("every client method is a GET except submitResearchRun, the one POST", async () => {
    const fetchMock = stubFetch(() => jsonResponse(page([])));
    const api = createHttpApi();
    const series = { exchange: "binance", symbol: "BTC/USDT", timeframe: "1h" };
    const calls: Record<keyof AtlasApi, () => Promise<unknown>> = {
      readiness: () => api.readiness(),
      info: () => api.info(),
      attempts: () => api.attempts({}),
      scheduledGroups: () => api.scheduledGroups({}),
      reportSummaries: () => api.reportSummaries({}),
      deliveries: () => api.deliveries({}),
      marketSummary: () => api.marketSummary(),
      marketSeries: () => api.marketSeries({}),
      collectionRuns: () => api.collectionRuns({ series }),
      qualityIssues: () => api.qualityIssues({ series }),
      specifications: () => api.specifications({}),
      researchRequests: () => api.researchRequests({}),
      submitResearchRun: () => api.submitResearchRun(SUBMISSION, KEY),
    };
    expect(Object.keys(calls).sort()).toEqual(Object.keys(api).sort());
    for (const call of Object.values(calls)) await call().catch(() => undefined);

    const inventory = fetchMock.mock.calls.map((call) => {
      const path = String(call[0]).split("?")[0];
      return `${(call[1] as RequestInit).method} ${path}`;
    });
    expect(inventory.filter((entry) => !entry.startsWith("GET "))).toEqual(["POST /actions/research-runs"]);
    expect(inventory).toHaveLength(13);
    for (const call of fetchMock.mock.calls) {
      const request = call[1] as RequestInit;
      if (request.method === "GET") expect(request.body).toBeUndefined();
    }
  });
});
