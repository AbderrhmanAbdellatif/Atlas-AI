import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ROUTES } from "../routes";
import { renderAt } from "../test/fakeApi";
import { readSourceFiles } from "../test/sources";

/**
 * Atlas AI is research and simulation only. No page may offer, or even name,
 * a trading, custody or credential control.
 */
const FORBIDDEN =
  /\b(buy|sell|trade|trading|leverage|margin|withdraw\w*|deposit\w*|wallet|order|orders|exchange credentials?|api[ _-]?key|secret|place order|long|short)\b/i;

const CONTROL_ROLES = ["button", "link", "textbox", "checkbox", "radio", "combobox", "switch", "slider", "spinbutton"];

describe("safety boundary", () => {
  it.each(ROUTES.map((route) => [route.path]))(
    "%s offers no trading, custody or credential control",
    async (path) => {
      renderAt(path);
      await screen.findByRole("heading", { level: 1 });
      for (const role of CONTROL_ROLES) {
        for (const control of screen.queryAllByRole(role)) {
          const name = control.getAttribute("aria-label") ?? control.textContent ?? "";
          expect(name, `${role} "${name}" on ${path}`).not.toMatch(FORBIDDEN);
        }
      }
      expect(document.body.textContent ?? "").not.toMatch(FORBIDDEN);
    },
  );

  it("has no form, text input or mutation control on any page", async () => {
    for (const route of ROUTES) {
      const { unmount, container } = renderAt(route.path);
      await screen.findByRole("heading", { level: 1 });
      expect(container.querySelector("form, input, textarea, select")).toBeNull();
      const buttons = screen.queryAllByRole("button").map((button) => button.textContent);
      expect(buttons.every((label) => label === "Retry")).toBe(true);
      unmount();
    }
  });

  it("keeps forbidden words out of the application source", () => {
    for (const file of readSourceFiles({ includeTests: false })) {
      // Comments may explain the rule; shipped strings and identifiers may not.
      const code = file.text.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
      const exceptions = /live_trading_supported/g;
      expect(code.replace(exceptions, ""), file.path).not.toMatch(FORBIDDEN);
    }
  });
});
