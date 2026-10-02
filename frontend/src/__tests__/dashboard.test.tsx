import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "../api/http";
import type { ReadinessResponse } from "../api/types";
import { DASHBOARD_REPORT_LIMIT } from "../pages/DashboardPage";
import { fakeApi, pending, READY, renderAt, REPORT } from "../test/fakeApi";

function panel(name: string) {
  return screen.getByRole("region", { name });
}

describe("dashboard", () => {
  it("renders backend readiness, scheduler state and reports", async () => {
    renderAt("/");

    const readiness = panel("API readiness");
    expect(await within(readiness).findByText("v0.1.0")).toBeVisible();
    for (const component of ["database", "scheduler", "telegram", "llm"]) {
      expect(within(readiness).getByText(component)).toBeVisible();
    }

    const scheduler = panel("Scheduler");
    expect(within(scheduler).getByText("SUCCEEDED")).toBeVisible();
    expect(within(scheduler).getByText("4 min ago")).toBeVisible();

    const reports = panel("Reports");
    const table = await within(reports).findByRole("table");
    expect(within(table).getByText("research_summary")).toBeVisible();
    expect(within(table).getByText("verified")).toBeVisible();
    expect(within(table).getByText("2026-09-30 00:05 UTC")).toBeVisible();
  });

  it("draws the four pipeline stages in order", () => {
    renderAt("/");
    const pipeline = screen.getByRole("list", { name: "Research pipeline" });
    const stages = within(pipeline).getAllByRole("listitem");
    expect(stages.map((stage) => stage.querySelector(".pipeline__name")?.textContent)).toEqual([
      "Collection",
      "Research",
      "Report",
      "Delivery",
    ]);
  });

  it("shows the latest scheduler attempt under the pipeline", async () => {
    renderAt("/");
    const pipeline = panel("Pipeline");
    expect(await within(pipeline).findByText(/4 min ago/)).toBeVisible();
  });

  it("requests a bounded page of reports", async () => {
    const reports = vi.fn(() => Promise.resolve([REPORT]));
    renderAt("/", fakeApi({ reports }));
    await screen.findByRole("table");
    expect(reports).toHaveBeenCalledWith(DASHBOARD_REPORT_LIMIT, expect.any(AbortSignal));
  });

  it("shows a loading state while the API has not answered", () => {
    renderAt("/", fakeApi({ readiness: pending, reports: pending }));
    expect(within(panel("API readiness")).getByRole("status")).toHaveTextContent(
      "Loading readiness",
    );
    expect(within(panel("Scheduler")).getByRole("status")).toBeVisible();
    expect(within(panel("Reports")).getByRole("status")).toHaveTextContent("Loading reports");
  });

  it("shows the API error, its request id, and retries on request", async () => {
    const user = userEvent.setup();
    const readiness = vi
      .fn<() => Promise<ReadinessResponse>>()
      .mockRejectedValueOnce(
        new ApiError("http", "/health/ready", "The API answered 500 for /health/ready.", 500, "req-42"),
      )
      .mockResolvedValue(READY);
    renderAt("/", fakeApi({ readiness }));

    const alert = await within(panel("API readiness")).findByRole("alert");
    expect(alert).toHaveTextContent("The API answered 500 for /health/ready.");
    expect(alert).toHaveTextContent("req-42");

    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await within(panel("API readiness")).findByText("v0.1.0")).toBeVisible();
  });

  it("shows a network failure without hiding the rest of the page", async () => {
    renderAt(
      "/",
      fakeApi({
        reports: () =>
          Promise.reject(new ApiError("network", "/research/reports", "Could not reach the API at /research/reports.")),
      }),
    );
    expect(await within(panel("Reports")).findByRole("alert")).toHaveTextContent(
      "Could not reach the API",
    );
    expect(await within(panel("API readiness")).findByText("v0.1.0")).toBeVisible();
  });

  it("shows an empty state when no report is stored", async () => {
    renderAt("/", fakeApi({ reports: () => Promise.resolve([]) }));
    expect(await within(panel("Reports")).findByText("No reports have been stored yet.")).toBeVisible();
    expect(within(panel("Reports")).queryByRole("table")).toBeNull();
  });

  it("shows a never-run scheduler as disabled, not as failed", async () => {
    const neverRun: ReadinessResponse = {
      ...READY,
      components: { ...READY.components, scheduler: { status: "disabled" } },
    };
    renderAt("/", fakeApi({ readiness: () => Promise.resolve(neverRun) }));
    const scheduler = panel("Scheduler");
    expect(
      await within(scheduler).findByText("No scheduled attempt has been recorded against this database."),
    ).toBeVisible();
    expect(within(scheduler).getByText("disabled")).toHaveAttribute("data-tone", "idle");
  });

  it("renders a degraded readiness body as a reading, not an error", async () => {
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
    const overall = readiness.querySelector(".kv--lead [data-tone]");
    expect(overall).toHaveTextContent("degraded");
    expect(overall).toHaveAttribute("data-tone", "warn");
    expect(within(readiness).getByText("error")).toHaveAttribute("data-tone", "fail");
    expect(within(readiness).queryByRole("alert")).toBeNull();
  });

  it("marks data the backend cannot serve yet as unavailable, not as zero", () => {
    renderAt("/");
    for (const name of ["Tracked assets", "Recent jobs", "Recent failures and skips"]) {
      const region = panel(name);
      expect(within(region).getByText("The backend has no read endpoint for this yet.")).toBeVisible();
      expect(within(region).queryByText(/^0$/)).toBeNull();
    }
  });

  it("flags a hash mismatch reported by the backend", async () => {
    renderAt("/", fakeApi({ reports: () => Promise.resolve([{ ...REPORT, hash_verified: false }]) }));
    expect(await within(panel("Reports")).findByText("mismatch")).toHaveAttribute("data-tone", "fail");
  });
});
