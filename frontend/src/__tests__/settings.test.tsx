import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { createHttpApi, type AtlasApi } from "../api/client";
import { ApiError } from "../api/http";
import type { InfoConfig, InfoResponse, ReadinessResponse } from "../api/types";
import { ROUTES } from "../routes";
import { fakeApi, INFO, pending, READY, renderAt } from "../test/fakeApi";
import { readSourceFiles } from "../test/sources";

/** Step 4C: the read-only Settings page over GET /info and GET /health/ready. */

const SECTIONS = [
  "Application",
  "Safety",
  "Market data configuration",
  "Scheduler configuration",
  "Recorded scheduler activity",
  "Research policy",
  "Integrations",
];

/** The twelve allowlisted settings. A key added to or removed from InfoConfig breaks the build here. */
const CONFIG_KEYS: Record<keyof InfoConfig, true> = {
  exchange_id: true,
  market_symbols: true,
  market_timeframes: true,
  collection_interval_seconds: true,
  scheduler_enabled: true,
  scheduler_timezone: true,
  scheduler_collection_enabled: true,
  scheduler_pipeline_interval_seconds: true,
  scheduler_reconciliation_interval_seconds: true,
  scheduler_misfire_grace_seconds: true,
  max_test_consultations_per_specification: true,
  atlas_allow_new_test_consultation: true,
};

/** Settings fields the dashboard must never model, request or show (Step 4C §10). */
const FORBIDDEN_FIELDS = [
  "telegram_chat_id",
  "telegram_bot_token",
  "telegram_recipients",
  "telegram_enabled",
  "telegram_request_timeout_seconds",
  "database_url",
  "database_pool_size",
  "database_pool_timeout_seconds",
  "database_connect_timeout_seconds",
  "llm_api_key",
  "llm_model",
  "llm_provider",
  "llm_request_timeout_seconds",
  "api_host",
  "api_port",
  "scheduler_research_jobs",
  "scheduler_report_jobs",
  "scheduler_delivery_recipients",
  "scheduler_attempt_lease_seconds",
  "scheduler_longest_expected_job_seconds",
  "exchange_request_timeout_seconds",
  "exchange_max_retries",
  "exchange_retry_backoff_seconds",
  "delivery_max_attempts",
  "delivery_unknown_policy",
  "delivery_unknown_resend_after_seconds",
  "arbitrary_future_setting",
];

/** Planted where no key is declared: none of it may reach the page. */
const SENTINELS = {
  telegram_chat_id: "-1009999",
  telegram_bot_token: "424242:SENTINELtokenabcdefghijklmnopqrstuvwxyz",
  telegram_recipients: "ops=-100888777",
  database_url: "postgresql+psycopg://dbuser_sentinel:dbpass_sentinel@dbhost.sentinel:6543/dbname_sentinel",
  credential_url: "https://user_sentinel:pass_sentinel@private.sentinel.example/x",
  scheduler_delivery_recipients: "recipient_name_SENTINEL",
  scheduler_report_jobs: "hash_SENTINEL:VALIDATION",
  llm_api_key: "llmkey_SENTINEL",
  arbitrary_future_setting: "future_SENTINEL",
};
const SENTINEL_NEEDLES = [
  "sentinel",
  "-1009999",
  "100888777",
  "424242",
  "6543",
  ...Object.keys(SENTINELS),
];

function withInfo(overrides: Record<string, unknown>): AtlasApi {
  return fakeApi({ info: () => Promise.resolve({ ...INFO, ...overrides } as unknown as InfoResponse) });
}

function withConfig(overrides: Record<string, unknown>): AtlasApi {
  return withInfo({ config: { ...INFO.config, ...overrides } });
}

function withReadiness(body: unknown, base: AtlasApi = fakeApi()): AtlasApi {
  return { ...base, readiness: () => Promise.resolve(body as ReadinessResponse) };
}

async function settled(): Promise<void> {
  await screen.findByRole("heading", { level: 1, name: "Settings" });
  await waitFor(() => expect(screen.queryAllByRole("status")).toHaveLength(0));
}

function section(name: string): HTMLElement {
  return screen.getByRole("region", { name });
}

/** The rendered value next to a label, as text. */
function valueOf(sectionName: string, label: string): string {
  const term = within(section(sectionName)).getByText(label, { selector: "dt" });
  return term.nextElementSibling?.textContent ?? "";
}

