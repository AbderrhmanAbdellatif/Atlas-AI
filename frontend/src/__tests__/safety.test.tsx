import { screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import {
  ATTEMPT_STATUSES,
  COLLECTION_OUTCOMES,
  ISSUE_KINDS,
  ISSUE_SEVERITIES,
  JOB_TYPES,
  REPORT_KINDS,
  SPLIT_ROLES,
} from "../api/types";
import { ROUTES } from "../routes";
import { fakeApi, GROUP, page, renderAt } from "../test/fakeApi";
import { readSourceFiles } from "../test/sources";

/**
 * Atlas AI is research and simulation only. No page may offer, or even name,
 * a trading, custody or credential control - and the operational pages may
 * read the scheduler, never steer it.
 */
const FORBIDDEN =
  /\b(buy|sell|trade|trading|leverage|margin|withdraw\w*|deposit\w*|wallet|order|orders|exchange credentials?|api[ _-]?key|secret|place order|long|short)\b/i;

/** Nothing a recipient, a transport or a report's evidence could be shown as. */
const NEVER_SHOWN =
  /\b(recipient\w*|chat[ _-]?id|token|bot|request url|payload|evidence|citations?|cited_\w+|transport detail)\b/i;

/** Scheduler and TEST-policy control words. */
const NO_SCHEDULER_CONTROL =
  /\b(start|stop|pause|resume|enable|disable|cadence|authori[sz]e\w*|test policy|test consultation)\b/i;

/** What a scheduled-time grouping must never be called. */
const NOT_AN_IDENTITY = /\b(run|fire|pipeline)[ _-]?(id|identifier|identity)\b/i;

const CONTROL_ROLES = ["button", "link", "textbox", "checkbox", "radio", "combobox", "switch", "slider", "spinbutton"];
const ALLOWED_BUTTONS = new Set([
  "Retry", "Next page", "Previous page",
  // Step 5C: the Run Research page's own buttons - the one action and its review flow.
  "Review simulation run", "Submit simulation research run", "Submitting…", "Retry submission",
  "Edit request", "New request", "Refresh",
]);
const ALLOWED_SELECT_OPTIONS = new Set<string>([
  "", ...JOB_TYPES, ...ATTEMPT_STATUSES, ...REPORT_KINDS,
  // Step 3C: the configured filter, collection outcomes, issue kinds/severities.
  "true", "false", ...COLLECTION_OUTCOMES, ...ISSUE_KINDS, ...ISSUE_SEVERITIES,
  // Step 5C: the two in-sample roles. There is no held-out role.
  ...SPLIT_ROLES,
]);
/** The series picker's options are positions in the backend's page, never typed values. */
const SERIES_PICKER_OPTION = /^(\d+|selected)$/;

/** Step 3C: words the schema cannot back. */
const NO_QUALITY_CLAIM =
  /\b(tracked|healthy|unhealthy|resolved|unresolved|open issues?|coverage quality|gaps? detected|quality score|health score)\b/i;

/**
 * Step 4C: the Settings page states the backend's constant as a fact - "Live trading supported:
 * No". That one exact label is the only trading word allowed, exactly as the identifier
 * `live_trading_supported` already is in source. Any other use, or any other casing, still fails.
 */
const SAFETY_FACT_LABEL = /Live trading supported/g;

/** Every loading state has resolved, so the page shows its real content. */
async function settled(): Promise<void> {
  await screen.findByRole("heading", { level: 1 });
  await waitFor(() => expect(screen.queryAllByRole("status")).toHaveLength(0));
}

describe("safety boundary - rendered pages", () => {
  it.each(ROUTES.map((route) => [route.path]))(
    "%s offers no trading, custody, credential or scheduler control",
    async (path) => {
      renderAt(path);
      await settled();
      for (const role of CONTROL_ROLES) {
        for (const control of screen.queryAllByRole(role)) {
          const name = control.getAttribute("aria-label") ?? control.textContent ?? "";
          expect(name, `${role} "${name}" on ${path}`).not.toMatch(FORBIDDEN);
          expect(name, `${role} "${name}" on ${path}`).not.toMatch(NO_SCHEDULER_CONTROL);
        }
      }
      const text = document.body.textContent ?? "";
      expect(text).not.toMatch(NO_QUALITY_CLAIM);
      expect(text.replace(SAFETY_FACT_LABEL, "")).not.toMatch(FORBIDDEN);
      expect(text).not.toMatch(NEVER_SHOWN);
      expect(text).not.toMatch(NOT_AN_IDENTITY);
    },
  );

  it("has no form or free-text input, and only read-only controls", async () => {
    for (const route of ROUTES) {
      const { unmount, container } = renderAt(route.path);
      await settled();
      expect(container.querySelector("form, input, textarea, [contenteditable]")).toBeNull();
      for (const button of screen.queryAllByRole("button")) {
        expect(ALLOWED_BUTTONS.has(button.textContent ?? ""), `${route.path}: ${button.textContent}`).toBe(true);
        expect(button.getAttribute("type")).toBe("button");
      }
      for (const select of container.querySelectorAll("select")) {
        const picker = select.closest(".picker") !== null;
        for (const option of select.options) {
          const allowed = picker
            ? option.value === "" || SERIES_PICKER_OPTION.test(option.value)
            : ALLOWED_SELECT_OPTIONS.has(option.value);
          expect(allowed, `${route.path}: ${option.value}`).toBe(true);
        }
      }
      for (const link of container.querySelectorAll("a")) {
        const href = link.getAttribute("href") ?? "";
        expect(href.startsWith("/") || href.startsWith("#"), `${route.path}: ${href}`).toBe(true);
      }
      unmount();
    }
  });

  it("labels a scheduled-time grouping as a grouping, never as a run identity", async () => {
    renderAt("/");
    expect(await screen.findByText("Scheduled-time grouping")).toBeVisible();
    expect(document.body.textContent ?? "").not.toMatch(NOT_AN_IDENTITY);
  });

  it("shows the backend's stage state even when the counts would suggest another", async () => {
    // A frontend that recomputed state from counts would show "succeeded" here.
    const contradictory = {
      ...GROUP,
      stages: GROUP.stages.map((stage) => ({
        ...stage,
        state: "failed" as const,
        counts: { failed: 0, running: 0, no_attempt: 0, skipped: 0, succeeded: 4 },
      })),
    };
    renderAt("/", fakeApi({ scheduledGroups: () => Promise.resolve(page([contradictory])) }));
    await screen.findByText("Scheduled-time grouping");
    const badges = [...document.querySelectorAll(".pipeline [data-status]")];
    expect(badges.map((badge) => badge.getAttribute("data-status"))).toEqual([
      "failed", "failed", "failed", "failed",
    ]);
    expect(screen.getAllByText("4 succeeded")).toHaveLength(4);
  });
});

describe("safety boundary - application source", () => {
  const files = readSourceFiles({ includeTests: false }).map((file) => ({
    ...file,
    // Comments may explain the rules; shipped strings and identifiers may not.
    code: file.text.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, ""),
  }));

  it("keeps trading words out of the application source", () => {
    for (const file of files) {
      const code = file.code.replace(/live_trading_supported|"Live trading supported"/g, "");
      expect(code, file.path).not.toMatch(FORBIDDEN);
    }
  });

  it("has no recipient, payload or evidence field anywhere", () => {
    for (const file of files) {
      expect(file.code, file.path).not.toMatch(/recipient|payload|evidence|cited_|chat_id|token/i);
    }
  });

  it("makes no market quality, tracking or open/resolved claim", () => {
    for (const file of files) {
      expect(file.code, file.path).not.toMatch(NO_QUALITY_CLAIM);
      expect(file.code, file.path).not.toMatch(/metadata_snapshot|collection_run_id|raw_response/);
    }
  });

  it("never decodes, builds or edits a cursor", () => {
    for (const file of files) {
      expect(file.code, file.path).not.toMatch(/\batob\b|\bbtoa\b|base64|Buffer\b|TextDecoder|JSON\.parse/);
      expect(file.code, file.path).not.toMatch(/cursor\s*\+|\+\s*cursor|cursor\.(slice|split|replace|substring)/i);
    }
  });

  it("has no offset pagination", () => {
    for (const file of files) {
      expect(file.code, file.path).not.toMatch(/\boffset\b|\bskip:|page=\d|pageNumber\s*\*/);
    }
  });

  it("never recomputes a stage state", () => {
    for (const file of files) {
      // State is only ever read from `stage.state`; no code assigns or derives one.
      expect(file.code, file.path).not.toMatch(/state\s*[:=]\s*["'](failed|running|no_attempt|skipped|succeeded|not_scheduled)["']/);
    }
  });
});
