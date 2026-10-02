import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { API_PREFIXES } from "../api/paths";
import { ROUTES } from "../routes";
import { renderAt } from "../test/fakeApi";

const EXPECTED = [
  ["/", "Dashboard"],
  ["/assets", "Assets"],
  ["/run-research", "Run Research"],
  ["/jobs", "Jobs"],
  ["/reports", "Reports"],
  ["/market-data", "Market Data"],
  ["/scheduler", "Scheduler"],
  ["/logs", "Logs"],
  ["/settings", "Settings"],
] as const;

describe("routes", () => {
  it("declares exactly the Step 1 navigation, in order", () => {
    expect(ROUTES.map((route) => [route.path, route.label])).toEqual(EXPECTED);
  });

  it.each(EXPECTED)("renders %s as the %s page", async (path, label) => {
    renderAt(path);
    expect(await screen.findByRole("heading", { level: 1, name: label })).toBeInTheDocument();
  });

  it("renders a not-found page for an unknown path", async () => {
    renderAt("/no-such-page");
    expect(await screen.findByRole("heading", { level: 1, name: "Page not found" })).toBeVisible();
    expect(screen.getByRole("link", { name: "Open the dashboard" })).toHaveAttribute("href", "/");
  });

  it("never claims a path the dev proxy forwards to the API", () => {
    for (const route of ROUTES) {
      for (const prefix of API_PREFIXES) {
        expect(route.path === prefix || route.path.startsWith(`${prefix}/`)).toBe(false);
      }
    }
  });
});
