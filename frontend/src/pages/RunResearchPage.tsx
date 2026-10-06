import { useCallback, useState } from "react";
import { useApi } from "../api/context";
import { ENDPOINTS, RESEARCH_RUN_ACTION } from "../api/paths";
import type { Page, ResearchRequestView, SpecificationView, SplitRole } from "../api/types";
import { Pager } from "../components/Controls";
import { Panel } from "../components/Panel";
import { ResourceView } from "../components/ResourceView";
import {
  RecentRunsTable,
  ReviewCard,
  RoleSelect,
  SpecificationFacts,
  SpecificationPicker,
  SubmissionOutcome,
} from "../components/RunResearch";
import { EmptyState } from "../components/States";
import { useCursorPages } from "../hooks/useCursorPages";
import { useResearchSubmission } from "../hooks/useResearchSubmission";
import { useResource, type Loader } from "../hooks/useResource";
import { RESEARCH_REQUESTS_PAGE_SIZE } from "./limits";

/**
 * Request a simulation research run of one accepted specification, and see
 * the requests the backend has stored. The page sends three fields - a
 * specification row's id and version and a role - and nothing else; every
 * other fact about a run is the server's. What is shown about past requests
 * always comes from GET /operations/research-requests, never from memory.
 */
export function RunResearchPage() {
  const api = useApi();
  const [selected, setSelected] = useState<SpecificationView | null>(null);
  const [role, setRole] = useState<SplitRole | "">("");

  const pages = useCursorPages("recent-research-runs");
  const { cursor, reset } = pages;
  const loader = useCallback<Loader<Page<ResearchRequestView>>>(
    (client, signal) => client.researchRequests({ limit: RESEARCH_REQUESTS_PAGE_SIZE, cursor }, signal),
    [cursor],
  );
  const [recent, reload] = useResource(loader);
  // After a submission settles, show the newest stored requests: one read, no timer.
  const showLatest = useCallback(() => {
    reset();
    reload();
  }, [reset, reload]);
  const { submission, review, submit, retry, edit } = useResearchSubmission(api, showLatest);

  return (
    <div className="page">
      <header className="page__head">
        <h1 className="page__title">Run Research</h1>
        <p className="page__lede">
          Simulation research only. Re-evaluates an accepted specification using stored market data.
        </p>
      </header>

      {submission.phase === "idle" ? (
        <>
          <SpecificationPicker selected={selected} onSelect={setSelected} />
          <Panel title="Simulation request" source={RESEARCH_RUN_ACTION}>
            {selected === null ? (
              <EmptyState>Choose an accepted specification above.</EmptyState>
            ) : (
              <SpecificationFacts specification={selected} />
            )}
            <div className="request-controls">
              <RoleSelect value={role} onChange={setRole} />
              <button
                type="button"
                className="button button--primary"
                disabled={selected === null || role === ""}
                onClick={() => {
                  if (selected !== null && role !== "") review({ specification: selected, role });
                }}
              >
                Review simulation run
              </button>
            </div>
          </Panel>
        </>
      ) : (
        <Panel title="Simulation request" source={RESEARCH_RUN_ACTION}>
          {submission.phase === "review" || submission.phase === "submitting" ? (
            <ReviewCard
              draft={submission.draft}
              submitting={submission.phase === "submitting"}
              onSubmit={submit}
              onEdit={edit}
            />
          ) : (
            <SubmissionOutcome submission={submission} onRetry={retry} onEdit={edit} />
          )}
        </Panel>
      )}

      <Panel
        title="Recent research runs"
        source={ENDPOINTS.researchRequests}
        actions={
          <div className="filters">
            <button type="button" className="button" onClick={reload}>
              Refresh
            </button>
          </div>
        }
        footer={<Pager pages={pages} nextCursor={recent.state === "ready" ? recent.data.next_cursor : null} />}
      >
        <p className="provenance">
          Read from the backend. A request stays queued until the scheduler service takes it; its status then
          follows its job attempt.
        </p>
        <ResourceView resource={recent} what="recent research runs" onRetry={reload}>
          {(page) =>
            page.items.length === 0 ? (
              <EmptyState>No research runs have been requested yet.</EmptyState>
            ) : (
              <RecentRunsTable rows={page.items} />
            )
          }
        </ResourceView>
      </Panel>
    </div>
  );
}
