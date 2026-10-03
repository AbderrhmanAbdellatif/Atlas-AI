import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { AttemptsQuery } from "../api/client";
import { ApiError } from "../api/http";
import type { AttemptView, Page, ReadinessResponse } from "../api/types";
import { DASHBOARD_LIMITS } from "../pages/limits";
import {
  ATTEMPTS,
  fakeApi,
  GROUP,
  page,
  pending,
  READY,
  renderAt,
  summary,
} from "../test/fakeApi";

function panel(name: string) {
  return screen.getByRole("region", { name });
}

function stageItem(name: string) {
  const pipeline = screen.getByRole("list", { name: "Research pipeline" });
  const item = within(pipeline)
    .getAllByRole("listitem")
    .find((element) => element.querySelector(".pipeline__name")?.textContent === name);
  if (!item) throw new Error(`no ${name} stage`);
  return item;
}

describe("dashboard - populated", () => {
  it("shows the latest scheduled-time grouping with the backend's stage states", async () => {
    renderAt("/");
    const pipeline = panel("Pipeline");
    expect(await within(pipeline).findByText("Scheduled-time grouping")).toBeVisible();
    expect(within(pipeline).getByText(GROUP.scheduled_for_key)).toBeVisible();
    const states = ["Collection", "Research", "Report", "Delivery"].map(
      (name) => within(stageItem(name)).getByText(/./, { selector: ".badge" }).dataset.status,
    );
    expect(states).toEqual(["succeeded", "failed", "skipped", "not_scheduled"]);
    // Mixed counts are shown as the backend counted them.
    expect(within(stageItem("Research")).getByText("1 succeeded, 1 failed")).toBeVisible();
    expect(within(stageItem("Report")).getByText("2 succeeded, 1 skipped")).toBeVisible();
    expect(within(stageItem("Delivery")).getByText("no jobs")).toBeVisible();
  });

  it("asks for exactly one scheduled-time grouping", async () => {
    const scheduledGroups = vi.fn(() => Promise.resolve(page([GROUP])));
    renderAt("/", fakeApi({ scheduledGroups }));
    await screen.findByText("Scheduled-time grouping");
    expect(scheduledGroups).toHaveBeenCalledWith({ limit: 1 }, expect.any(AbortSignal));
  });

  it("lists recent jobs newest first with every approved column", async () => {
    renderAt("/");
    const table = await within(panel("Recent jobs")).findByRole("table");
    const headers = within(table).getAllByRole("columnheader").map((cell) => cell.textContent);
    expect(headers).toEqual([
      "Job", "Scheduled for", "Attempt", "Status", "Error class", "Started", "Finished",
    ]);
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((row) => row.querySelector("td")?.textContent)).toEqual([
      "Delivery", "Research", "Collection",
    ]);
    expect(within(rows[1] as HTMLElement).getByText("2 (retry)")).toBeVisible();
    expect(within(rows[1] as HTMLElement).getByText("research_refused")).toBeVisible();
  });

  it("lets the backend filter failures and skips", async () => {
    const attempts = vi.fn((_query: AttemptsQuery) => Promise.resolve(page(ATTEMPTS)));
    renderAt("/", fakeApi({ attempts }));
    await within(panel("Recent failures and skips")).findByRole("table");
    expect(attempts).toHaveBeenCalledWith(
      { statuses: ["FAILED", "SKIPPED"], limit: DASHBOARD_LIMITS.problems },
      expect.any(AbortSignal),
    );
    expect(attempts).toHaveBeenCalledWith(
      { limit: DASHBOARD_LIMITS.attempts },
      expect.any(AbortSignal),
    );
  });

  it("shows whatever the failures read returns, without filtering it again", async () => {
    // A backend answer is displayed as given: the dashboard does not re-check statuses.
    const attempts = vi.fn((query: AttemptsQuery) =>
      Promise.resolve(
        query.statuses ? page([ATTEMPTS[2] as AttemptView]) : page<AttemptView>([]),
      ),
    );
    renderAt("/", fakeApi({ attempts }));
    const table = await within(panel("Recent failures and skips")).findByRole("table");
    expect(within(table).getAllByRole("row")).toHaveLength(2);
  });

  it("shows report summaries with market, hash, scheduled builds and delivery rollup", async () => {
    renderAt("/");
    const table = await within(panel("Reports")).findByRole("table");
    expect(within(table).getByText("walk forward summary")).toBeVisible();
    expect(within(table).getByText("binance BTC/USDT 1h")).toBeVisible();
    expect(within(table).getByText("simulated")).toBeVisible();
    expect(within(table).getByText("abcdef012345…")).toHaveAttribute("title", summary().report_hash);
    expect(within(table).getByText("3")).toBeVisible();
    expect(within(table).getByText("1 confirmed")).toBeVisible();
    expect(within(table).getByText("1 unknown")).toBeVisible();
    expect(within(table).getByText("1 no attempt")).toBeVisible();
  });

  it("shows readiness and the scheduler component", async () => {
    renderAt("/");
    expect(await within(panel("API readiness")).findByText("v0.1.0")).toBeVisible();
    expect(within(panel("Scheduler")).getByText("4 min ago")).toBeVisible();
  });
});

