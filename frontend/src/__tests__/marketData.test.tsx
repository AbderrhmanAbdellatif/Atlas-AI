import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type {
  CollectionRunsQuery,
  MarketSeriesQuery,
  QualityIssuesQuery,
} from "../api/client";
import { ApiError } from "../api/http";
import type { MarketSeriesView } from "../api/types";
import { ASSETS_PAGE_SIZE, MARKET_DATA_PAGE_SIZE } from "../pages/limits";
import {
  BARE_ROW,
  fakeApi,
  HIDDEN_TEXT,
  issueRow,
  MARKET_SUMMARY,
  page,
  pending,
  renderAt,
  runRow,
  seriesRow,
} from "../test/fakeApi";

const CURSOR_A = "eyJ2IjoxLCJlIjoibWFya2V0LXNlcmllcyJ9";
const CURSOR_B = "opaque/+=cursor_two%";

function region(name: string) {
  return screen.getByRole("region", { name });
}

function rowsOf(table: HTMLElement) {
  return within(table).getAllByRole("row").slice(1);
}

async function settled(): Promise<void> {
  await waitFor(() => expect(screen.queryAllByRole("status")).toHaveLength(0));
}

function expectNothingHidden(): void {
  const text = document.body.innerHTML;
  for (const value of HIDDEN_TEXT) expect(text).not.toContain(value);
  expect(document.body.textContent ?? "").not.toMatch(
    /\b(tracked|healthy|unhealthy|resolved|unresolved|open issue|coverage quality|gap detected)\b/i,
  );
}

describe("Dashboard - Market series tile", () => {
  it("shows the stored and configured counts and the latest outcome badges", async () => {
    renderAt("/");
    const tile = region("Market series");
    expect(await within(tile).findByText("Configured series")).toBeVisible();
    expect(within(tile).getByText("(API settings)")).toBeVisible();
    const values = within(tile).getAllByRole("definition").map((cell) => cell.textContent);
    expect(values).toEqual(["2 (API settings)", "1", "3", "4"]);
    const badges = within(tile).getByLabelText("Latest collection outcomes");
    expect(within(badges).getByText("1 unfinished")).toHaveAttribute("data-status", "unfinished");
    expect(within(badges).getByText("0 failed")).toBeVisible();
    expectNothingHidden();
  });

  it("shows zero facts as zeros, not as a judgement", async () => {
    renderAt(
      "/",
      fakeApi({
        marketSummary: () =>
          Promise.resolve({
            ...MARKET_SUMMARY,
            configured_series: 0,
            series_with_candles: 0,
            series_with_collection_runs: 0,
            persisted_markets: 0,
            latest_collection_outcomes: { succeeded: 0, partial: 0, failed: 0, unfinished: 0 },
          }),
      }),
    );
    const tile = region("Market series");
    await within(tile).findByText("Configured series");
    expect(within(tile).getAllByRole("definition").map((cell) => cell.textContent)).toEqual([
      "0 (API settings)", "0", "0", "0",
    ]);
  });

  it("shows loading and an error with retry", async () => {
    const user = userEvent.setup();
    const marketSummary = vi
      .fn<() => Promise<typeof MARKET_SUMMARY>>()
      .mockRejectedValueOnce(new ApiError("http", "/operations/market-summary", "The API answered 500 for /operations/market-summary.", 500, "req-9"))
      .mockResolvedValue(MARKET_SUMMARY);
    const { unmount } = renderAt("/", fakeApi({ marketSummary: pending }));
    expect(within(region("Market series")).getByRole("status")).toHaveTextContent("Loading market series");
    unmount();
    renderAt("/", fakeApi({ marketSummary }));
    const alert = await within(region("Market series")).findByRole("alert");
    expect(alert).toHaveTextContent("req-9");
    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await within(region("Market series")).findByText("Configured series")).toBeVisible();
  });
});

