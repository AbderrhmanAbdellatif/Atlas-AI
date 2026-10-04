import { useCallback, useState } from "react";
import { ENDPOINTS } from "../api/paths";
import type { MarketSeriesView, Page } from "../api/types";
import { FilterSelect, Pager } from "../components/Controls";
import { MarketSeriesTable } from "../components/MarketData";
import { Panel } from "../components/Panel";
import { ResourceView } from "../components/ResourceView";
import { EmptyState } from "../components/States";
import { useCursorPages } from "../hooks/useCursorPages";
import { useResource, type Loader } from "../hooks/useResource";
import { ASSETS_PAGE_SIZE } from "./limits";

const CONFIGURED_OPTIONS = ["true", "false"] as const;
type ConfiguredChoice = (typeof CONFIGURED_OPTIONS)[number];

/**
 * Every market series the backend knows about - configured in the API
 * settings, or with stored candles, collection history or recorded issues -
 * with what is stored about each. Read-only; no quality judgement is made.
 */
export function AssetsPage() {
  const [configured, setConfigured] = useState<ConfiguredChoice | "">("");
  const pages = useCursorPages(configured);
  const { cursor } = pages;

  const loader = useCallback<Loader<Page<MarketSeriesView>>>(
    (api, signal) =>
      api.marketSeries(
        {
          configured: configured === "" ? undefined : configured === "true",
          limit: ASSETS_PAGE_SIZE,
          cursor,
        },
        signal,
      ),
    [configured, cursor],
  );
  const [series, reload] = useResource(loader);

  return (
    <div className="page">
      <header className="page__head">
        <h1 className="page__title">Assets</h1>
        <p className="page__lede">
          Market series configured in the API settings or present in stored data, with what is
          stored about each. Read-only.
        </p>
      </header>
      <Panel
        title="Market series"
        source={ENDPOINTS.marketSeries}
        actions={
          <div className="filters" role="group" aria-label="Filters">
            <FilterSelect
              label="Configured"
              value={configured}
              options={CONFIGURED_OPTIONS}
              onChange={setConfigured}
              describe={(option) => (option === "true" ? "Yes" : "No")}
            />
          </div>
        }
        footer={
          <Pager
            pages={pages}
            nextCursor={series.state === "ready" ? series.data.next_cursor : null}
            disabled={series.state === "loading"}
          />
        }
      >
        <ResourceView resource={series} what="market series" onRetry={reload}>
          {(page) =>
            page.items.length === 0 ? (
              <EmptyState>
                {configured
                  ? "No market series match this filter."
                  : "No market series are configured or stored."}
              </EmptyState>
            ) : (
              <MarketSeriesTable rows={page.items} />
            )
          }
        </ResourceView>
      </Panel>
    </div>
  );
}
