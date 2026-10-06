import { ENDPOINTS } from "../api/paths";
import { useCallback, useState } from "react";
import { ATTEMPT_STATUSES, JOB_TYPES, type AttemptView, type JobAttemptStatus, type JobType, type Page } from "../api/types";
import { FilterSelect, Pager } from "../components/Controls";
import { Panel } from "../components/Panel";
import { ResourceView } from "../components/ResourceView";
import { EmptyState } from "../components/States";
import { AttemptsTable } from "../components/Tables";
import { JOB_TYPE_LABEL } from "../format";
import { useCursorPages } from "../hooks/useCursorPages";
import { useResource, type Loader } from "../hooks/useResource";
import { JOBS_PAGE_SIZE } from "./limits";

/**
 * Every recorded job attempt, newest first, as the backend lists them. A retry
 * is a further attempt of the same job and is shown as such. Filtering happens
 * in the backend; this page only chooses which vocabulary value to ask for.
 */
export function JobsPage() {
  const [jobType, setJobType] = useState<JobType | "">("");
  const [status, setStatus] = useState<JobAttemptStatus | "">("");
  const pages = useCursorPages(`${jobType}|${status}`);
  const { cursor } = pages;

  const loader = useCallback<Loader<Page<AttemptView>>>(
    (api, signal) =>
      api.attempts(
        {
          jobTypes: jobType ? [jobType] : undefined,
          statuses: status ? [status] : undefined,
          limit: JOBS_PAGE_SIZE,
          cursor,
        },
        signal,
      ),
    [jobType, status, cursor],
  );
  const [attempts, reload] = useResource(loader);
  const nextCursor = attempts.state === "ready" ? attempts.data.next_cursor : null;

  return (
    <div className="page">
      <header className="page__head">
        <h1 className="page__title">Jobs</h1>
        <p className="page__lede">
          Every job attempt the backend has recorded, scheduled or manual, newest first. Read-only.
        </p>
      </header>
      <Panel
        title="Job attempts"
        source={ENDPOINTS.attempts}
        actions={
          <div className="filters" role="group" aria-label="Filters">
            <FilterSelect
              label="Job type"
              value={jobType}
              options={JOB_TYPES}
              onChange={setJobType}
              describe={(option) => JOB_TYPE_LABEL[option] ?? option}
            />
            <FilterSelect label="Status" value={status} options={ATTEMPT_STATUSES} onChange={setStatus} />
          </div>
        }
        footer={<Pager pages={pages} nextCursor={nextCursor} disabled={attempts.state === "loading"} />}
      >
        <ResourceView resource={attempts} what="job attempts" onRetry={reload}>
          {(page) =>
            page.items.length === 0 ? (
              <EmptyState>
                {jobType || status
                  ? "No job attempts match these filters."
                  : "No job attempts have been recorded yet."}
              </EmptyState>
            ) : (
              <AttemptsTable rows={page.items} caption="Job attempts, newest first" provenance />
            )
          }
        </ResourceView>
      </Panel>
    </div>
  );
}
