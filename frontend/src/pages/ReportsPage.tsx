import { ENDPOINTS } from "../api/paths";
import { useCallback, useState } from "react";
import { REPORT_KINDS, type DeliveryView, type Page, type ReportKind, type ReportSummaryView } from "../api/types";
import { FilterSelect, Pager } from "../components/Controls";
import { Panel } from "../components/Panel";
import { ResourceView } from "../components/ResourceView";
import { EmptyState } from "../components/States";
import { DeliveriesTable, ReportSummaryTable } from "../components/Tables";
import { useCursorPages } from "../hooks/useCursorPages";
import { useResource, type Loader } from "../hooks/useResource";
import { REPORTS_PAGE_SIZE, DELIVERIES_PAGE_SIZE } from "./limits";

/**
 * Report summaries, newest first. The list never asks for a report's payload
 * or evidence; what is shown is what the summary endpoint returns.
 */
export function ReportsPage() {
  const [kind, setKind] = useState<ReportKind | "">("");
  const reportPages = useCursorPages(kind);
  const deliveryPages = useCursorPages("deliveries");
  const reportCursor = reportPages.cursor;
  const deliveryCursor = deliveryPages.cursor;

  const loadSummaries = useCallback<Loader<Page<ReportSummaryView>>>(
    (api, signal) =>
      api.reportSummaries(
        { reportKinds: kind ? [kind] : undefined, limit: REPORTS_PAGE_SIZE, cursor: reportCursor },
        signal,
      ),
    [kind, reportCursor],
  );
  const loadDeliveries = useCallback<Loader<Page<DeliveryView>>>(
    (api, signal) => api.deliveries({ limit: DELIVERIES_PAGE_SIZE, cursor: deliveryCursor }, signal),
    [deliveryCursor],
  );
  const [summaries, reloadSummaries] = useResource(loadSummaries);
  const [deliveries, reloadDeliveries] = useResource(loadDeliveries);

  return (
    <div className="page">
      <header className="page__head">
        <h1 className="page__title">Reports</h1>
        <p className="page__lede">
          Stored analysis reports, newest first, with how often the scheduler built each one and
          what happened to its deliveries. Read-only.
        </p>
      </header>
      <Panel
        title="Report summaries"
        source={ENDPOINTS.reportSummaries}
        actions={
          <div className="filters" role="group" aria-label="Filters">
            <FilterSelect label="Kind" value={kind} options={REPORT_KINDS} onChange={setKind} />
          </div>
        }
        footer={
          <Pager
            pages={reportPages}
            nextCursor={summaries.state === "ready" ? summaries.data.next_cursor : null}
            disabled={summaries.state === "loading"}
          />
        }
      >
        <ResourceView resource={summaries} what="report summaries" onRetry={reloadSummaries}>
          {(page) =>
            page.items.length === 0 ? (
              <EmptyState>
                {kind ? "No reports of this kind are stored." : "No reports have been stored yet."}
              </EmptyState>
            ) : (
              <ReportSummaryTable rows={page.items} caption="Report summaries, newest first" />
            )
          }
        </ResourceView>
      </Panel>
      <Panel
        title="Deliveries"
        source={ENDPOINTS.deliveries}
        footer={
          <Pager
            pages={deliveryPages}
            nextCursor={deliveries.state === "ready" ? deliveries.data.next_cursor : null}
            disabled={deliveries.state === "loading"}
          />
        }
      >
        <ResourceView resource={deliveries} what="deliveries" onRetry={reloadDeliveries}>
          {(page) =>
            page.items.length === 0 ? (
              <EmptyState>No report deliveries have been recorded yet.</EmptyState>
            ) : (
              <DeliveriesTable rows={page.items} caption="Report deliveries, newest first" />
            )
          }
        </ResourceView>
      </Panel>
    </div>
  );
}