describe("dashboard - degraded, empty, loading, errors", () => {
  it("renders a degraded backend as a reading, not as an error", async () => {
    const degraded: ReadinessResponse = {
      status: "degraded",
      version: "0.1.0",
      components: {
        database: { status: "error", detail: "dependency unavailable" },
        scheduler: { status: "degraded", detail: "dependency unavailable" },
      },
    };
    renderAt("/", fakeApi({ readiness: () => Promise.resolve(degraded) }));
    const readiness = panel("API readiness");
    await within(readiness).findByText("database");
    expect(readiness.querySelector(".kv--lead [data-tone]")).toHaveAttribute("data-tone", "warn");
    expect(within(readiness).queryByRole("alert")).toBeNull();
    expect(within(panel("Scheduler")).getAllByText("dependency unavailable")[0]).toBeVisible();
  });

  it("shows empty states for an empty database", async () => {
    const neverRun: ReadinessResponse = {
      ...READY,
      components: { ...READY.components, scheduler: { status: "disabled" } },
    };
    renderAt(
      "/",
      fakeApi({
        readiness: () => Promise.resolve(neverRun),
        attempts: () => Promise.resolve(page([])),
        scheduledGroups: () => Promise.resolve(page([])),
        reportSummaries: () => Promise.resolve(page([])),
      }),
    );
    expect(await within(panel("Pipeline")).findByText("No scheduled jobs have been recorded yet.")).toBeVisible();
    expect(await within(panel("Recent jobs")).findByText("No job attempts have been recorded yet.")).toBeVisible();
    expect(within(panel("Recent failures and skips")).getByText("No failed or skipped attempts are recorded.")).toBeVisible();
    expect(within(panel("Reports")).getByText("No reports have been stored yet.")).toBeVisible();
    expect(within(panel("Scheduler")).getByText("No scheduled attempt has been recorded against this database.")).toBeVisible();
  });

  it("shows loading states while the API has not answered", () => {
    renderAt(
      "/",
      fakeApi({
        readiness: pending,
        attempts: pending,
        scheduledGroups: pending,
        reportSummaries: pending,
      }),
    );
    for (const name of ["Pipeline", "API readiness", "Recent jobs", "Reports", "Recent failures and skips"]) {
      expect(within(panel(name)).getByRole("status")).toHaveTextContent("Loading");
    }
  });

  it("shows an API refusal and a server error per panel, and retries", async () => {
    const user = userEvent.setup();
    const reportSummaries = vi
      .fn<() => Promise<Page<ReturnType<typeof summary>>>>()
      .mockRejectedValueOnce(
        new ApiError("http", "/research/report-summaries", "The API answered 500 for /research/report-summaries.", 500, "req-42"),
      )
      .mockResolvedValue(page([summary()]));
    const attempts = vi.fn(() =>
      Promise.reject(
        new ApiError(
          "http",
          "/operations/attempts",
          "The API refused the request (invalid_filter): status must be one of RUNNING, SUCCEEDED, FAILED, SKIPPED",
          422,
          null,
          "invalid_filter",
        ),
      ),
    );
    renderAt("/", fakeApi({ reportSummaries, attempts }));

    const alert = await within(panel("Reports")).findByRole("alert");
    expect(alert).toHaveTextContent("The API answered 500");
    expect(alert).toHaveTextContent("req-42");
    expect(await within(panel("Recent jobs")).findByRole("alert")).toHaveTextContent("invalid_filter");
    // The rest of the page still renders.
    expect(await within(panel("Pipeline")).findByText("Scheduled-time grouping")).toBeVisible();

    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await within(panel("Reports")).findByRole("table")).toBeVisible();
  });
});