describe("Settings page - sections, values and provenance", () => {
  it("renders the real Settings page, not the placeholder", async () => {
    renderAt("/settings");
    await settled();
    expect(screen.queryByText(/This page is not built yet/)).toBeNull();
    const headings = screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent);
    expect(headings).toEqual(SECTIONS);
  });

  it("shows application metadata from /info", async () => {
    renderAt("/settings");
    await settled();
    expect(within(section("Application")).getByText("Application metadata (/info)")).toBeVisible();
    expect(valueOf("Application", "Application name")).toBe("Atlas AI");
    expect(valueOf("Application", "Version")).toBe("0.1.0");
    expect(valueOf("Application", "Environment")).toBe("development");
  });

  it("states the safety constants as facts, with no control", async () => {
    renderAt("/settings");
    await settled();
    const safety = section("Safety");
    expect(within(safety).getByText("Fixed in code")).toBeVisible();
    expect(valueOf("Safety", "Dry-run only")).toContain("On");
    expect(valueOf("Safety", "Live trading supported")).toContain("No");
    expect(within(safety).queryAllByRole("button")).toHaveLength(0);
  });

  it("labels market data configuration as API process settings", async () => {
    renderAt("/settings");
    await settled();
    const market = section("Market data configuration");
    expect(within(market).getByText("API process settings (/info)")).toBeVisible();
    expect(within(market).getByText("The scheduler process may be configured differently.")).toBeVisible();
    expect(valueOf("Market data configuration", "Exchange")).toBe("binance");
    const symbols = within(market).getByText("Symbols", { selector: "dt" }).nextElementSibling as HTMLElement;
    expect(within(symbols).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "BTC/USDT",
      "ETH/USDT",
    ]);
    const timeframes = within(market).getByText("Timeframes", { selector: "dt" }).nextElementSibling as HTMLElement;
    expect(within(timeframes).getAllByRole("listitem").map((item) => item.textContent)).toEqual(["1h", "4h"]);
    expect(valueOf("Market data configuration", "Collection interval")).toBe("15 min (900 s)");
  });

  it("labels scheduler configuration as API process settings, not as a running process", async () => {
    renderAt("/settings");
    await settled();
    const scheduler = section("Scheduler configuration");
    expect(within(scheduler).getByText("API process settings (/info)")).toBeVisible();
    expect(
      within(scheduler).getByText("This does not prove the scheduler process is currently running."),
    ).toBeVisible();
    expect(valueOf("Scheduler configuration", "Scheduler")).toBe("Enabled");
    expect(valueOf("Scheduler configuration", "Timezone")).toBe("UTC");
    expect(valueOf("Scheduler configuration", "Market data collection")).toBe("Enabled");
    expect(valueOf("Scheduler configuration", "Pipeline interval")).toBe("1 h (3600 s)");
    expect(valueOf("Scheduler configuration", "Reconciliation interval")).toBe("Not configured");
    expect(valueOf("Scheduler configuration", "Misfire grace period")).toBe("1 min (60 s)");
  });

  it("shows unset scheduler intervals as not configured, never as zero", async () => {
    renderAt(
      "/settings",
      withConfig({ scheduler_pipeline_interval_seconds: null, scheduler_reconciliation_interval_seconds: null }),
    );
    await settled();
    expect(valueOf("Scheduler configuration", "Pipeline interval")).toBe("Not configured");
    expect(valueOf("Scheduler configuration", "Reconciliation interval")).toBe("Not configured");
    expect(section("Scheduler configuration").textContent).not.toMatch(/\b0 s\b/);
  });

  it("shows recorded scheduler activity from /health/ready with its own provenance", async () => {
    renderAt("/settings");
    await settled();
    const activity = section("Recorded scheduler activity");
    expect(within(activity).getByText("Recorded in database (/health/ready)")).toBeVisible();
    expect(valueOf("Recorded scheduler activity", "Recorded status")).toBe("●ok");
    expect(valueOf("Recorded scheduler activity", "Last attempt")).toBe("●succeeded");
    expect(valueOf("Recorded scheduler activity", "Last attempt started")).toBe("4 min ago");
  });

  it("keeps API settings and recorded scheduler state visibly distinct when they disagree", async () => {
    const neverRan = withReadiness(
      {
        ...READY,
        components: {
          ...READY.components,
          scheduler: { status: "disabled", detail: null, last_attempt_status: null, last_attempt_age_seconds: null },
        },
      },
      withConfig({ scheduler_enabled: true }),
    );
    renderAt("/settings", neverRan);
    await settled();
    expect(valueOf("Scheduler configuration", "Scheduler")).toBe("Enabled");
    expect(valueOf("Recorded scheduler activity", "Recorded status")).toBe("○disabled");
    expect(valueOf("Recorded scheduler activity", "Last attempt")).toBe("No attempt recorded");
    expect(valueOf("Recorded scheduler activity", "Last attempt started")).toBe("No attempt recorded");
  });

  it("does not resolve the opposite disagreement either", async () => {
    const failing = withReadiness(
      {
        ...READY,
        components: {
          ...READY.components,
          scheduler: { status: "degraded", detail: null, last_attempt_status: "FAILED", last_attempt_age_seconds: 30 },
        },
      },
      withConfig({ scheduler_enabled: false, scheduler_collection_enabled: false }),
    );
    renderAt("/settings", failing);
    await settled();
    expect(valueOf("Scheduler configuration", "Scheduler")).toBe("Disabled");
    expect(valueOf("Scheduler configuration", "Market data collection")).toBe("Disabled");
    expect(valueOf("Recorded scheduler activity", "Recorded status")).toBe("▲degraded");
    expect(valueOf("Recorded scheduler activity", "Last attempt")).toBe("■failed");
    expect(valueOf("Recorded scheduler activity", "Last attempt started")).toBe("30 s ago");
  });

  it("shows the research policy read-only", async () => {
    renderAt("/settings", withConfig({ max_test_consultations_per_specification: 2, atlas_allow_new_test_consultation: true }));
    await settled();
    const policy = section("Research policy");
    expect(within(policy).getByText("API process settings (/info)")).toBeVisible();
    expect(valueOf("Research policy", "Held-out TEST consultations per specification")).toBe("2");
    expect(valueOf("Research policy", "New TEST consultations allowed for scheduled runs")).toBe("Yes");
    expect(within(policy).queryAllByRole("button")).toHaveLength(0);
  });

  it("shows integration status words only", async () => {
    renderAt(
      "/settings",
      withReadiness({
        ...READY,
        components: {
          ...READY.components,
          telegram: { status: "ok", detail: "chat -1009999 via bot 424242:SENTINELtoken" },
          llm: { status: "degraded", detail: "llmkey_SENTINEL" },
        },
      }),
    );
    await settled();
    const integrations = section("Integrations");
    expect(within(integrations).getByText("API process readiness report (/health/ready)")).toBeVisible();
    expect(valueOf("Integrations", "Telegram")).toBe("●ok");
    expect(valueOf("Integrations", "LLM")).toBe("▲degraded");
    expect(integrations.innerHTML).not.toMatch(/sentinel|1009999|424242/i);
  });
});

