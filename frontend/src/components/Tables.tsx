import type {
  AttemptView,
  DeliveryRollup,
  DeliveryView,
  ReportSummaryView,
} from "../api/types";
import { abbreviate, formatUtc, JOB_TYPE_LABEL } from "../format";
import { DataTable, type Column } from "./DataTable";
import { StatusBadge } from "./StatusBadge";

/** Attempt rows as the backend returned them. No database row id is shown. */
const ATTEMPT_COLUMNS: Column<AttemptView>[] = [
  {
    key: "job",
    header: "Job",
    render: (row) => (
      <span title={row.job_type}>{JOB_TYPE_LABEL[row.job_type] ?? row.job_type}</span>
    ),
  },
  { key: "scheduled", header: "Scheduled for", render: (row) => formatUtc(row.scheduled_for) },
  {
    key: "attempt",
    header: "Attempt",
    numeric: true,
    render: (row) => (row.attempt > 1 ? `${row.attempt} (retry)` : String(row.attempt)),
  },
  { key: "status", header: "Status", render: (row) => <StatusBadge status={row.status} /> },
  {
    key: "error",
    header: "Error class",
    render: (row) => (row.error_class ? <code>{row.error_class}</code> : "—"),
  },
  { key: "started", header: "Started", render: (row) => formatUtc(row.started_at) },
  { key: "finished", header: "Finished", render: (row) => formatUtc(row.finished_at) },
];

export function AttemptsTable({ rows, caption }: { rows: AttemptView[]; caption: string }) {
  return (
    <DataTable
      caption={caption}
      columns={ATTEMPT_COLUMNS}
      rows={rows}
      rowKey={(row) => row.job_attempt_id}
    />
  );
}

const ROLLUP_ORDER: (keyof Omit<DeliveryRollup, "total">)[] = [
  "confirmed",
  "unknown",
  "failed",
  "in_progress",
  "no_attempt",
];

/** Delivery states only: no recipient, channel address or transport detail. */
export function DeliveryRollupCell({ rollup }: { rollup: DeliveryRollup }) {
  if (rollup.total === 0) return <span className="muted">none</span>;
  return (
    <span className="rollup" aria-label={`${rollup.total} deliveries`}>
      {ROLLUP_ORDER.filter((state) => rollup[state] > 0).map((state) => (
        <StatusBadge key={state} status={state} label={`${rollup[state]} ${state.replace("_", " ")}`} />
      ))}
    </span>
  );
}

const REPORT_COLUMNS: Column<ReportSummaryView>[] = [
  { key: "kind", header: "Kind", render: (row) => row.report_kind.replaceAll("_", " ") },
  {
    key: "market",
    header: "Market",
    render: (row) =>
      row.market ? `${row.market.exchange} ${row.market.symbol} ${row.market.timeframe}` : "—",
  },
  { key: "as_of", header: "As of", render: (row) => formatUtc(row.as_of) },
  { key: "generated", header: "Generated", render: (row) => formatUtc(row.generated_at) },
  { key: "mode", header: "Mode", render: (row) => (row.simulated ? "simulated" : "not simulated") },
  {
    key: "hash",
    header: "Hash",
    render: (row) => <code title={row.report_hash}>{abbreviate(row.report_hash)}</code>,
  },
  {
    key: "fires",
    header: "Scheduled builds",
    numeric: true,
    render: (row) => String(row.produced_by_fire_count),
  },
  {
    key: "latest",
    header: "Latest scheduled for",
    render: (row) => formatUtc(row.latest_produced_for),
  },
  {
    key: "deliveries",
    header: "Deliveries",
    render: (row) => <DeliveryRollupCell rollup={row.deliveries} />,
  },
];

export function ReportSummaryTable({
  rows,
  caption,
}: {
  rows: ReportSummaryView[];
  caption: string;
}) {
  return (
    <DataTable caption={caption} columns={REPORT_COLUMNS} rows={rows} rowKey={(row) => row.report_id} />
  );
}

const DELIVERY_COLUMNS: Column<DeliveryView>[] = [
  { key: "state", header: "State", render: (row) => <StatusBadge status={row.state} /> },
  { key: "channel", header: "Channel", render: (row) => row.channel },
  {
    key: "report",
    header: "Report",
    render: (row) => <code title={row.report_id}>{abbreviate(row.report_id)}</code>,
  },
  { key: "attempts", header: "Attempts", numeric: true, render: (row) => String(row.attempt_count) },
  {
    key: "error",
    header: "Error class",
    render: (row) =>
      row.latest_attempt?.error_class ? <code>{row.latest_attempt.error_class}</code> : "—",
  },
  { key: "created", header: "Created", render: (row) => formatUtc(row.created_at) },
  { key: "activity", header: "Last activity", render: (row) => formatUtc(row.last_activity_at) },
];

export function DeliveriesTable({ rows, caption }: { rows: DeliveryView[]; caption: string }) {
  return (
    <DataTable caption={caption} columns={DELIVERY_COLUMNS} rows={rows} rowKey={(row) => row.delivery_id} />
  );
}
