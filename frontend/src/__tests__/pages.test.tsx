import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { AttemptsQuery, PageQuery, ReportSummariesQuery } from "../api/client";
import { ApiError } from "../api/http";
import { JOBS_PAGE_SIZE, REPORTS_PAGE_SIZE } from "../pages/limits";
import {
  attempt,
  ATTEMPTS,
  delivery,
  fakeApi,
  GROUP,
  page,
  pending,
  renderAt,
  summary,
} from "../test/fakeApi";

/** Opaque strings the fake backend issues; the UI must hand them back unchanged. */
const CURSOR_1 = "eyJ2IjoxLCJlIjoiYXR0ZW1wdHMiLCJrIjpbM119";
const CURSOR_2 = "opaque/+=cursor two_with-odd%chars";

function region(name: string) {
  return screen.getByRole("region", { name });
}

function rowsOf(table: HTMLElement) {
  return within(table).getAllByRole("row").slice(1);
}

describe("Jobs page", () => {
  it("lists attempts newest first with retries visible", async () => {
    renderAt("/jobs");
    const table = await within(region("Job attempts")).findByRole("table");
    expect(rowsOf(table).map((row) => row.querySelector("td")?.textContent)).toEqual([
      "Delivery", "Research", "Collection",
    ]);
    expect(within(table).getByText("2 (retry)")).toBeVisible();
  });

  it("never shows internal identifiers", async () => {
    renderAt("/jobs");
    await within(region("Job attempts")).findByRole("table");
    const text = document.body.textContent ?? "";
    for (const id of ["attempt-uuid-0001", "job-uuid-0001", "correlation-uuid-0001", "a-1", "a-2"]) {
      expect(text).not.toContain(id);
    }
  });

  it("sends filter changes to the backend and starts again at page 1", async () => {
    const user = userEvent.setup();
    const attempts = vi.fn((query: AttemptsQuery) =>
      Promise.resolve(page(ATTEMPTS, query.cursor ? null : CURSOR_1)),
    );
    renderAt("/jobs", fakeApi({ attempts }));
    const panel = region("Job attempts");
    await within(panel).findByRole("table");
    await user.click(within(panel).getByRole("button", { name: "Next page" }));
    await within(panel).findByText("Page 2");

    await user.selectOptions(within(panel).getByLabelText("Job type"), "run_research");
    await user.selectOptions(within(panel).getByLabelText("Status"), "FAILED");
    await within(panel).findByText("Page 1");
    expect(attempts).toHaveBeenLastCalledWith(
      { jobTypes: ["run_research"], statuses: ["FAILED"], limit: JOBS_PAGE_SIZE, cursor: undefined },
      expect.any(AbortSignal),
    );
  });

  it("offers only the backend vocabularies as filter options", async () => {
    renderAt("/jobs");
    const panel = region("Job attempts");
    await within(panel).findByRole("table");
    const options = (label: string) =>
      [...(within(panel).getByLabelText(label) as HTMLSelectElement).options].map((o) => o.value);
    expect(options("Job type")).toEqual([
      "", "collect_market_data", "run_research", "build_report", "deliver_report",
    ]);
    expect(options("Status")).toEqual(["", "RUNNING", "SUCCEEDED", "FAILED", "SKIPPED"]);
  });

  it("pages forward and back with the cursors exactly as issued", async () => {
    const user = userEvent.setup();
    const attempts = vi.fn((query: AttemptsQuery) => {
      if (query.cursor === undefined) return Promise.resolve(page([attempt({ job_attempt_id: "p1" })], CURSOR_1));
      if (query.cursor === CURSOR_1) return Promise.resolve(page([attempt({ job_attempt_id: "p2", job_type: "run_research" })], CURSOR_2));
      return Promise.resolve(page([attempt({ job_attempt_id: "p3", job_type: "build_report" })], null));
    });
    renderAt("/jobs", fakeApi({ attempts }));
    const panel = region("Job attempts");
    const first = within(panel);
    expect(await first.findByText("Collection", { selector: "td span" })).toBeVisible();
    expect(first.getByRole("button", { name: "Previous page" })).toBeDisabled();

    await user.click(first.getByRole("button", { name: "Next page" }));
    expect(await first.findByText("Research", { selector: "td span" })).toBeVisible();
    await user.click(first.getByRole("button", { name: "Next page" }));
    expect(await first.findByText("Report", { selector: "td span" })).toBeVisible();
    expect(first.getByText("Page 3")).toBeVisible();
    expect(first.getByRole("button", { name: "Next page" })).toBeDisabled();

    await user.click(first.getByRole("button", { name: "Previous page" }));
    expect(await first.findByText("Research", { selector: "td span" })).toBeVisible();
    await user.click(first.getByRole("button", { name: "Previous page" }));
    expect(await first.findByText("Collection", { selector: "td span" })).toBeVisible();

    const cursors = attempts.mock.calls.map(([query]) => query.cursor);
    expect(cursors).toEqual([undefined, CURSOR_1, CURSOR_2, CURSOR_1, undefined]);
  });

  it("shows an invalid_cursor refusal and recovers by going back", async () => {
    const user = userEvent.setup();
    const attempts = vi.fn((query: AttemptsQuery) =>
      query.cursor
        ? Promise.reject(
            new ApiError("http", "/operations/attempts",
              "The API refused the request (invalid_cursor): the cursor is malformed", 422, null, "invalid_cursor"),
          )
        : Promise.resolve(page(ATTEMPTS, CURSOR_1)),
    );
    renderAt("/jobs", fakeApi({ attempts }));
    const panel = within(region("Job attempts"));
    await panel.findByRole("table");
    await user.click(panel.getByRole("button", { name: "Next page" }));
    expect(await panel.findByRole("alert")).toHaveTextContent("invalid_cursor");
    await user.click(panel.getByRole("button", { name: "Previous page" }));
    expect(await panel.findByRole("table")).toBeVisible();
  });

  it("shows loading, empty and filtered-empty states", async () => {
    const user = userEvent.setup();
    const { unmount } = renderAt("/jobs", fakeApi({ attempts: pending }));
    expect(within(region("Job attempts")).getByRole("status")).toHaveTextContent("Loading job attempts");
    unmount();

    renderAt("/jobs", fakeApi({ attempts: () => Promise.resolve(page([])) }));
    const panel = within(region("Job attempts"));
    expect(await panel.findByText("No job attempts have been recorded yet.")).toBeVisible();
    await user.selectOptions(panel.getByLabelText("Status"), "FAILED");
    expect(await panel.findByText("No job attempts match these filters.")).toBeVisible();
  });
});

