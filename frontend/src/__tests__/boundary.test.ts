import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { FRONTEND_DIR, readSourceFiles, SRC_DIR } from "../test/sources";

const IMPORT = /(?:import|export)\s[^"']*?from\s*["']([^"']+)["']|import\s*\(\s*["']([^"']+)["']\s*\)|import\s+["']([^"']+)["']/g;

function specifiers(text: string): string[] {
  return [...text.matchAll(IMPORT)].map((match) => match[1] ?? match[2] ?? match[3] ?? "");
}

const pkg = JSON.parse(readFileSync(join(FRONTEND_DIR, "package.json"), "utf8")) as {
  dependencies: Record<string, string>;
  devDependencies: Record<string, string>;
};
const RUNTIME_PACKAGES = Object.keys(pkg.dependencies);
const ALL_PACKAGES = [...RUNTIME_PACKAGES, ...Object.keys(pkg.devDependencies)];

function packageName(specifier: string): string {
  const parts = specifier.split("/");
  return specifier.startsWith("@") ? parts.slice(0, 2).join("/") : (parts[0] ?? "");
}

describe("frontend/backend boundary", () => {
  const appFiles = readSourceFiles({ includeTests: false });
  const allFiles = readSourceFiles({ includeTests: true });

  it("finds the source tree", () => {
    expect(appFiles.length).toBeGreaterThan(10);
  });

  it("never imports anything from outside frontend/src", () => {
    for (const file of allFiles) {
      for (const specifier of specifiers(file.text)) {
        if (!specifier.startsWith(".")) continue;
        const target = resolve(dirname(file.absolute), specifier);
        expect(target.startsWith(SRC_DIR), `${file.path} imports ${specifier}`).toBe(true);
      }
    }
  });

  it("never imports backend code or Python modules", () => {
    for (const file of allFiles) {
      for (const specifier of specifiers(file.text)) {
        expect(specifier, file.path).not.toMatch(/(^|\/)app(\/|$)|\.py$|^atlas/);
      }
    }
  });

  it("application code imports only declared runtime packages", () => {
    for (const file of appFiles) {
      for (const specifier of specifiers(file.text)) {
        if (specifier.startsWith(".")) continue;
        expect(RUNTIME_PACKAGES, `${file.path} imports ${specifier}`).toContain(packageName(specifier));
      }
    }
  });

  it("tests import only declared packages or node builtins", () => {
    for (const file of allFiles) {
      for (const specifier of specifiers(file.text)) {
        if (specifier.startsWith(".") || specifier.startsWith("node:")) continue;
        expect(ALL_PACKAGES, `${file.path} imports ${specifier}`).toContain(packageName(specifier));
      }
    }
  });

  it("lets only the HTTP client touch the network", () => {
    for (const file of appFiles) {
      if (file.path === "api/http.ts") continue;
      expect(file.text, file.path).not.toMatch(/\bfetch\s*\(|XMLHttpRequest|WebSocket|EventSource|sendBeacon/);
    }
  });

  it("issues GET everywhere except one POST, in the HTTP client", () => {
    const posts: string[] = [];
    for (const file of appFiles) {
      // No other verb exists anywhere, in any casing.
      expect(file.text, file.path).not.toMatch(/["'`](PUT|PATCH|DELETE)["'`]/i);
      for (const match of file.text.matchAll(/method:\s*["'`]([A-Za-z]+)["'`]/g)) {
        expect(["GET", "POST"], `${file.path}: ${match[1]}`).toContain(match[1]);
        if (match[1] === "POST") posts.push(file.path);
      }
      // A method is always a literal, never a variable a caller could set.
      expect(file.text, file.path).not.toMatch(/method:\s*[^"'`\s]/);
      expect(file.text, file.path).not.toMatch(/["'`]post["'`]/);
    }
    expect(posts).toEqual(["api/http.ts"]);
  });

  it("binds the one POST to the research-run action, with no general mutation", () => {
    const http = appFiles.find((file) => file.path === "api/http.ts")!.text;
    const exported = [...http.matchAll(/export\s+(?:async\s+)?function\s+(\w+)/g)].map((match) => match[1]);
    expect(exported.sort()).toEqual(["assertApiPath", "getJson", "postResearchRun"]);
    // The action takes a submission and a key - never a path, a URL, a method or a body.
    expect(http).toMatch(
      /export async function postResearchRun\(\s*submission: ResearchRunSubmission,\s*idempotencyKey: string,?\s*\): Promise<ActionAnswer>/,
    );
    expect(http.match(/\bfetch\s*\(/g)).toHaveLength(2);
    expect(http).toMatch(/fetch\(RESEARCH_RUN_ACTION, \{\s*method: "POST",/);
    expect(http).toMatch(/fetch\(url, \{\s*method: "GET",/);
  });

  it("names the action path in one place only", () => {
    for (const file of appFiles) {
      const names = [...file.text.matchAll(/["'`](\/actions[^"'`]*)["'`]/g)].map((match) => match[1]);
      if (file.path === "api/paths.ts") {
        expect(names.sort()).toEqual(["/actions", "/actions/research-runs"]);
      } else {
        expect(names, file.path).toEqual([]);
      }
    }
  });

  it("lets only the API layer name backend paths", () => {
    for (const file of appFiles) {
      if (file.path.startsWith("api/")) continue;
      expect(file.text, file.path).not.toMatch(/["'`]\/(health|info|research|operations|actions)\b/);
    }
  });
});
