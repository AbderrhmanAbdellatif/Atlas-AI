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

  it("issues no request method other than GET", () => {
    for (const file of appFiles) {
      expect(file.text, file.path).not.toMatch(/method:\s*["'](POST|PUT|PATCH|DELETE)["']/i);
    }
  });

  it("lets only the API layer name backend paths", () => {
    for (const file of appFiles) {
      if (file.path.startsWith("api/")) continue;
      expect(file.text, file.path).not.toMatch(/["'`]\/(health|info|research|operations)\b/);
    }
  });
});
