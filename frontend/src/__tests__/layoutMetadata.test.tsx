import { screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AtlasApi } from "../api/client";
import type { InfoResponse } from "../api/types";
import { fakeApi, INFO, renderAt } from "../test/fakeApi";

/**
 * P7S4C-01: the shared topbar renders /info's environment and version. Only an actual string may
 * reach React; every other runtime value - whatever TypeScript says - shows "Not reported", is
 * never converted to text, and cannot crash the page. These tests go through the full route and
 * Layout, with the type checker bypassed.
 */

const PRIVATE = "QA_PRIVATE_metadata";
const FIELDS = ["environment", "version"] as const;
type Field = (typeof FIELDS)[number];

/** A fresh value per test, so the coercion spies start at zero. */
interface Invalid {
  name: string;
  make: () => { value: unknown; coerced?: ReturnType<typeof vi.fn>[] };
}

const INVALID: Invalid[] = [
  { name: "{}", make: () => ({ value: {} }) },
  { name: "{ private }", make: () => ({ value: { private: PRIVATE } }) },
  { name: "[string]", make: () => ({ value: [PRIVATE] }) },
  { name: "[]", make: () => ({ value: [] }) },
  { name: "1", make: () => ({ value: 1 }) },
  { name: "0", make: () => ({ value: 0 }) },
  { name: "true", make: () => ({ value: true }) },
  { name: "false", make: () => ({ value: false }) },
  { name: "null", make: () => ({ value: null }) },
  { name: "undefined", make: () => ({ value: undefined }) },
  { name: "Symbol", make: () => ({ value: Symbol(PRIVATE) }) },
  { name: "function", make: () => ({ value: () => PRIVATE }) },
  // A boxed string is the case under test: typeof is "object", so it must be refused.
  { name: "boxed String", make: () => ({ value: new String(PRIVATE) }) },
  {
    name: "custom toString",
    make: () => {
      const toString = vi.fn(() => PRIVATE);
      const valueOf = vi.fn(() => PRIVATE);
      return { value: { toString, valueOf }, coerced: [toString, valueOf] };
    },
  },
  {
    name: "Symbol.toPrimitive",
    make: () => {
      const toPrimitive = vi.fn(() => PRIVATE);
      return { value: { [Symbol.toPrimitive]: toPrimitive }, coerced: [toPrimitive] };
    },
  },
];

const VALID = ["production", "0.1.0", "", "Ünïcødé 環境 🚀 ümgebung"];

function withMetadata(field: Field, value: unknown): AtlasApi {
  return fakeApi({ info: () => Promise.resolve({ ...INFO, [field]: value } as unknown as InfoResponse) });
}

async function settledSettings(): Promise<void> {
  expect(await screen.findByRole("heading", { level: 1, name: "Settings" })).toBeVisible();
  await waitFor(() => expect(screen.queryAllByRole("status")).toHaveLength(0));
}

function topbar(container: HTMLElement): HTMLElement {
  return container.querySelector(".topbar__env") as HTMLElement;
}

const consoleErrors = () => vi.spyOn(console, "error").mockImplementation(() => undefined);

afterEach(() => {
  vi.restoreAllMocks();
});

describe("topbar metadata - invalid runtime values (P7S4C-01)", () => {
  for (const field of FIELDS) {
    it.each(INVALID.map((entry) => [entry.name, entry]))(
      `${field} = %s shows "Not reported" and never reaches the page`,
      async (_name, entry) => {
        const errors = consoleErrors();
        const { value, coerced = [] } = entry.make();
        const { container } = renderAt("/settings", withMetadata(field, value));
        await settledSettings();

        // The page and the readiness sections are still rendered.
        expect(within(screen.getByRole("region", { name: "Integrations" })).getByText("Telegram")).toBeVisible();
        expect(
          within(screen.getByRole("region", { name: "Recorded scheduler activity" })).getByText("Recorded status"),
        ).toBeVisible();

        // The invalid field says so; the other field is untouched.
        const [environmentSpan, versionSpan] = [...topbar(container).children];
        if (field === "environment") {
          expect(environmentSpan).toHaveTextContent(/^Not reported$/);
          expect(versionSpan).toHaveTextContent(/^v0\.1\.0$/);
        } else {
          expect(environmentSpan).toHaveTextContent(/^development$/);
          expect(versionSpan).toHaveTextContent(/^Not reported$/);
        }

        // Nothing of the value, and no sign of a conversion, anywhere in the document.
        const html = document.documentElement.outerHTML;
        for (const needle of [PRIVATE, "[object", "Symbol(", "=>", '{"', "[]", "function"]) {
          expect(html, needle).not.toContain(needle);
        }
        for (const spy of coerced) expect(spy).not.toHaveBeenCalled();
        expect(errors).not.toHaveBeenCalled();
      },
    );
  }

  it("keeps every other page rendering when metadata is invalid", async () => {
    const errors = consoleErrors();
    const { container } = renderAt("/", withMetadata("environment", { private: PRIVATE }));
    expect(await screen.findByRole("heading", { level: 1, name: "Dashboard" })).toBeVisible();
    expect(topbar(container).children[0]).toHaveTextContent(/^Not reported$/);
    expect(container.innerHTML).not.toContain(PRIVATE);
    expect(errors).not.toHaveBeenCalled();
  });
});

describe("topbar metadata - Astra's four reproduction cases", () => {
  const CASES: [string, Field, unknown][] = [
    ["environment = { private }", "environment", { private: PRIVATE }],
    ["version = { private }", "version", { private: PRIVATE }],
    ["environment = [string]", "environment", [PRIVATE]],
    ["version = [string]", "version", [PRIVATE]],
  ];

  it.each(CASES)("%s", async (_name, field, value) => {
    const errors = consoleErrors();
    const { container } = renderAt("/settings", withMetadata(field, value));
    await settledSettings();
    expect(screen.getByRole("region", { name: "Integrations" })).toBeVisible();
    expect(screen.getByRole("region", { name: "Recorded scheduler activity" })).toBeVisible();
    expect(topbar(container)).toHaveTextContent("Not reported");
    expect(document.documentElement.outerHTML).not.toContain(PRIVATE);
    expect(errors).not.toHaveBeenCalled();
  });
});

describe("topbar metadata - valid strings render exactly as before", () => {
  for (const field of FIELDS) {
    it.each(VALID.map((value) => [JSON.stringify(value), value]))(`${field} = %s`, async (_name, value) => {
      const { container } = renderAt("/settings", withMetadata(field, value));
      await settledSettings();
      const environment = field === "environment" ? value : INFO.environment;
      const version = field === "version" ? value : INFO.version;
      expect(topbar(container).innerHTML).toBe(
        `<span>${environment}</span><span class="topbar__version">v${version}</span>`,
      );
    });
  }
});
