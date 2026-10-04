import { useCallback, useId, useState } from "react";
import { ENDPOINTS } from "../api/paths";
import {
  COLLECTION_OUTCOMES,
  ISSUE_KINDS,
  ISSUE_SEVERITIES,
  type CollectionOutcome,
  type CollectionRunView,
  type IssueKind,
  type IssueSeverity,
  type MarketSeriesView,
  type Page,
  type QualityIssueView,
} from "../api/types";
import { FilterSelect, Pager } from "../components/Controls";
import { CollectionRunsTable, QualityIssuesTable, SeriesDetails } from "../components/MarketData";
import { Panel } from "../components/Panel";
import { ResourceView } from "../components/ResourceView";
import { EmptyState } from "../components/States";
import { useCursorPages } from "../hooks/useCursorPages";
import { useResource, type Loader } from "../hooks/useResource";
import { MARKET_DATA_PAGE_SIZE, SERIES_PICKER_PAGE_SIZE } from "./limits";

/** A cursor-history scope: the exact series strings plus the panel's filters. */
function scopeOf(row: MarketSeriesView, ...filters: string[]): string {
  return JSON.stringify([row.series.exchange, row.series.symbol, row.series.timeframe, ...filters]);
}

function label(row: MarketSeriesView): string {
  return `${row.series.exchange} ${row.series.symbol} ${row.series.timeframe}`;
}

/**
 * Pick one series from the list the backend returned. The options are those
 * rows; the selection is the row object itself, so the triple sent on is
 * exactly the backend's - nothing is typed, trimmed or normalised.
 */
function SeriesPicker({
  selected,
  onSelect,
}: {
  selected: MarketSeriesView | null;
  onSelect: (row: MarketSeriesView | null) => void;
}) {
  const id = useId();
  const pages = useCursorPages("series-picker");
  const { cursor } = pages;
  const loader = useCallback<Loader<Page<MarketSeriesView>>>(
    (api, signal) => api.marketSeries({ limit: SERIES_PICKER_PAGE_SIZE, cursor }, signal),
    [cursor],
  );
  const [series, reload] = useResource(loader);

  return (
    <Panel
      title="Series"
      source={ENDPOINTS.marketSeries}
      footer={
        <Pager
          pages={pages}
          nextCursor={series.state === "ready" ? series.data.next_cursor : null}
          disabled={series.state === "loading"}
        />
      }
    >
      <ResourceView resource={series} what="market series" onRetry={reload}>
        {(page) => {
          if (page.items.length === 0) {
            return <EmptyState>No market series are configured or stored.</EmptyState>;
          }
          // Match on the exact triple; the selected row may sit on another page.
          const index = selected
            ? page.items.findIndex((row) => scopeOf(row) === scopeOf(selected))
            : -1;
          return (
            <span className="filter picker">
              <label htmlFor={id}>Series</label>
              <select
                id={id}
                className="filter__select"
                value={selected === null ? "" : index >= 0 ? String(index) : "selected"}
                onChange={(event) => {
                  const value = event.target.value;
                  if (value === "") onSelect(null);
                  else if (value !== "selected") onSelect(page.items[Number(value)] ?? null);
                }}
              >
                <option value="">Choose a series</option>
                {selected !== null && index < 0 && <option value="selected">{label(selected)}</option>}
                {page.items.map((row, position) => (
                  <option key={scopeOf(row)} value={String(position)}>
                    {label(row)}
                  </option>
                ))}
              </select>
            </span>
          );
        }}
      </ResourceView>
    </Panel>
  );
}

