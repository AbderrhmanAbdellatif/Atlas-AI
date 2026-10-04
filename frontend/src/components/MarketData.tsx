import type {
  CandleCoverageView,
  CollectionOutcomeView,
  CollectionRunView,
  LatestIssueView,
  MarketSeriesView,
  MarketSummaryView,
  QualityIssueView,
  StoredMarketView,
} from "../api/types";
import { formatUtc } from "../format";
import { DataTable, type Column } from "./DataTable";
import { StatusBadge } from "./StatusBadge";

/**
 * Market-data display. Every value is a field the backend sent, shown as it
 * was sent: nothing here decides whether a series is fresh, complete or
 * good, and no price or volume exists to show.
 */

export function SeriesName({ series }: { series: MarketSeriesView["series"] }) {
  return (
    <span className="series">
      <span>{series.exchange}</span> <strong>{series.symbol}</strong> <span>{series.timeframe}</span>
    </span>
  );
}

export function ConfiguredCell({ configured }: { configured: boolean }) {
  return <span>{configured ? "Yes" : "No"}</span>;
}

export function StoredMarketCell({ market }: { market: StoredMarketView | null }) {
  if (market === null) return <span className="muted">no stored market</span>;
  return (
    <span className="stack">
      <span>
        {market.base} / {market.quote}, {market.market_type}
      </span>
      <span className="muted">
        Exchange flag: {market.active_on_exchange ? "active" : "inactive"}
      </span>
    </span>
  );
}

export function CandleCoverageCell({ candles }: { candles: CandleCoverageView }) {
  if (candles.count === 0) return <span className="muted">no stored candles</span>;
  return (
    <span className="stack">
      <span>{candles.count} stored</span>
      <span className="muted">oldest {formatUtc(candles.oldest_open_time)}</span>
      <span className="muted">newest {formatUtc(candles.newest_open_time)}</span>
    </span>
  );
}

export function CollectionOutcomeCell({ run }: { run: CollectionOutcomeView | null }) {
  if (run === null) return <span className="muted">never collected</span>;
  return (
    <span className="stack">
      <StatusBadge status={run.outcome} label={run.outcome} />
      <span className="muted">started {formatUtc(run.started_at)}</span>
      <span className="muted">finished {formatUtc(run.finished_at)}</span>
      <span className="muted">
        fetched {run.candles_fetched}, stored {run.candles_stored}, duplicates{" "}
        {run.duplicates_skipped}, pages {run.pages_fetched}
      </span>
      {run.error_code && <code>{run.error_code}</code>}
    </span>
  );
}

export function LatestRecordedIssueCell({ issue }: { issue: LatestIssueView | null }) {
  if (issue === null) return <span className="muted">none recorded</span>;
  return (
    <span className="stack">
      <code>{issue.kind}</code>
      <StatusBadge status={issue.severity} label={issue.severity} />
      <span className="muted">detected {formatUtc(issue.detected_at)}</span>
      {issue.open_time && <span className="muted">interval {formatUtc(issue.open_time)}</span>}
    </span>
  );
}

const SERIES_COLUMNS: Column<MarketSeriesView>[] = [
  { key: "exchange", header: "Exchange", render: (row) => row.series.exchange },
  { key: "symbol", header: "Symbol", render: (row) => row.series.symbol },
  { key: "timeframe", header: "Timeframe", render: (row) => row.series.timeframe },
  { key: "configured", header: "Configured", render: (row) => <ConfiguredCell configured={row.configured} /> },
  { key: "market", header: "Stored market", render: (row) => <StoredMarketCell market={row.market} /> },
  { key: "candles", header: "Candle coverage", render: (row) => <CandleCoverageCell candles={row.candles} /> },
  {
    key: "collection",
    header: "Latest collection",
    render: (row) => <CollectionOutcomeCell run={row.latest_collection} />,
  },
  {
    key: "issue",
    header: "Latest recorded issue",
    render: (row) => <LatestRecordedIssueCell issue={row.latest_recorded_issue} />,
  },
];

function seriesKey(row: { series: MarketSeriesView["series"] }): string {
  return JSON.stringify([row.series.exchange, row.series.symbol, row.series.timeframe]);
}

export function MarketSeriesTable({ rows }: { rows: MarketSeriesView[] }) {
  return (
    <DataTable caption="Market series" columns={SERIES_COLUMNS} rows={rows} rowKey={seriesKey} />
  );
}

