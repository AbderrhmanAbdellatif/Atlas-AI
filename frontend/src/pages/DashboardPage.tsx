import { ENDPOINTS } from "../api/paths";
import { Link } from "react-router";
import type {
  AttemptView,
  MarketSummaryView,
  Page,
  ReadinessResponse,
  ReportSummaryView,
  ScheduledGroupView,
} from "../api/types";
import { Panel } from "../components/Panel";
import { ResourceView } from "../components/ResourceView";
import { ScheduledGroup } from "../components/ScheduledGroup";
import { MarketSummaryBody } from "../components/MarketData";
import { EmptyState } from "../components/States";
import { SchedulerHealthBody } from "../components/SchedulerHealth";
import { StatusBadge } from "../components/StatusBadge";
import { AttemptsTable, ReportSummaryTable } from "../components/Tables";
import { useResource, type Loader } from "../hooks/useResource";
import { DASHBOARD_LIMITS } from "./limits";

const loadReadiness: Loader<ReadinessResponse> = (api, signal) => api.readiness(signal);
const loadLatestGroup: Loader<Page<ScheduledGroupView>> = (api, signal) =>
  api.scheduledGroups({ limit: 1 }, signal);
const loadRecentAttempts: Loader<Page<AttemptView>> = (api, signal) =>
  api.attempts({ limit: DASHBOARD_LIMITS.attempts }, signal);
// The backend filters failures and skips; nothing is filtered here.
const loadProblems: Loader<Page<AttemptView>> = (api, signal) =>
  api.attempts({ statuses: ["FAILED", "SKIPPED"], limit: DASHBOARD_LIMITS.problems }, signal);
const loadMarketSummary: Loader<MarketSummaryView> = (api, signal) => api.marketSummary(signal);
const loadReports: Loader<Page<ReportSummaryView>> = (api, signal) =>
  api.reportSummaries({ limit: DASHBOARD_LIMITS.reports }, signal);

const COMPONENT_ORDER = ["database", "scheduler", "telegram", "llm"];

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

export function DashboardPage() {
  const [readiness, reloadReadiness] = useResource(loadReadiness);
  const [latestGroup, reloadLatestGroup] = useResource(loadLatestGroup);
  const [attempts, reloadAttempts] = useResource(loadRecentAttempts);
  const [problems, reloadProblems] = useResource(loadProblems);
  const [reports, reloadReports] = useResource(loadReports);
  const [marketSummary, reloadMarketSummary] = useResource(loadMarketSummary);

  return (
    <div className="page">
      <header className="page__head">
        <h1 className="page__title">Dashboard</h1>
        <p className="page__lede">
          What the backend has recorded. Every value on this page is read from the API as stored.
        </p>
      </header>

      <Panel title="Pipeline" source={ENDPOINTS.scheduledGroups} className="panel--pipeline">
        <ResourceView
          resource={latestGroup}
          what="the latest scheduled-time grouping"
          onRetry={reloadLatestGroup}
        >
          {(page) => {
            const group = page.items[0];
            return group ? (
              <ScheduledGroup group={group} />
            ) : (
              <EmptyState>No scheduled jobs have been recorded yet.</EmptyState>
            );
          }}
        </ResourceView>
      </Panel>

      <div className="grid grid--status">
        <Panel title="API readiness" source={ENDPOINTS.readiness}>
          <ResourceView resource={readiness} what="readiness" onRetry={reloadReadiness}>
            {(data) => <ReadinessBody data={data} />}
          </ResourceView>
        </Panel>
        <Panel title="Scheduler" source={ENDPOINTS.readiness}>
          <ResourceView resource={readiness} what="scheduler status" onRetry={reloadReadiness}>
            {(data) => <SchedulerHealthBody data={data} />}
          </ResourceView>
        </Panel>
        <Panel
          title="Market series"
          source={ENDPOINTS.marketSummary}
          footer={<Link to="/assets">All market series</Link>}
        >
          <ResourceView resource={marketSummary} what="market series" onRetry={reloadMarketSummary}>
            {(data) => <MarketSummaryBody data={data} />}
          </ResourceView>
        </Panel>
      </div>

      <Panel
        title="Recent jobs"
        source={ENDPOINTS.attempts}
        footer={<Link to="/jobs">All job attempts</Link>}
      >
        <ResourceView resource={attempts} what="recent job attempts" onRetry={reloadAttempts}>
          {(page) =>
            page.items.length === 0 ? (
              <EmptyState>No job attempts have been recorded yet.</EmptyState>
            ) : (
              <AttemptsTable rows={page.items} caption="Recent job attempts, newest first" />
            )
          }
        </ResourceView>
      </Panel>

      <Panel
        title="Reports"
        source={ENDPOINTS.reportSummaries}
        footer={<Link to="/reports">All reports</Link>}
      >
        <ResourceView resource={reports} what="reports" onRetry={reloadReports}>
          {(page) =>
            page.items.length === 0 ? (
              <EmptyState>No reports have been stored yet.</EmptyState>
            ) : (
              <ReportSummaryTable rows={page.items} caption="Latest reports, newest first" />
            )
          }
        </ResourceView>
      </Panel>
      <Panel title="Recent failures and skips" source={`${ENDPOINTS.attempts}?status=FAILED&status=SKIPPED`}>
        <ResourceView resource={problems} what="failures and skips" onRetry={reloadProblems}>
          {(page) =>
            page.items.length === 0 ? (
              <EmptyState>No failed or skipped attempts are recorded.</EmptyState>
            ) : (
              <AttemptsTable rows={page.items} caption="Failed and skipped attempts, newest first" />
            )
          }
        </ResourceView>
      </Panel>
    </div>
  );
}