describe("P7S2C-01: returning to a filter starts at page 1", () => {
  it.each([
    ["Status", "FAILED"],
    ["Job type", "run_research"],
  ])("Jobs: All -> Next -> %s %s -> All", async (label, value) => {
    const user = userEvent.setup();
    const attempts = vi.fn((query: AttemptsQuery) =>
      Promise.resolve(page(ATTEMPTS, query.cursor ? null : CURSOR_1)),
    );
    renderAt("/jobs", fakeApi({ attempts }));
    const panel = within(region("Job attempts"));
    await panel.findByRole("table");
    await user.click(panel.getByRole("button", { name: "Next page" }));
    await panel.findByText("Page 2");

    await user.selectOptions(panel.getByLabelText(label), value);
    await panel.findByText("Page 1");
    await panel.findByRole("table");
    await user.selectOptions(panel.getByLabelText(label), "");
    await panel.findByRole("table");

    expect(panel.getByText("Page 1")).toBeVisible();
    expect(panel.getByRole("button", { name: "Previous page" })).toBeDisabled();
    const last = attempts.mock.calls.at(-1)?.[0];
    expect(last).toMatchObject({ jobTypes: undefined, statuses: undefined, cursor: undefined });
    // The cursor issued before the filter change was used exactly once, when issued.
    expect(attempts.mock.calls.filter(([query]) => query.cursor === CURSOR_1)).toHaveLength(1);
  });

  it("Reports: All -> Next -> suitability -> All", async () => {
    const user = userEvent.setup();
    const reportSummaries = vi.fn((query: ReportSummariesQuery) =>
      Promise.resolve(page([summary()], query.cursor ? null : CURSOR_2)),
    );
    renderAt("/reports", fakeApi({ reportSummaries }));
    const panel = within(region("Report summaries"));
    await panel.findByRole("table");
    await user.click(panel.getByRole("button", { name: "Next page" }));
    await panel.findByText("Page 2");

    await user.selectOptions(panel.getByLabelText("Kind"), "suitability");
    await panel.findByText("Page 1");
    await panel.findByRole("table");
    await user.selectOptions(panel.getByLabelText("Kind"), "");
    await panel.findByRole("table");

    expect(panel.getByText("Page 1")).toBeVisible();
    expect(panel.getByRole("button", { name: "Previous page" })).toBeDisabled();
    expect(reportSummaries.mock.calls.at(-1)?.[0]).toMatchObject({
      reportKinds: undefined,
      cursor: undefined,
    });
    expect(reportSummaries.mock.calls.filter(([query]) => query.cursor === CURSOR_2)).toHaveLength(1);
  });

  it("Jobs: All -> Next -> FAILED -> Next -> All", async () => {
    const user = userEvent.setup();
    const attempts = vi.fn((query: AttemptsQuery) =>
      Promise.resolve(page(ATTEMPTS, query.cursor ? null : query.statuses ? CURSOR_2 : CURSOR_1)),
    );
    renderAt("/jobs", fakeApi({ attempts }));
    const panel = within(region("Job attempts"));
    await panel.findByRole("table");
    await user.click(panel.getByRole("button", { name: "Next page" }));
    await panel.findByText("Page 2");
    await user.selectOptions(panel.getByLabelText("Status"), "FAILED");
    await panel.findByText("Page 1");
    await user.click(await panel.findByRole("button", { name: "Next page" }));
    await panel.findByText("Page 2");
    await user.selectOptions(panel.getByLabelText("Status"), "");
    await panel.findByRole("table");

    expect(panel.getByText("Page 1")).toBeVisible();
    expect(attempts.mock.calls.at(-1)?.[0]).toMatchObject({ statuses: undefined, cursor: undefined });
  });
});

