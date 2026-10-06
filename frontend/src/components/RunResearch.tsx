import { useCallback, useId } from "react";
import { Link } from "react-router";
import { ENDPOINTS } from "../api/paths";
import { SPLIT_ROLES, type Page, type ResearchRequestView, type SpecificationView, type SplitRole } from "../api/types";
import { formatUtc } from "../format";
import { useCursorPages } from "../hooks/useCursorPages";
import { useResource, type Loader } from "../hooks/useResource";
import type { Draft, Submission } from "../hooks/useResearchSubmission";
import { SPECIFICATION_PICKER_PAGE_SIZE } from "../pages/limits";
import { Pager } from "./Controls";
import { DataTable, type Column } from "./DataTable";
import { Panel } from "./Panel";
import { ResourceView } from "./ResourceView";
import { REFUSAL_MESSAGE, specificationKey, STATUS_MESSAGE } from "./runResearchText";
import { EmptyState } from "./States";
import { StatusBadge } from "./StatusBadge";

function specificationLabel(row: SpecificationView): string {
  return `${row.specification_id} v${row.specification_version}, ${row.timeframe}, ${row.symbols.join(" ")}`;
}

/**
 * Pick one accepted specification from the pages the backend returned. The
 * selection is the row object itself, so the id and version sent on are the
 * backend's exactly. Paging only changes which rows are offered; the
 * selection stays until another row is chosen.
 */