describe("Settings page - unexpected and malicious input", () => {
  it("never renders a key the backend did not declare", async () => {
    const api = withReadiness(
      {
        ...READY,
        database_url: SENTINELS.database_url,
        components: {
          ...READY.components,
          scheduler: { ...READY.components.scheduler, detail: SENTINELS.credential_url, ...SENTINELS },
          telegram: { status: "ok", detail: SENTINELS.telegram_chat_id, ...SENTINELS },
          database_url: { status: "ok", detail: SENTINELS.database_url },
          arbitrary_future_setting: { status: "ok", detail: SENTINELS.arbitrary_future_setting },
        },
      },
      withInfo({ ...SENTINELS, config: { ...INFO.config, ...SENTINELS } }),
    );
    const { container } = renderAt("/settings", api);
    await settled();
    const html = container.innerHTML.toLowerCase();
    for (const needle of SENTINEL_NEEDLES) {
      expect(html, needle).not.toContain(needle.toLowerCase());
    }
    // The declared values are still shown.
    expect(valueOf("Market data configuration", "Exchange")).toBe("binance");
  });

  it("shows a declared field of the wrong type as not reported, never raw", async () => {
    const wrong = withInfo({
      app: ["Atlas AI"],
      version: 1,
      environment: null,
      dry_run_only: "true",
      live_trading_supported: "false",
      config: {
        exchange_id: { name: "obj_SENTINEL" },
        market_symbols: "BTC/USDT",
        market_timeframes: ["1h", { tf: "tf_SENTINEL" }],
        collection_interval_seconds: "900",
        scheduler_enabled: "true",
        scheduler_timezone: 7,
        scheduler_collection_enabled: 1,
        scheduler_pipeline_interval_seconds: -5,
        scheduler_reconciliation_interval_seconds: 1.5,
        scheduler_misfire_grace_seconds: [60],
        max_test_consultations_per_specification: true,
        atlas_allow_new_test_consultation: "yes",
      },
    });
    const { container } = renderAt(
      "/settings",
      withReadiness(
        {
          ...READY,
          components: {
            telegram: { status: { nested: "status_SENTINEL" } },
            scheduler: { status: "running_SENTINEL", last_attempt_status: "DONE", last_attempt_age_seconds: "240" },
          },
        },
        wrong,
      ),
    );
    await settled();
    const notReported = (name: string) =>
      within(section(name)).queryAllByText("Not reported").length;
    expect(notReported("Application")).toBe(3);
    expect(notReported("Safety")).toBe(2);
    expect(notReported("Market data configuration")).toBe(4);
    expect(notReported("Scheduler configuration")).toBe(6);
    expect(notReported("Research policy")).toBe(2);
    expect(notReported("Recorded scheduler activity")).toBe(3);
    expect(notReported("Integrations")).toBe(2);
    expect(container.innerHTML).not.toMatch(/sentinel|\[object|running_|DONE/i);
    const main = container.querySelector("main")?.textContent ?? "";
    expect(main).not.toMatch(/\b(true|false|yes|null|900|240)\b/i);
    // Nothing on the page was coerced into a value.
    expect(section("Scheduler configuration").textContent).not.toMatch(/Enabled|Disabled|\d+ s/);
  });

  it("survives /info with no config object at all", async () => {
    renderAt("/settings", withInfo({ config: null }));
    await settled();
    expect(within(section("Market data configuration")).getAllByText("Not reported")).toHaveLength(4);
    expect(within(section("Scheduler configuration")).getAllByText("Not reported")).toHaveLength(6);
    expect(within(section("Research policy")).getAllByText("Not reported")).toHaveLength(2);
    expect(valueOf("Application", "Application name")).toBe("Atlas AI");
  });

  it("survives a readiness body with no components", async () => {
    renderAt("/settings", withReadiness({ status: "ok", version: "0.1.0" }));
    await settled();
    expect(within(section("Recorded scheduler activity")).getAllByText("Not reported")).toHaveLength(3);
    expect(within(section("Integrations")).getAllByText("Not reported")).toHaveLength(2);
  });
});

describe("Settings page - loading, errors and degraded readiness", () => {
  it("loads /info and /health/ready independently", async () => {
    renderAt("/settings", fakeApi({ info: () => pending<InfoResponse>() }));
    await screen.findByRole("heading", { level: 1, name: "Settings" });
    expect(await within(section("Integrations")).findByText("Telegram")).toBeVisible();
    for (const name of ["Application", "Safety", "Market data configuration", "Scheduler configuration", "Research policy"]) {
      expect(within(section(name)).getByRole("status")).toHaveTextContent(/Loading/);
    }
    expect(within(section("Recorded scheduler activity")).queryByRole("status")).toBeNull();
  });

  it("shows readiness sections while /health/ready is still loading separately", async () => {
    renderAt("/settings", fakeApi({ readiness: () => pending<ReadinessResponse>() }));
    expect(await screen.findByText("Application metadata (/info)")).toBeVisible();
    expect(within(section("Recorded scheduler activity")).getByRole("status")).toHaveTextContent(/Loading/);
    expect(within(section("Integrations")).getByRole("status")).toHaveTextContent(/Loading/);
  });

  it("shows an /info failure with its request id and keeps readiness sections", async () => {
    const error = new ApiError("http", "/info", "The API answered 500 for /info.", 500, "req-info-7");
    renderAt("/settings", fakeApi({ info: () => Promise.reject(error) }));
    await settled();
    const alert = within(section("Market data configuration")).getByRole("alert");
    expect(alert).toHaveTextContent("The API answered 500 for /info.");
    expect(alert).toHaveTextContent("req-info-7");
    expect(within(alert).getByRole("button", { name: "Retry" })).toBeVisible();
    expect(valueOf("Integrations", "Telegram")).toBe("○disabled");
  });

  it("shows a readiness failure and keeps the /info sections", async () => {
    const error = new ApiError("network", "/health/ready", "Could not reach the API at /health/ready.");
    renderAt("/settings", fakeApi({ readiness: () => Promise.reject(error) }));
    await settled();
    expect(within(section("Recorded scheduler activity")).getByRole("alert")).toHaveTextContent(
      "Could not reach the API at /health/ready.",
    );
    expect(within(section("Integrations")).getByRole("alert")).toBeVisible();
    expect(valueOf("Scheduler configuration", "Scheduler")).toBe("Enabled");
  });

  it("treats a degraded 503 readiness body as data, through the real client", async () => {
    const degraded = {
      status: "degraded",
      version: "0.1.0",
      components: {
        database: { status: "error", detail: "dependency unavailable" },
        telegram: { status: "disabled", detail: null },
        llm: { status: "disabled", detail: null },
        scheduler: { status: "degraded", detail: "dependency unavailable" },
      },
    };
    const fetchMock = vi.fn((input: unknown) => {
      const url = String(input);
      const [body, status] = url.startsWith("/health/ready") ? [degraded, 503] : [INFO, 200];
      return Promise.resolve(
        new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } }),
      );
    });
    vi.stubGlobal("fetch", fetchMock);
    renderAt("/settings", createHttpApi());
    await settled();
    expect(screen.queryAllByRole("alert")).toHaveLength(0);
    expect(valueOf("Recorded scheduler activity", "Recorded status")).toBe("▲degraded");
    expect(valueOf("Recorded scheduler activity", "Last attempt")).toBe("Not reported");
    expect(section("Recorded scheduler activity").textContent).not.toContain("dependency unavailable");
    const requested = fetchMock.mock.calls.map((call) => String(call[0]).split("?")[0]);
    expect(new Set(requested)).toEqual(new Set(["/info", "/health/ready"]));
  });
});