describe("Reports page", () => {
  it("lists summaries with market, rollups and no payload request", async () => {
    const reportSummaries = vi.fn((_query: ReportSummariesQuery) =>
      Promise.resolve(page([summary(), summary({ report_id: "r2", market: null, deliveries: {
        total: 2, confirmed: 0, unknown: 0, failed: 1, in_progress: 1, no_attempt: 0 } })])),
    );
    renderAt("/reports", fakeApi({ reportSummaries }));
    const table = await within(region("Report summaries")).findByRole("table");
    const [first, second] = rowsOf(table) as [HTMLElement, HTMLElement];
    expect(within(first).getByText("binance BTC/USDT 1h")).toBeVisible();
    expect(within(second).getByText("—", { selector: "td" })).toBeVisible();
    expect(within(second).getByText("1 failed")).toBeVisible();
    expect(within(second).getByText("1 in progress")).toBeVisible();
    expect(reportSummaries).toHaveBeenCalledWith(
      { reportKinds: undefined, limit: REPORTS_PAGE_SIZE, cursor: undefined },
      expect.any(AbortSignal),
    );
  });

  it("filters by report kind through the backend and pages with its cursor", async () => {
    const user = userEvent.setup();
    const reportSummaries = vi.fn((query: ReportSummariesQuery) =>
      Promise.resolve(page([summary()], query.cursor ? null : CURSOR_2)),
    );
    renderAt("/reports", fakeApi({ reportSummaries }));
    const panel = within(region("Report summaries"));
    await panel.findByRole("table");
    await user.selectOptions(panel.getByLabelText("Kind"), "suitability");
    await user.click(await panel.findByRole("button", { name: "Next page" }));
    await panel.findByText("Page 2");
    expect(reportSummaries).toHaveBeenLastCalledWith(
      { reportKinds: ["suitability"], limit: REPORTS_PAGE_SIZE, cursor: CURSOR_2 },
      expect.any(AbortSignal),
    );
  });

  it("shows deliveries by state only", async () => {
    renderAt(
      "/reports",
      fakeApi({
        deliveries: () =>
          Promise.resolve(page([
            delivery(),
            delivery({ delivery_id: "d2", state: "confirmed", latest_attempt: null }),
            delivery({ delivery_id: "d3", state: "in_progress" }),
            delivery({ delivery_id: "d4", state: "failed" }),
            delivery({ delivery_id: "d5", state: "no_attempt", latest_attempt: null }),
          ])),
      }),
    );
    const table = await within(region("Deliveries")).findByRole("table");
    const states = rowsOf(table).map((row) => row.querySelector("[data-status]")?.getAttribute("data-status"));
    expect(states).toEqual(["unknown", "confirmed", "in_progress", "failed", "no_attempt"]);
    expect(within(table).getAllByText("telegram")).toHaveLength(5);
  });

  it("shows empty, filtered-empty and error states", async () => {
    const user = userEvent.setup();
    renderAt(
      "/reports",
      fakeApi({
        reportSummaries: () => Promise.resolve(page([])),
        deliveries: () => Promise.reject(new ApiError("network", "/operations/deliveries", "Could not reach the API at /operations/deliveries.")),
      }),
    );
    const summaries = within(region("Report summaries"));
    expect(await summaries.findByText("No reports have been stored yet.")).toBeVisible();
    await user.selectOptions(summaries.getByLabelText("Kind"), "provenance");
    expect(await summaries.findByText("No reports of this kind are stored.")).toBeVisible();
    expect(await within(region("Deliveries")).findByRole("alert")).toHaveTextContent("Could not reach the API");
  });
});

describe("Scheduler page", () => {
  it("combines status, scheduled-time groupings and recent attempts", async () => {
    const scheduledGroups = vi.fn((_query: PageQuery) =>
      Promise.resolve(page([GROUP, { ...GROUP, scheduled_for_key: "2026-10-01T11:00:00+00:00", scheduled_for: "2026-10-01T11:00:00Z" }], CURSOR_1)),
    );
    renderAt("/scheduler", fakeApi({ scheduledGroups }));
    expect(await within(region("Scheduler status")).findByText("4 min ago")).toBeVisible();
    const groups = within(region("Scheduled-time groupings"));
    expect(await groups.findAllByText("Scheduled-time grouping")).toHaveLength(2);
    expect(groups.getAllByRole("list", { name: "Research pipeline" })).toHaveLength(2);
    expect(await within(region("Recent scheduler job attempts")).findByRole("table")).toBeVisible();
    expect(groups.getByRole("button", { name: "Next page" })).toBeEnabled();
  });

  it("offers no control over the scheduler", async () => {
    renderAt("/scheduler");
    await within(region("Scheduled-time groupings")).findAllByText("Scheduled-time grouping");
    const names = screen.queryAllByRole("button").map((button) => button.textContent);
    expect(names.every((name) => name === "Previous page" || name === "Next page")).toBe(true);
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(document.body.textContent ?? "").not.toMatch(/\b(start|stop|pause|resume|cadence)\b/i);
  });
});
