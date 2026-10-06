import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createHttpApi, type AttemptsQuery } from "../api/client";
import type { AttemptView } from "../api/types";
import { JOBS_PAGE_SIZE } from "../pages/limits";
import { attempt, fakeApi, INFO, page, renderAt, SENTINEL_FIELDS, SENTINEL_TEXT } from "../test/fakeApi";

/** Final closeout: the Jobs page shows the backend's manual-run provenance. */

const MANUAL_ID = "e2a10d01-5a9e-42d3-bc14-2d05cb5229c2";
const OTHER_MANUAL_ID = "cd593f03-594e-4199-8c7c-7c6a26f4ccf0";
const CURSOR_1 = "opaque-jobs-cursor/+=1";

const HEADERS = [
  "Job", "Scheduled for", "Attempt", "Status", "Error class", "Started", "Finished",
  "Trigger", "Run request",
];

function manual(overrides: Partial<AttemptView> = {}): AttemptView {
  return attempt({
    job_attempt_id: "attempt-manual-1",
    job_type: "run_research",
    status: "SKIPPED",
    error_class: "no_qualifying_evidence",
    trigger: "manual",
    run_request_id: MANUAL_ID,
    ...overrides,
  });
}

async function jobsTable() {
  const panel = screen.getByRole("region", { name: "Job attempts" });
  return within(panel).findByRole("table");
}

/** Each body row as {header: cell text}, keyed by the table's own headers. */
function rowsByHeader(table: HTMLElement): Record<string, string>[] {
  const headers = within(table).getAllByRole("columnheader").map((h) => h.textContent ?? "");
  return within(table).getAllByRole("row").slice(1).map((row) => {
    const cells = within(row).getAllByRole("cell").map((c) => c.textContent ?? "");
    return Object.fromEntries(headers.map((header, i) => [header, cells[i]!]));
  });
}

afterEach(() => vi.unstubAllGlobals());