describe("Assets page", () => {
  it("shows every approved field as the backend sent it", async () => {
    renderAt("/assets");
    const table = await within(region("Market series")).findByRole("table");
    expect(within(table).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual([
      "Exchange", "Symbol", "Timeframe", "Configured", "Stored market", "Candle coverage",
      "Latest collection", "Latest recorded issue",
    ]);
    const [full, bare] = rowsOf(table) as [HTMLElement, HTMLElement];
    const cells = (row: HTMLElement) => within(row).getAllByRole("cell");

    expect(cells(full).slice(0, 4).map((cell) => cell.textContent)).toEqual([
      "binance", "BTC/USDT", "1h", "Yes",
    ]);
    expect(cells(full)[4]).toHaveTextContent("BTC / USDT, spot");
    expect(cells(full)[4]).toHaveTextContent("Exchange flag: active");
    expect(cells(full)[5]).toHaveTextContent("4 stored");
    expect(cells(full)[5]).toHaveTextContent("oldest 2026-09-01 00:00 UTC");
    expect(cells(full)[5]).toHaveTextContent("newest 2026-09-01 09:00 UTC");
    const outcome = within(cells(full)[6] as HTMLElement).getByText("unfinished");
    expect(outcome).toHaveAttribute("data-status", "unfinished");
    expect(cells(full)[6]).toHaveTextContent("fetched 10, stored 9, duplicates 1, pages 2");
    expect(cells(full)[7]).toHaveTextContent("missing_interval");
    expect(cells(full)[7]).toHaveTextContent("warning");

    // Exact strings, as sent: the padded exchange and 1M are not normalised.
    expect(cells(bare).slice(0, 4).map((cell) => cell.textContent)).toEqual([
      " binance", "eth/usdt", "1M", "No",
    ]);
    expect(cells(bare)[4]).toHaveTextContent("no stored market");
    expect(cells(bare)[5]).toHaveTextContent("no stored candles");
    expect(cells(bare)[6]).toHaveTextContent("never collected");
    expect(cells(bare)[7]).toHaveTextContent("none recorded");
    expectNothingHidden();
  });

  it("shows the outcome the backend sent, without recomputing it", async () => {
    // finished_at is null, but the backend says succeeded: the UI must say so too.
    const odd = seriesRow({
      latest_collection: { ...seriesRow().latest_collection!, outcome: "succeeded", finished_at: null },
    });
    renderAt("/assets", fakeApi({ marketSeries: () => Promise.resolve(page([odd])) }));
    const table = await within(region("Market series")).findByRole("table");
    expect(within(table).getByText("succeeded")).toHaveAttribute("data-status", "succeeded");
    expect(within(table).queryByText("unfinished")).toBeNull();
  });

  it("filters configured Yes/No through the backend and starts again at page 1", async () => {
    const user = userEvent.setup();
    const marketSeries = vi.fn((query: MarketSeriesQuery) =>
      Promise.resolve(page([seriesRow()], query.cursor ? null : CURSOR_A)),
    );
    renderAt("/assets", fakeApi({ marketSeries }));
    const panel = within(region("Market series"));
    await panel.findByRole("table");
    await user.click(panel.getByRole("button", { name: "Next page" }));
    await panel.findByText("Page 2");
    await user.selectOptions(panel.getByLabelText("Configured"), "false");
    await panel.findByText("Page 1");
    expect(marketSeries).toHaveBeenLastCalledWith(
      { configured: false, limit: ASSETS_PAGE_SIZE, cursor: undefined },
      expect.any(AbortSignal),
    );
    await user.selectOptions(panel.getByLabelText("Configured"), "");
    await panel.findByRole("table");
    expect(panel.getByText("Page 1")).toBeVisible();
    expect(marketSeries).toHaveBeenLastCalledWith(
      { configured: undefined, limit: ASSETS_PAGE_SIZE, cursor: undefined },
      expect.any(AbortSignal),
    );
    expect(marketSeries.mock.calls.filter(([query]) => query.cursor === CURSOR_A)).toHaveLength(1);
  });

  it("pages forward and back with the cursors exactly as issued", async () => {
    const user = userEvent.setup();
    const marketSeries = vi.fn((query: MarketSeriesQuery) =>
      Promise.resolve(
        query.cursor === undefined
          ? page([seriesRow()], CURSOR_A)
          : query.cursor === CURSOR_A
            ? page([BARE_ROW], CURSOR_B)
            : page([seriesRow({ series: { exchange: "kraken", symbol: "X/Y", timeframe: "1d" } })], null),
      ),
    );
    renderAt("/assets", fakeApi({ marketSeries }));
    const panel = within(region("Market series"));
    await panel.findByText("binance");
    await user.click(panel.getByRole("button", { name: "Next page" }));
    await panel.findByText(" binance", { normalizer: (text) => text });
    await user.click(panel.getByRole("button", { name: "Next page" }));
    await panel.findByText("kraken");
    await user.click(panel.getByRole("button", { name: "Previous page" }));
    await panel.findByText(" binance", { normalizer: (text) => text });
    expect(marketSeries.mock.calls.map(([query]) => query.cursor)).toEqual([
      undefined, CURSOR_A, CURSOR_B, CURSOR_A,
    ]);
  });

  it("shows empty, filtered-empty, loading and error states", async () => {
    const user = userEvent.setup();
    const { unmount } = renderAt("/assets", fakeApi({ marketSeries: pending }));
    expect(within(region("Market series")).getByRole("status")).toHaveTextContent("Loading market series");
    unmount();
    const second = renderAt("/assets", fakeApi({ marketSeries: () => Promise.resolve(page([])) }));
    const panel = within(region("Market series"));
    expect(await panel.findByText("No market series are configured or stored.")).toBeVisible();
    await user.selectOptions(panel.getByLabelText("Configured"), "true");
    expect(await panel.findByText("No market series match this filter.")).toBeVisible();
    second.unmount();
    renderAt(
      "/assets",
      fakeApi({
        marketSeries: () =>
          Promise.reject(new ApiError("http", "/operations/market-series",
            "The API refused the request (invalid_cursor): the cursor is malformed", 422, null, "invalid_cursor")),
      }),
    );
    expect(await within(region("Market series")).findByRole("alert")).toHaveTextContent("invalid_cursor");
  });
});

describe("Market Data page", () => {
  const ROW_A = seriesRow();
  const ROW_B = BARE_ROW;

  async function choose(user: ReturnType<typeof userEvent.setup>, row: MarketSeriesView) {
    const picker = within(region("Series"));
    const select = await picker.findByLabelText("Series");
    const option = within(select).getAllByRole("option").find(
      (candidate) => candidate.textContent === `${row.series.exchange} ${row.series.symbol} ${row.series.timeframe}`,
    );
    if (!option) throw new Error("series not offered");
    await user.selectOptions(select, option);
  }

  it("offers only the backend's series, with no free-text input", async () => {
    renderAt("/market-data", fakeApi({ marketSeries: () => Promise.resolve(page([ROW_A, ROW_B])) }));
    const select = await within(region("Series")).findByLabelText("Series");
    expect(within(select).getAllByRole("option").map((option) => option.textContent)).toEqual([
      "Choose a series", "binance BTC/USDT 1h", " binance eth/usdt 1M",
    ]);
    expect(document.querySelector("input, textarea, [contenteditable]")).toBeNull();
    expect(screen.getByText("Choose a series to see its collection runs and recorded issues.")).toBeVisible();
  });

  it("sends the selected triple exactly as the backend returned it", async () => {
    const user = userEvent.setup();
    const collectionRuns = vi.fn((_query: CollectionRunsQuery) => Promise.resolve(page([runRow()])));
    const qualityIssues = vi.fn((_query: QualityIssuesQuery) => Promise.resolve(page([issueRow()])));
    renderAt(
      "/market-data",
      fakeApi({ marketSeries: () => Promise.resolve(page([ROW_A, ROW_B])), collectionRuns, qualityIssues }),
    );
    await choose(user, ROW_B);
    await within(region("Collection runs")).findByRole("table");
    await within(region("Recorded quality issues")).findByRole("table");
    expect(collectionRuns).toHaveBeenLastCalledWith(
      { series: ROW_B.series, outcomes: undefined, limit: MARKET_DATA_PAGE_SIZE, cursor: undefined },
      expect.any(AbortSignal),
    );
    const sent = collectionRuns.mock.calls.at(-1)?.[0].series;
    expect(sent).toEqual({ exchange: " binance", symbol: "eth/usdt", timeframe: "1M" });
    expect(qualityIssues.mock.calls.at(-1)?.[0].series).toEqual(ROW_B.series);
  });

  it("shows the selected series' stored facts, labelled as recorded", async () => {
    const user = userEvent.setup();
    renderAt("/market-data");
    await choose(user, ROW_A);
    const details = within(region("Selected series"));
    expect(details.getByText("Latest recorded issue")).toBeVisible();
    expect(details.getByText("Configured")).toBeVisible();
    expect(details.getByText("4 stored")).toBeVisible();
    expect(details.getByText("unfinished")).toHaveAttribute("data-status", "unfinished");
    await within(region("Collection runs")).findByRole("table");
    await settled();
    expectNothingHidden();
  });

  it("shows run and issue fields as sent, with no detail or context", async () => {
    const user = userEvent.setup();
    renderAt("/market-data");
    await choose(user, ROW_A);
    const runs = await within(region("Collection runs")).findByRole("table");
    expect(within(runs).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual([
      "Outcome", "Started", "Finished", "Requested since", "Fetched", "Stored", "Duplicates",
      "Pages", "Error code", "Source",
    ]);
    const [failed, unfinished] = rowsOf(runs) as [HTMLElement, HTMLElement];
    expect(within(failed).getByText("failed")).toHaveAttribute("data-status", "failed");
    expect(within(failed).getByText("market_data_unavailable")).toBeVisible();
    expect(within(failed).getByText("ccxt")).toBeVisible();
    expect(within(unfinished).getByText("unfinished")).toHaveAttribute("data-status", "unfinished");

    const issues = await within(region("Recorded quality issues")).findByRole("table");
    expect(within(issues).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual([
      "Kind", "Severity", "Detected", "Interval", "Recorded by run started",
    ]);
    expect(within(issues).getByText("out_of_order")).toBeVisible();
    expect(within(issues).getByText("rejected")).toHaveAttribute("data-status", "rejected");
    await settled();
    expectNothingHidden();
  });

  it("filters runs by outcome and issues by kind and severity through the backend", async () => {
    const user = userEvent.setup();
    const collectionRuns = vi.fn((_query: CollectionRunsQuery) => Promise.resolve(page([runRow()])));
    const qualityIssues = vi.fn((_query: QualityIssuesQuery) => Promise.resolve(page([issueRow()])));
    renderAt("/market-data", fakeApi({ collectionRuns, qualityIssues }));
    await choose(user, ROW_A);
    const runs = within(region("Collection runs"));
    await runs.findByRole("table");
    await user.selectOptions(runs.getByLabelText("Outcome"), "unfinished");
    await waitFor(() =>
      expect(collectionRuns.mock.calls.at(-1)?.[0].outcomes).toEqual(["unfinished"]),
    );
    const issues = within(region("Recorded quality issues"));
    await issues.findByRole("table");
    await user.selectOptions(issues.getByLabelText("Kind"), "stale_series");
    await user.selectOptions(issues.getByLabelText("Severity"), "warning");
    await waitFor(() => {
      const last = qualityIssues.mock.calls.at(-1)?.[0];
      expect(last?.kinds).toEqual(["stale_series"]);
      expect(last?.severities).toEqual(["warning"]);
    });
  });

  it("starts run and issue paging again when the series changes, and on A -> B -> A", async () => {
    const user = userEvent.setup();
    const collectionRuns = vi.fn((query: CollectionRunsQuery) =>
      Promise.resolve(page([runRow()], query.cursor ? null : CURSOR_A)),
    );
    const qualityIssues = vi.fn((query: QualityIssuesQuery) =>
      Promise.resolve(page([issueRow()], query.cursor ? null : CURSOR_B)),
    );
    renderAt(
      "/market-data",
      fakeApi({ marketSeries: () => Promise.resolve(page([ROW_A, ROW_B])), collectionRuns, qualityIssues }),
    );
    await choose(user, ROW_A);
    const runs = () => within(region("Collection runs"));
    const issues = () => within(region("Recorded quality issues"));
    await runs().findByRole("table");
    await user.click(runs().getByRole("button", { name: "Next page" }));
    await runs().findByText("Page 2");
    await issues().findByRole("table");
    await user.click(issues().getByRole("button", { name: "Next page" }));
    await issues().findByText("Page 2");

    await choose(user, ROW_B);
    await runs().findByRole("table");
    expect(runs().getByText("Page 1")).toBeVisible();
    expect(issues().getByText("Page 1")).toBeVisible();
    await choose(user, ROW_A);
    await runs().findByRole("table");
    expect(runs().getByText("Page 1")).toBeVisible();
    expect(issues().getByText("Page 1")).toBeVisible();
    expect(collectionRuns.mock.calls.at(-1)?.[0]).toMatchObject({ series: ROW_A.series, cursor: undefined });
    expect(collectionRuns.mock.calls.filter(([query]) => query.cursor === CURSOR_A)).toHaveLength(1);
    expect(qualityIssues.mock.calls.filter(([query]) => query.cursor === CURSOR_B)).toHaveLength(1);
  });

  it("starts run paging again on an outcome round trip: All -> Next -> failed -> All", async () => {
    const user = userEvent.setup();
    const collectionRuns = vi.fn((query: CollectionRunsQuery) =>
      Promise.resolve(page([runRow()], query.cursor ? null : CURSOR_A)),
    );
    renderAt("/market-data", fakeApi({ collectionRuns }));
    await choose(user, ROW_A);
    const runs = within(region("Collection runs"));
    await runs.findByRole("table");
    await user.click(runs.getByRole("button", { name: "Next page" }));
    await runs.findByText("Page 2");
    await user.selectOptions(runs.getByLabelText("Outcome"), "failed");
    await runs.findByText("Page 1");
    await user.selectOptions(runs.getByLabelText("Outcome"), "");
    await runs.findByRole("table");
    expect(runs.getByText("Page 1")).toBeVisible();
    expect(collectionRuns.mock.calls.at(-1)?.[0]).toMatchObject({ outcomes: undefined, cursor: undefined });
  });

  it("starts issue paging again on a kind round trip: All -> Next -> kind -> All", async () => {
    const user = userEvent.setup();
    const qualityIssues = vi.fn((query: QualityIssuesQuery) =>
      Promise.resolve(page([issueRow()], query.cursor ? null : CURSOR_B)),
    );
    renderAt("/market-data", fakeApi({ qualityIssues }));
    await choose(user, ROW_A);
    const issues = within(region("Recorded quality issues"));
    await issues.findByRole("table");
    await user.click(issues.getByRole("button", { name: "Next page" }));
    await issues.findByText("Page 2");
    await user.selectOptions(issues.getByLabelText("Kind"), "missing_interval");
    await issues.findByText("Page 1");
    await user.selectOptions(issues.getByLabelText("Kind"), "");
    await issues.findByRole("table");
    expect(issues.getByText("Page 1")).toBeVisible();
    expect(qualityIssues.mock.calls.at(-1)?.[0]).toMatchObject({ kinds: undefined, cursor: undefined });
  });

  it("shows empty and error states for the panels", async () => {
    const user = userEvent.setup();
    renderAt(
      "/market-data",
      fakeApi({
        collectionRuns: () => Promise.resolve(page([])),
        qualityIssues: () =>
          Promise.reject(new ApiError("network", "/operations/quality-issues", "Could not reach the API at /operations/quality-issues.")),
      }),
    );
    await choose(user, ROW_A);
    expect(await within(region("Collection runs")).findByText("No collection runs are recorded for this series.")).toBeVisible();
    expect(await within(region("Recorded quality issues")).findByRole("alert")).toHaveTextContent("Could not reach the API");
  });
});