describe("Settings page - boundary", () => {
  it("reads only /info and /health/ready", async () => {
    const calls: string[] = [];
    const base = fakeApi();
    const api = Object.fromEntries(
      Object.entries(base).map(([name, method]) => [
        name,
        (...args: unknown[]) => {
          calls.push(name);
          return (method as (...a: unknown[]) => unknown)(...args);
        },
      ]),
    ) as unknown as AtlasApi;
    renderAt("/settings", api);
    await settled();
    expect(new Set(calls)).toEqual(new Set(["info", "readiness"]));
  });

  it("has no form, input, toggle or mutation control", async () => {
    const { container } = renderAt("/settings");
    await settled();
    expect(
      container.querySelector("form, input, select, textarea, [contenteditable], [role=switch], [role=checkbox]"),
    ).toBeNull();
    expect(screen.queryAllByRole("button")).toHaveLength(0);
    const main = container.querySelector("main") as HTMLElement;
    expect(within(main).queryAllByRole("link")).toHaveLength(0);
    expect(main.textContent).not.toMatch(/\b(Save|Apply|Update|Edit|Start|Stop|Pause|Resume|Enable|Disable)\b/);
  });

  it("allows the safety label nowhere but the Settings page", async () => {
    for (const route of ROUTES) {
      const { unmount } = renderAt(route.path);
      await screen.findByRole("heading", { level: 1 });
      await waitFor(() => expect(screen.queryAllByRole("status")).toHaveLength(0));
      const text = document.body.textContent ?? "";
      if (route.path === "/settings") {
        expect(text.match(/Live trading supported/g)).toHaveLength(1);
      } else {
        expect(text).not.toContain("Live trading supported");
      }
      unmount();
    }
  });

  it("keeps the topbar's environment and version on the Settings page", async () => {
    const { container } = renderAt("/settings");
    await settled();
    const topbar = container.querySelector(".topbar__env") as HTMLElement;
    expect(topbar).toHaveTextContent("development");
    expect(topbar).toHaveTextContent("v0.1.0");
  });

  it("keeps Logs a placeholder", async () => {
    renderAt("/logs");
    expect(await screen.findByRole("heading", { level: 1, name: "Logs" })).toBeVisible();
    expect(screen.getByText(/This page is not built yet/)).toBeVisible();
  });

  it("models exactly the twelve allowlisted settings", () => {
    expect(Object.keys(CONFIG_KEYS).sort()).toEqual(Object.keys(INFO.config).sort());
    expect(Object.keys(CONFIG_KEYS)).toHaveLength(12);
  });

  const appFiles = readSourceFiles({ includeTests: false });

  it("never names a forbidden setting in application source", () => {
    for (const file of appFiles) {
      for (const name of FORBIDDEN_FIELDS) {
        expect(file.text.includes(name), `${file.path} names ${name}`).toBe(false);
      }
    }
  });

  it("never walks a response's keys on the Settings page", () => {
    const settingsFiles = appFiles.filter((file) => /^pages\/(SettingsPage\.tsx|settingsReadings\.ts)$/.test(file.path));
    expect(settingsFiles).toHaveLength(2);
    for (const file of settingsFiles) {
      const code = file.text.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
      expect(code, file.path).not.toMatch(/Object\.(keys|values|entries|assign)|for\s*\([^)]*\bin\b|JSON\.stringify/);
      expect(code, file.path).not.toMatch(/\.\.\.\s*(info|config|readiness|components|data)\b/);
      expect(code, file.path).not.toMatch(/dangerouslySetInnerHTML/);
    }
  });
});