export function SpecificationPicker({
  selected,
  onSelect,
}: {
  selected: SpecificationView | null;
  onSelect: (row: SpecificationView | null) => void;
}) {
  const id = useId();
  const pages = useCursorPages("specification-picker");
  const { cursor } = pages;
  const loader = useCallback<Loader<Page<SpecificationView>>>(
    (api, signal) => api.specifications({ limit: SPECIFICATION_PICKER_PAGE_SIZE, cursor }, signal),
    [cursor],
  );
  const [specifications, reload] = useResource(loader);

  return (
    <Panel
      title="Accepted specifications"
      source={ENDPOINTS.specifications}
      footer={
        // Previous stays usable while a page loads; Next waits for the page's cursor.
        <Pager pages={pages} nextCursor={specifications.state === "ready" ? specifications.data.next_cursor : null} />
      }
    >
      <ResourceView resource={specifications} what="accepted specifications" onRetry={reload}>
        {(page) => {
          if (page.items.length === 0 && pages.pageNumber === 1) {
            return <EmptyState>No accepted specifications are stored, so there is nothing to run yet.</EmptyState>;
          }
          // Match on the exact id and version; the selected row may sit on another page.
          const index = selected
            ? page.items.findIndex((row) => specificationKey(row) === specificationKey(selected))
            : -1;
          return (
            <span className="filter picker">
              <label htmlFor={id}>Specification</label>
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
                <option value="">Choose a specification</option>
                {selected !== null && index < 0 && <option value="selected">{specificationLabel(selected)}</option>}
                {page.items.map((row, position) => (
                  <option key={specificationKey(row)} value={String(position)}>
                    {specificationLabel(row)}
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

export function RoleSelect({ value, onChange }: { value: SplitRole | ""; onChange: (role: SplitRole | "") => void }) {
  const id = useId();
  return (
    <span className="filter">
      <label htmlFor={id}>Role</label>
      <select
        id={id}
        className="filter__select"
        value={value}
        onChange={(event) => onChange(event.target.value as SplitRole | "")}
      >
        <option value="">Choose a role</option>
        {SPLIT_ROLES.map((role) => (
          <option key={role} value={role}>
            {role}
          </option>
        ))}
      </select>
    </span>
  );
}

function Symbols({ symbols }: { symbols: string[] }) {
  if (symbols.length === 0) return <span className="muted">None</span>;
  return (
    <ul className="value-list">
      {symbols.map((symbol, index) => (
        <li key={`${index}-${symbol}`}>{symbol}</li>
      ))}
    </ul>
  );
}

/** The chosen row's own fields, as the backend sent them. */
export function SpecificationFacts({ specification, role }: { specification: SpecificationView; role?: SplitRole }) {
  return (
    <dl className="details">
      <div>
        <dt>Specification ID</dt>
        <dd>
          <code>{specification.specification_id}</code>
        </dd>
      </div>
      <div>
        <dt>Version</dt>
        <dd>{specification.specification_version}</dd>
      </div>
      <div>
        <dt>Timeframe</dt>
        <dd>{specification.timeframe}</dd>
      </div>
      <div>
        <dt>Symbols</dt>
        <dd>
          <Symbols symbols={specification.symbols} />
        </dd>
      </div>
      {role === undefined ? (
        <div>
          <dt>Created</dt>
          <dd>{formatUtc(specification.created_at)}</dd>
        </div>
      ) : (
        <div>
          <dt>Role</dt>
          <dd>{role}</dd>
        </div>
      )}
    </dl>
  );
}

export function SimulationNotice() {
  return (
    <p className="notice">
      Simulation research only. This records a request; the scheduler service runs it later on stored market data.
      It produces an evaluation, not a report.
    </p>
  );
}

/** The reviewed request, before and while it is submitted. */
export function ReviewCard({
  draft,
  submitting,
  onSubmit,
  onEdit,
}: {
  draft: Draft;
  submitting: boolean;
  onSubmit: () => void;
  onEdit: () => void;
}) {
  return (
    <div className="review">
      <SpecificationFacts specification={draft.specification} role={draft.role} />
      <SimulationNotice />
      <div className="action-row">
        <button type="button" className="button button--primary" onClick={onSubmit} disabled={submitting}>
          {submitting ? "Submitting…" : "Submit simulation research run"}
        </button>
        {!submitting && (
          <button type="button" className="button" onClick={onEdit}>
            Edit request
          </button>
        )}
      </div>
    </div>
  );
}

function AttemptLink({ attemptId }: { attemptId: string | null }) {
  if (attemptId === null) return <span className="muted">None yet</span>;
  return (
    <span className="attempt">
      <code>{attemptId}</code> <Link to="/jobs">View Jobs</Link>
    </span>
  );
}

/** The outcome of a submission: accepted (with the backend's status), refused, or uncertain. */
export function SubmissionOutcome({
  submission,
  onRetry,
  onEdit,
}: {
  submission: Extract<Submission, { phase: "accepted" | "refused" | "request_failed" }>;
  onRetry: () => void;
  onEdit: () => void;
}) {
  if (submission.phase === "accepted") {
    const { request, replayed } = submission;
    return (
      <div className="outcome" data-outcome="accepted" aria-live="polite">
        <p className="outcome__lead">
          <StatusBadge status={request.status} /> {STATUS_MESSAGE[request.status]}
        </p>
        {replayed && <p className="state__meta">This request was already recorded; this is its stored state.</p>}
        <dl className="details">
          <div>
            <dt>Request ID</dt>
            <dd>
              <code>{request.run_request_id}</code>
            </dd>
          </div>
          <div>
            <dt>Requested</dt>
            <dd>{formatUtc(request.requested_at)}</dd>
          </div>
          <div>
            <dt>Specification ID</dt>
            <dd>
              <code>{request.specification_id}</code>
            </dd>
          </div>
          <div>
            <dt>Version</dt>
            <dd>{request.specification_version}</dd>
          </div>
          <div>
            <dt>Role</dt>
            <dd>{request.split_role}</dd>
          </div>
          <div>
            <dt>Attempt</dt>
            <dd>
              <AttemptLink attemptId={request.job_attempt_id} />
            </dd>
          </div>
        </dl>
        <div className="action-row">
          <button type="button" className="button" onClick={onEdit}>
            New request
          </button>
        </div>
      </div>
    );
  }
  if (submission.phase === "refused") {
    return (
      <div className="outcome outcome--refused" data-outcome="refused" role="alert">
        <p className="outcome__lead">
          <StatusBadge status="refused" label="refused" /> Request refused: {REFUSAL_MESSAGE[submission.reason]}
        </p>
        {submission.reason === "run_already_pending" && submission.pendingRunRequestId !== null && (
          <p>
            Existing request: <code>{submission.pendingRunRequestId}</code>. It is listed under Recent research runs.
          </p>
        )}
        <p className="state__meta">
          Nothing was recorded by this submission. Reason code <code>{submission.reason}</code>.
        </p>
        <div className="action-row">
          <button type="button" className="button" onClick={onEdit}>
            Edit request
          </button>
        </div>
      </div>
    );
  }
  return (
    <div className="outcome outcome--uncertain" data-outcome="request_failed" role="alert">
      <p className="outcome__lead">
        <StatusBadge status="unknown" label="uncertain" /> Submission result is uncertain. Retry uses the same request
        key.
      </p>
      <p className="state__meta">
        The API may or may not have recorded the request. Recent research runs below show what it has stored.
        {submission.requestId && (
          <>
            {" "}
            Request id <code>{submission.requestId}</code>.
          </>
        )}
      </p>
      <div className="action-row">
        <button type="button" className="button button--primary" onClick={onRetry}>
          Retry submission
        </button>
        <button type="button" className="button" onClick={onEdit}>
          Edit request
        </button>
      </div>
    </div>
  );
}

const RECENT_COLUMNS: Column<ResearchRequestView>[] = [
  { key: "requested", header: "Requested", render: (row) => formatUtc(row.requested_at) },
  { key: "specification", header: "Specification ID", render: (row) => <code>{row.specification_id}</code> },
  { key: "version", header: "Version", numeric: true, render: (row) => row.specification_version },
  { key: "role", header: "Role", render: (row) => row.split_role },
  { key: "status", header: "Status", render: (row) => <StatusBadge status={row.status} /> },
  { key: "attempt", header: "Attempt", render: (row) => <AttemptLink attemptId={row.job_attempt_id} /> },
  { key: "request", header: "Request ID", render: (row) => <code>{row.run_request_id}</code> },
];

export function RecentRunsTable({ rows }: { rows: ResearchRequestView[] }) {
  return (
    <DataTable
      caption="Recent research runs, newest first"
      columns={RECENT_COLUMNS}
      rows={rows}
      rowKey={(row) => row.run_request_id}
    />
  );
}
