import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { App } from "../App";
import type { AtlasApi } from "../api/client";
import { ApiProvider } from "../api/context";
import type { InfoResponse, ReadinessResponse, ReportView } from "../api/types";

export const READY: ReadinessResponse = {
  status: "ok",
  version: "0.1.0",
  components: {
    database: { status: "ok", detail: null },
    telegram: { status: "disabled", detail: null },
    llm: { status: "disabled", detail: null },
    scheduler: {
      status: "ok",
      detail: null,
      last_attempt_status: "SUCCEEDED",
      last_attempt_age_seconds: 240,
    },
  },
};

export const INFO: InfoResponse = {
  app: "Atlas AI",
  version: "0.1.0",
  environment: "development",
  dry_run_only: true,
  live_trading_supported: false,
  config: {},
};

export const REPORT: ReportView = {
  report_id: "rep-0123456789abcdef",
  report_kind: "research_summary",
  schema_version: "1",
  as_of: "2026-09-30T00:00:00Z",
  report_hash: "a".repeat(64),
  hash_verified: true,
  aggregator_version: "1",
  code_version: null,
  generated_at: "2026-09-30T00:05:00Z",
  simulated: true,
  payload: {},
};

/** A promise that never settles: the loading state stays on screen. */
export function pending<T>(): Promise<T> {
  return new Promise<T>(() => undefined);
}

export function fakeApi(overrides: Partial<AtlasApi> = {}): AtlasApi {
  return {
    readiness: () => Promise.resolve(READY),
    info: () => Promise.resolve(INFO),
    reports: () => Promise.resolve([REPORT]),
    ...overrides,
  };
}

export function renderAt(path: string, api: AtlasApi = fakeApi()) {
  return render(
    <ApiProvider api={api}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </ApiProvider>,
  );
}
