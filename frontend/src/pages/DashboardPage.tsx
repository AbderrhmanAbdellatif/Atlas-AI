import type { ReactNode } from "react";
import { ENDPOINTS } from "../api/paths";
import type { ReadinessResponse, ReportView } from "../api/types";
import { DataTable, type Column } from "../components/DataTable";
import { Panel } from "../components/Panel";
import { PipelineTrack, type PipelineStage } from "../components/PipelineTrack";
import { EmptyState, ErrorState, LoadingState, UnavailableState } from "../components/States";
import { StatusBadge } from "../components/StatusBadge";
import { formatAge, formatUtc, shortId } from "../format";
import { useResource, type Loader, type Resource } from "../hooks/useResource";

/** How many reports the overview asks for. */
export const DASHBOARD_REPORT_LIMIT = 10;

const loadReadiness: Loader<ReadinessResponse> = (api, signal) => api.readiness(signal);
const loadReports: Loader<ReportView[]> = (api, signal) =>
  api.reports(DASHBOARD_REPORT_LIMIT, signal);

/**
 * The four job types of the per-fire pipeline (app/database/models.py JobType).
 * The backend exposes no per-type attempt status yet, so every stage reports
 * "no data" rather than a value inferred from somewhere else.
 */
const PIPELINE: PipelineStage[] = [
  { name: "Collection", jobType: "collect_market_data", status: null, note: "No per-stage read yet" },
  { name: "Research", jobType: "run_research", status: null, note: "No per-stage read yet" },
  { name: "Report", jobType: "build_report", status: null, note: "No per-stage read yet" },
  { name: "Delivery", jobType: "deliver_report", status: null, note: "No per-stage read yet" },
];

const COMPONENT_ORDER = ["database", "scheduler", "telegram", "llm"];

function ResourceView<T>({
  resource,
  what,
  onRetry,
  children,
}: {
  resource: Resource<T>;
  what: string;
  onRetry: () => void;
  children: (data: T) => ReactNode;
}) {
  if (resource.state === "loading") return <LoadingState what={what} />;
  if (resource.state === "error") return <ErrorState error={resource.error} onRetry={onRetry} />;
  return <>{children(resource.data)}</>;
}

function ReadinessBody({ data }: { data: ReadinessResponse }) {
  const names = [
    ...COMPONENT_ORDER.filter((name) => name in data.components),
    ...Object.keys(data.components).filter((name) => !COMPONENT_ORDER.includes(name)),
  ];
  return (
    <>
      <div className="kv kv--lead">
        <span className="kv__label">API</span>
        <StatusBadge status={data.status} />
        <span className="kv__aside">v{data.version}</span>
      </div>
      {names.length === 0 ? (
        <EmptyState>The API reported no components.</EmptyState>
      ) : (
        <dl className="kv-list">
          {names.map((name) => {
            const component = data.components[name];
            return (
              <div className="kv" key={name}>
                <dt className="kv__label">{name}</dt>
                <dd>
                  <StatusBadge status={component?.status} />
                  {component?.detail && <span className="kv__aside">{component.detail}</span>}
                </dd>
              </div>
            );
          })}
        </dl>
      )}
    </>
  );
}

function SchedulerBody({ data }: { data: ReadinessResponse }) {
  const scheduler = data.components.scheduler;
  if (!scheduler) return <EmptyState>The API did not report a scheduler component.</EmptyState>;
  if (scheduler.status === "disabled" && !scheduler.last_attempt_status) {
    return (
      <>
        <div className="kv kv--lead">
          <span className="kv__label">State</span>
          <StatusBadge status="disabled" />
        </div>
        <EmptyState>No scheduled attempt has been recorded against this database.</EmptyState>
      </>
    );
  }
  return (
    <dl className="kv-list">
      <div className="kv kv--lead">
        <dt className="kv__label">State</dt>
        <dd>
          <StatusBadge status={scheduler.status} />
          {scheduler.detail && <span className="kv__aside">{scheduler.detail}</span>}
        </dd>
      </div>
      <div className="kv">
        <dt className="kv__label">Last attempt</dt>
        <dd>
          <StatusBadge status={scheduler.last_attempt_status} label={scheduler.last_attempt_status ?? "none"} />
        </dd>
      </div>
      <div className="kv">
        <dt className="kv__label">Started</dt>
        <dd>{formatAge(scheduler.last_attempt_age_seconds)}</dd>
      </div>
    </dl>
  );
}

