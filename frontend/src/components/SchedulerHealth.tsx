import type { ReadinessResponse } from "../api/types";
import { formatAge } from "../format";
import { EmptyState } from "./States";
import { StatusBadge } from "./StatusBadge";

/** The scheduler component of /health/ready, as the backend reports it. */
export function SchedulerHealthBody({ data }: { data: ReadinessResponse }) {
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
          <StatusBadge status={scheduler.last_attempt_status} />
        </dd>
      </div>
      <div className="kv">
        <dt className="kv__label">Started</dt>
        <dd>{formatAge(scheduler.last_attempt_age_seconds)}</dd>
      </div>
    </dl>
  );
}