describe("Jobs page - trigger and run request", () => {
  it("adds Trigger and Run request after the existing columns", async () => {
    renderAt("/jobs");
    const table = await jobsTable();
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(HEADERS);
  });

  it("A: a scheduled attempt reads Scheduled with no run request, other fields unchanged", async () => {
    renderAt("/jobs", fakeApi({ attempts: () => Promise.resolve(page([attempt()])) }));
    const [row] = rowsByHeader(await jobsTable());
    expect(row).toEqual({
      Job: "Collection",
      "Scheduled for": "2026-10-01 12:00 UTC",
      Attempt: "1",
      Status: expect.stringContaining("succeeded"),
      "Error class": "—",
      Started: "2026-10-01 12:00 UTC",
      Finished: "2026-10-01 12:00 UTC",
      Trigger: "Scheduled",
      "Run request": "—",
    });
  });

  it("B: a manual attempt reads Manual and shows the exact run_request_id", async () => {
    renderAt("/jobs", fakeApi({ attempts: () => Promise.resolve(page([manual()])) }));
    const table = await jobsTable();
    const [row] = rowsByHeader(table);
    expect(row!.Trigger).toBe("Manual");
    expect(row!["Run request"]).toBe(MANUAL_ID);
    expect(within(table).getByText(MANUAL_ID, { selector: "code" })).toBeVisible();
  });

  it("C: renders no planted hidden field, and no unknown trigger value", async () => {
    const planted = {
      ...SENTINEL_FIELDS,
      logical_job_key: "SENTINEL-JOB-KEY",
      idempotency_key: "SENTINEL-IDEMPOTENCY",
      request_fingerprint: "SENTINEL-FINGERPRINT",
      config_identity: '{"trigger":"SENTINEL-CONFIG"}',
      scheduled_job_fk: 97531864,
    };
    const rows = [
      { ...manual(), ...planted, correlation_id: "SENTINEL-CORRELATION" },
      { ...attempt({ job_attempt_id: "odd" }), ...planted, trigger: "SENTINEL-TRIGGER" },
    ] as unknown as AttemptView[];
    renderAt("/jobs", fakeApi({ attempts: () => Promise.resolve(page(rows)) }));
    const table = await jobsTable();
    expect(rowsByHeader(table).map((row) => [row.Trigger, row["Run request"]])).toEqual([
      ["Manual", MANUAL_ID],
      ["—", "—"],
    ]);
    const html = document.body.innerHTML;
    for (const fragment of [...SENTINEL_TEXT, "SENTINEL", "97531864", "config_identity"]) {
      expect(html).not.toContain(fragment);
    }
  });

  it("D: makes no request beyond /info and the one attempts read", async () => {
    const calls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((input: unknown, init: RequestInit) => {
        const path = String(input).split("?")[0]!;
        calls.push(`${String(init.method)} ${path}`);
        const body = path === "/info" ? INFO
          : path === "/operations/attempts" ? page([manual(), attempt()]) : {};
        return Promise.resolve(new Response(JSON.stringify(body), {
          status: path === "/info" || path === "/operations/attempts" ? 200 : 404,
          headers: { "content-type": "application/json" },
        }));
      }),
    );
    renderAt("/jobs", createHttpApi());
    const table = await jobsTable();
    expect(await within(table).findByText(MANUAL_ID)).toBeVisible();
    expect(calls.sort()).toEqual(["GET /info", "GET /operations/attempts"]);
  });

  it("E: filter changes still start again at page 1, with provenance on every page", async () => {
    const user = userEvent.setup();
    const attempts = vi.fn((query: AttemptsQuery) =>
      Promise.resolve(query.cursor
        ? page([manual({ job_attempt_id: "p2", run_request_id: OTHER_MANUAL_ID })], null)
        : page([manual(), attempt()], CURSOR_1)),
    );
    renderAt("/jobs", fakeApi({ attempts }));
    const panel = within(screen.getByRole("region", { name: "Job attempts" }));
    await jobsTable();
    await user.click(panel.getByRole("button", { name: "Next page" }));
    expect(await panel.findByText(OTHER_MANUAL_ID)).toBeVisible();
    expect(panel.getByText("Page 2")).toBeVisible();

    await user.selectOptions(panel.getByLabelText("Status"), "SKIPPED");
    await panel.findByText("Page 1");
    expect(await panel.findByText(MANUAL_ID)).toBeVisible();
    expect(attempts.mock.calls.map(([query]) => query)).toEqual([
      { jobTypes: undefined, statuses: undefined, limit: JOBS_PAGE_SIZE, cursor: undefined },
      { jobTypes: undefined, statuses: undefined, limit: JOBS_PAGE_SIZE, cursor: CURSOR_1 },
      { jobTypes: undefined, statuses: ["SKIPPED"], limit: JOBS_PAGE_SIZE, cursor: undefined },
    ]);
  });

  it("F: each row's provenance is its own - not its position, job type or configuration", async () => {
    const rows = [
      attempt({ job_attempt_id: "s-research", job_type: "run_research" }),
      manual({ job_attempt_id: "m-1" }),
      attempt({ job_attempt_id: "s-delivery", job_type: "deliver_report" }),
      manual({ job_attempt_id: "m-2", run_request_id: OTHER_MANUAL_ID }),
    ];
    const expected = (order: AttemptView[]) => order.map((row) =>
      row.trigger === "manual" ? ["Manual", row.run_request_id] : ["Scheduled", "—"]);

    const first = renderAt("/jobs", fakeApi({ attempts: () => Promise.resolve(page(rows)) }));
    expect(rowsByHeader(await jobsTable()).map((r) => [r.Trigger, r["Run request"]]))
      .toEqual(expected(rows));
    first.unmount();

    const reversed = [...rows].reverse();
    renderAt("/jobs", fakeApi({ attempts: () => Promise.resolve(page(reversed)) }));
    expect(rowsByHeader(await jobsTable()).map((r) => [r.Trigger, r["Run request"]]))
      .toEqual(expected(reversed));
  });

  it("keeps the Dashboard and Scheduler attempt tables as they were", async () => {
    renderAt("/scheduler", fakeApi({ attempts: () => Promise.resolve(page([manual()])) }));
    const panel = await screen.findByRole("region", { name: "Recent scheduler job attempts" });
    const table = await within(panel).findByRole("table");
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent))
      .toEqual(HEADERS.slice(0, 7));
  });
});