function CollectionRunsPanel({ row }: { row: MarketSeriesView }) {
  const [outcome, setOutcome] = useState<CollectionOutcome | "">("");
  const pages = useCursorPages(scopeOf(row, outcome));
  const { cursor } = pages;
  const loader = useCallback<Loader<Page<CollectionRunView>>>(
    (api, signal) =>
      api.collectionRuns(
        {
          series: row.series,
          outcomes: outcome ? [outcome] : undefined,
          limit: MARKET_DATA_PAGE_SIZE,
          cursor,
        },
        signal,
      ),
    [row, outcome, cursor],
  );
  const [runs, reload] = useResource(loader);

  return (
    <Panel
      title="Collection runs"
      source={ENDPOINTS.collectionRuns}
      actions={
        <div className="filters" role="group" aria-label="Filters">
          <FilterSelect
            label="Outcome"
            value={outcome}
            options={COLLECTION_OUTCOMES}
            onChange={setOutcome}
            describe={(option) => option}
          />
        </div>
      }
      footer={
        <Pager
          pages={pages}
          nextCursor={runs.state === "ready" ? runs.data.next_cursor : null}
          disabled={runs.state === "loading"}
        />
      }
    >
      <ResourceView resource={runs} what="collection runs" onRetry={reload}>
        {(page) =>
          page.items.length === 0 ? (
            <EmptyState>
              {outcome
                ? "No collection runs with this outcome are recorded for this series."
                : "No collection runs are recorded for this series."}
            </EmptyState>
          ) : (
            <CollectionRunsTable rows={page.items} />
          )
        }
      </ResourceView>
    </Panel>
  );
}

function QualityIssuesPanel({ row }: { row: MarketSeriesView }) {
  const [kind, setKind] = useState<IssueKind | "">("");
  const [severity, setSeverity] = useState<IssueSeverity | "">("");
  const pages = useCursorPages(scopeOf(row, kind, severity));
  const { cursor } = pages;
  const loader = useCallback<Loader<Page<QualityIssueView>>>(
    (api, signal) =>
      api.qualityIssues(
        {
          series: row.series,
          kinds: kind ? [kind] : undefined,
          severities: severity ? [severity] : undefined,
          limit: MARKET_DATA_PAGE_SIZE,
          cursor,
        },
        signal,
      ),
    [row, kind, severity, cursor],
  );
  const [issues, reload] = useResource(loader);

  return (
    <Panel
      title="Recorded quality issues"
      source={ENDPOINTS.qualityIssues}
      actions={
        <div className="filters" role="group" aria-label="Filters">
          <FilterSelect label="Kind" value={kind} options={ISSUE_KINDS} onChange={setKind} describe={(option) => option} />
          <FilterSelect
            label="Severity"
            value={severity}
            options={ISSUE_SEVERITIES}
            onChange={setSeverity}
            describe={(option) => option}
          />
        </div>
      }
      footer={
        <Pager
          pages={pages}
          nextCursor={issues.state === "ready" ? issues.data.next_cursor : null}
          disabled={issues.state === "loading"}
        />
      }
    >
      <ResourceView resource={issues} what="recorded quality issues" onRetry={reload}>
        {(page) =>
          page.items.length === 0 ? (
            <EmptyState>
              {kind || severity
                ? "No recorded issues match these filters for this series."
                : "No quality issues are recorded for this series."}
            </EmptyState>
          ) : (
            <QualityIssuesTable rows={page.items} />
          )
        }
      </ResourceView>
    </Panel>
  );
}

/**
 * One series at a time: its stored facts, its collection history and its
 * recorded issues - each read from the backend, none judged here.
 */
export function MarketDataPage() {
  const [selected, setSelected] = useState<MarketSeriesView | null>(null);

  return (
    <div className="page">
      <header className="page__head">
        <h1 className="page__title">Market Data</h1>
        <p className="page__lede">
          The collection history and recorded data-quality issues of one market series. Read-only.
        </p>
      </header>
      <SeriesPicker selected={selected} onSelect={setSelected} />
      {selected === null ? (
        <Panel title="Selected series">
          <EmptyState>Choose a series to see its collection runs and recorded issues.</EmptyState>
        </Panel>
      ) : (
        <>
          <Panel title="Selected series" source={ENDPOINTS.marketSeries}>
            <SeriesDetails row={selected} />
          </Panel>
          {/* Keyed by the series, so a new selection starts each panel afresh. */}
          <CollectionRunsPanel key={`runs-${scopeOf(selected)}`} row={selected} />
          <QualityIssuesPanel key={`issues-${scopeOf(selected)}`} row={selected} />
        </>
      )}
    </div>
  );
}
