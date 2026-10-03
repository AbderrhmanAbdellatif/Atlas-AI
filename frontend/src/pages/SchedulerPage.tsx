import { ENDPOINTS } from "../api/paths";
import { useCallback } from "react";
import type { AttemptView, Page, ReadinessResponse, ScheduledGroupView } from "../api/types";
import { Pager } from "../components/Controls";
import { Panel } from "../components/Panel";
import { ResourceView } from "../components/ResourceView";
import { ScheduledGroup } from "../components/ScheduledGroup";
import { SchedulerHealthBody } from "../components/SchedulerHealth";
import { EmptyState } from "../components/States";
import { AttemptsTable } from "../components/Tables";
import { useCursorPages } from "../hooks/useCursorPages";
import { useResource, type Loader } from "../hooks/useResource";
import { SCHEDULER_GROUPS_PAGE_SIZE, SCHEDULER_ATTEMPTS_LIMIT } from "./limits";

const loadReadiness: Loader<ReadinessResponse> = (api, signal) => api.readiness(signal);
const loadAttempts: Loader<Page<AttemptView>> = (api, signal) =>
  api.attempts({ limit: SCHEDULER_ATTEMPTS_LIMIT }, signal);

/**
 * What the scheduler has done, as the backend recorded it. There is nothing
 * here to start, stop, pause or reconfigure it: the scheduler is its own
 * service and this page only reads its record.
 */
export function SchedulerPage() {
  const groupPages = useCursorPages("groups");
  const groupCursor = groupPages.cursor;
  const loadGroups = useCallback<Loader<Page<ScheduledGroupView>>>(
    (api, signal) =>
      api.scheduledGroups({ limit: SCHEDULER_GROUPS_PAGE_SIZE, cursor: groupCursor }, signal),
    [groupCursor],
  );
  const [readiness, reloadReadiness] = useResource(loadReadiness);
  const [groups, reloadGroups] = useResource(loadGroups);
  const [attempts, reloadAttempts] = useResource(loadAttempts);

  return (
    <div className="page">
      <header className="page__head">
        <h1 className="page__title">Scheduler</h1>
        <p className="page__lede">
          The scheduler's recorded state and recent work. Read-only: the scheduler runs as its own
          service.
        </p>
      </header>
      <Panel title="Scheduler status" source={ENDPOINTS.readiness}>
        <ResourceView resource={readiness} what="scheduler status" onRetry={reloadReadiness}>
          {(data) => <SchedulerHealthBody data={data} />}
        </ResourceView>
      </Panel>
      <Panel
        title="Scheduled-time groupings"
        source={ENDPOINTS.scheduledGroups}
        footer={
          <Pager
            pages={groupPages}
            nextCursor={groups.state === "ready" ? groups.data.next_cursor : null}
            disabled={groups.state === "loading"}
          />
        }
      >
        <ResourceView resource={groups} what="scheduled-time groupings" onRetry={reloadGroups}>
          {(page) =>
            page.items.length === 0 ? (
              <EmptyState>No scheduled jobs have been recorded yet.</EmptyState>
            ) : (
              <div className="group-list">
                {page.items.map((group) => (
                  <ScheduledGroup key={group.scheduled_for_key} group={group} />
                ))}
              </div>
            )
          }
        </ResourceView>
      </Panel>
      <Panel title="Recent scheduler job attempts" source={ENDPOINTS.attempts}>
        <ResourceView resource={attempts} what="recent job attempts" onRetry={reloadAttempts}>
          {(page) =>
            page.items.length === 0 ? (
              <EmptyState>No job attempts have been recorded yet.</EmptyState>
            ) : (
              <AttemptsTable rows={page.items} caption="Recent scheduler job attempts, newest first" />
            )
          }
        </ResourceView>
      </Panel>
    </div>
  );
}
