import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { FRONTEND_DIR } from "../test/sources";

/**
 * The Phase 7 documents describe the boundary this dashboard enforces. These
 * pin the final-closeout statements, so a stale "read-only" or "GET only"
 * claim cannot quietly return.
 */
const DOCS = join(FRONTEND_DIR, "..", "docs");
const phase7 = readFileSync(join(DOCS, "phase-7.md"), "utf8");
const architecture = readFileSync(join(DOCS, "architecture.md"), "utf8");

/** The text of one `## ` section, up to the next one. */
function section(text: string, heading: string): string {
  const start = text.indexOf(`\n## ${heading}`);
  expect(start, `section "${heading}"`).toBeGreaterThanOrEqual(0);
  const end = text.indexOf("\n## ", start + 4);
  return text.slice(start, end === -1 ? undefined : end);
}

const intro = phase7.slice(0, phase7.indexOf("\n## "));

describe("docs/phase-7.md", () => {
  it("does not call the completed dashboard read-only, and names its one mutation", () => {
    expect(intro).not.toMatch(/\bread-only dashboard\b/i);
    expect(intro).not.toMatch(/changes what the scheduler does/i);
    expect(intro).toMatch(/exactly one controlled mutation/);
    expect(intro).toContain("`POST /actions/research-runs`");
    expect(intro).toMatch(/scheduler process executes/);
    expect(intro).toMatch(/live trading/);
  });

  it("states the network boundary as GETs plus one bound POST, never GET only", () => {
    const step1 = section(phase7, "Step 1 - UI foundation");
    expect(step1).not.toMatch(/only (with )?same-origin GET|only GET requests|only with GET/i);
    expect(step1).toMatch(/exactly one POST primitive, hard-bound to\s+`\/actions\/research-runs`/);
    expect(step1).toMatch(/no generic write primitive and no PUT, PATCH\s+or DELETE/);
  });

  it("documents Step 5C and the deferred Logs page", () => {
    const step5c = section(phase7, "Step 5C");
    for (const topic of ["/research/specifications", "`development` or `validation` only",
      "Review before submit", "same key", "/operations/research-requests", "/jobs",
      "No report, no delivery", "Simulation only"]) {
      expect(step5c).toContain(topic);
    }
    const logs = section(phase7, "Logs - deliberately deferred");
    expect(logs).toMatch(/`system_events`/);
    expect(logs).toMatch(/no production code writes to it/);
    expect(logs).toMatch(/not a Phase 7 acceptance blocker/);
  });
});

describe("docs/architecture.md", () => {
  it("carries the Phase 6-7 current-state amendment", () => {
    const amendment = section(architecture, "12. Amendment, Phases 6-7");
    for (const fact of ["modular monolith", "python -m app.scheduler.service",
      "POST /actions/research-runs -> research_run_requests", "scheduler manual consumer",
      "Exactly one API mutation", "`pool_size=6`", "`max_overflow=0`", "`EXECUTOR_WORKERS = 2`",
      "no report or delivery", "Logs is deferred"]) {
      expect(amendment).toContain(fact);
    }
  });

  it("never claims a manual run reports or delivers", () => {
    for (const text of [phase7, architecture]) {
      expect(text).not.toMatch(/manual (research )?run[^.\n]*\b(sends|delivers|builds a report)\b/i);
    }
  });
});
