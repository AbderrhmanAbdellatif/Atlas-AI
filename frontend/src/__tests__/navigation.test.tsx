import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ROUTES } from "../routes";
import { renderAt } from "../test/fakeApi";

describe("navigation", () => {
  it("lists every route in the primary navigation", () => {
    renderAt("/");
    const nav = screen.getByRole("navigation", { name: "Primary" });
    const links = within(nav).getAllByRole("link");
    expect(links.map((link) => link.textContent)).toEqual(ROUTES.map((route) => route.label));
  });

  it("moves between pages and marks the current one", async () => {
    const user = userEvent.setup();
    renderAt("/");
    const nav = screen.getByRole("navigation", { name: "Primary" });

    expect(within(nav).getByRole("link", { name: "Dashboard" })).toHaveAttribute(
      "aria-current",
      "page",
    );

    await user.click(within(nav).getByRole("link", { name: "Jobs" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Jobs" })).toBeVisible();
    expect(within(nav).getByRole("link", { name: "Jobs" })).toHaveAttribute("aria-current", "page");
    expect(within(nav).getByRole("link", { name: "Dashboard" })).not.toHaveAttribute(
      "aria-current",
    );

    await user.click(within(nav).getByRole("link", { name: "Dashboard" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Dashboard" })).toBeVisible();
  });

  it("states the research-only mode on every page", () => {
    for (const route of ROUTES) {
      const { unmount } = renderAt(route.path);
      expect(screen.getByText("Research and simulation only")).toBeVisible();
      unmount();
    }
  });
});