/** The selected series' row, as a definition list. The same fields as the Assets table. */
export function SeriesDetails({ row }: { row: MarketSeriesView }) {
  return (
    <dl className="details">
      <div>
        <dt>Series</dt>
        <dd>
          <SeriesName series={row.series} />
        </dd>
      </div>
      <div>
        <dt>Configured</dt>
        <dd>
          <ConfiguredCell configured={row.configured} />
        </dd>
      </div>
      <div>
        <dt>Stored market</dt>
        <dd>
          <StoredMarketCell market={row.market} />
        </dd>
      </div>
      <div>
        <dt>Candle coverage</dt>
        <dd>
          <CandleCoverageCell candles={row.candles} />
        </dd>
      </div>
      <div>
        <dt>Latest collection</dt>
        <dd>
          <CollectionOutcomeCell run={row.latest_collection} />
        </dd>
      </div>
      <div>
        <dt>Latest recorded issue</dt>
        <dd>
          <LatestRecordedIssueCell issue={row.latest_recorded_issue} />
        </dd>
      </div>
    </dl>
  );
}

const RUN_COLUMNS: Column<CollectionRunView>[] = [
  { key: "outcome", header: "Outcome", render: (row) => <StatusBadge status={row.outcome} label={row.outcome} /> },
  { key: "started", header: "Started", render: (row) => formatUtc(row.started_at) },
  { key: "finished", header: "Finished", render: (row) => formatUtc(row.finished_at) },
  { key: "since", header: "Requested since", render: (row) => formatUtc(row.requested_since) },
  { key: "fetched", header: "Fetched", numeric: true, render: (row) => String(row.candles_fetched) },
  { key: "stored", header: "Stored", numeric: true, render: (row) => String(row.candles_stored) },
  { key: "duplicates", header: "Duplicates", numeric: true, render: (row) => String(row.duplicates_skipped) },
  { key: "pages", header: "Pages", numeric: true, render: (row) => String(row.pages_fetched) },
  { key: "error", header: "Error code", render: (row) => (row.error_code ? <code>{row.error_code}</code> : "—") },
  { key: "source", header: "Source", render: (row) => row.source },
];

export function CollectionRunsTable({ rows }: { rows: CollectionRunView[] }) {
  return (
    <DataTable
      caption="Collection runs, newest first"
      columns={RUN_COLUMNS}
      rows={rows}
      rowKey={(row) => `${row.started_at}|${row.finished_at ?? ""}|${rows.indexOf(row)}`}
    />
  );
}

const ISSUE_COLUMNS: Column<QualityIssueView>[] = [
  { key: "kind", header: "Kind", render: (row) => <code>{row.kind}</code> },
  { key: "severity", header: "Severity", render: (row) => <StatusBadge status={row.severity} label={row.severity} /> },
  { key: "detected", header: "Detected", render: (row) => formatUtc(row.detected_at) },
  { key: "interval", header: "Interval", render: (row) => formatUtc(row.open_time) },
  { key: "run", header: "Recorded by run started", render: (row) => formatUtc(row.collection_started_at) },
];

export function QualityIssuesTable({ rows }: { rows: QualityIssueView[] }) {
  return (
    <DataTable
      caption="Recorded quality issues, newest first"
      columns={ISSUE_COLUMNS}
      rows={rows}
      rowKey={(row) => `${row.detected_at}|${row.kind}|${rows.indexOf(row)}`}
    />
  );
}

/** The dashboard's market-series facts: counts of configured and stored things. */
export function MarketSummaryBody({ data }: { data: MarketSummaryView }) {
  const outcomes = data.latest_collection_outcomes;
  return (
    <>
      <dl className="kv-list">
        <div className="kv">
          <dt className="kv__label">Configured series</dt>
          <dd>
            {data.configured_series} <span className="kv__aside">(API settings)</span>
          </dd>
        </div>
        <div className="kv">
          <dt className="kv__label">With stored candles</dt>
          <dd>{data.series_with_candles}</dd>
        </div>
        <div className="kv">
          <dt className="kv__label">With collection history</dt>
          <dd>{data.series_with_collection_runs}</dd>
        </div>
        <div className="kv">
          <dt className="kv__label">Persisted markets</dt>
          <dd>{data.persisted_markets}</dd>
        </div>
      </dl>
      <p className="outcomes" aria-label="Latest collection outcomes">
        {(["succeeded", "partial", "failed", "unfinished"] as const).map((outcome) => (
          <StatusBadge key={outcome} status={outcome} label={`${outcomes[outcome]} ${outcome}`} />
        ))}
      </p>
    </>
  );
}