const REPORT_COLUMNS: Column<ReportView>[] = [
  {
    key: "id",
    header: "Report",
    render: (row) => (
      <code title={row.report_id}>{shortId(row.report_id)}</code>
    ),
  },
  { key: "kind", header: "Kind", render: (row) => row.report_kind },
  { key: "as_of", header: "As of", render: (row) => formatUtc(row.as_of) },
  { key: "generated", header: "Generated", render: (row) => formatUtc(row.generated_at) },
  {
    key: "hash",
    header: "Hash",
    render: (row) =>
      row.hash_verified ? (
        <StatusBadge status="ok" label="verified" />
      ) : (
        <StatusBadge status="failed" label="mismatch" />
      ),
  },
  {
    key: "mode",
    header: "Mode",
    render: (row) => (row.simulated ? "simulated" : "not simulated"),
  },
];

export function DashboardPage() {
  const [readiness, reloadReadiness] = useResource(loadReadiness);
  const [reports, reloadReports] = useResource(loadReports);
  const scheduler = readiness.state === "ready" ? readiness.data.components.scheduler : undefined;

  return (
    <div className="page">
      <header className="page__head">
        <h1 className="page__title">Dashboard</h1>
        <p className="page__lede">
          What the backend has recorded. Every value on this page is read from the API as stored.
        </p>
      </header>

      <Panel
        title="Pipeline"
        className="panel--pipeline"
        footer={
          <span>
            Most recent attempt of any stage:{" "}
            {scheduler?.last_attempt_status ? (
              <>
                <StatusBadge status={scheduler.last_attempt_status} />{" "}
                {formatAge(scheduler.last_attempt_age_seconds)}
              </>
            ) : readiness.state === "loading" ? (
              "loading…"
            ) : (
              "none recorded"
            )}
          </span>
        }
      >
        <PipelineTrack stages={PIPELINE} />
      </Panel>

      <div className="grid grid--status">
        <Panel title="API readiness" source={ENDPOINTS.readiness}>
          <ResourceView resource={readiness} what="readiness" onRetry={reloadReadiness}>
            {(data) => <ReadinessBody data={data} />}
          </ResourceView>
        </Panel>
        <Panel title="Scheduler" source={ENDPOINTS.readiness}>
          <ResourceView resource={readiness} what="scheduler status" onRetry={reloadReadiness}>
            {(data) => <SchedulerBody data={data} />}
          </ResourceView>
        </Panel>
        <Panel title="Tracked assets">
          <UnavailableState needs="GET /markets" />
        </Panel>
      </div>

      <div className="grid grid--wide">
        <Panel
          title="Reports"
          source={`${ENDPOINTS.reports}?limit=${DASHBOARD_REPORT_LIMIT}`}
          footer="Listed as the backend returns them: oldest generated first."
        >
          <ResourceView resource={reports} what="reports" onRetry={reloadReports}>
            {(rows) =>
              rows.length === 0 ? (
                <EmptyState>No reports have been stored yet.</EmptyState>
              ) : (
                <DataTable
                  caption="Stored analysis reports"
                  columns={REPORT_COLUMNS}
                  rows={rows}
                  rowKey={(row) => row.report_id}
                />
              )
            }
          </ResourceView>
        </Panel>
        <Panel title="Recent jobs">
          <UnavailableState needs="GET /scheduler/attempts" />
        </Panel>
      </div>

      <Panel title="Recent failures and skips">
        <UnavailableState needs="GET /scheduler/attempts?status=FAILED,SKIPPED" />
      </Panel>
    </div>
  );
}
