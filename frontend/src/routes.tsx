import type { ReactNode } from "react";
import { AssetsPage } from "./pages/AssetsPage";
import { DashboardPage } from "./pages/DashboardPage";
import { JobsPage } from "./pages/JobsPage";
import { MarketDataPage } from "./pages/MarketDataPage";
import { PlaceholderPage } from "./pages/PlaceholderPage";
import { ReportsPage } from "./pages/ReportsPage";
import { SchedulerPage } from "./pages/SchedulerPage";

export interface AppRoute {
  path: string;
  label: string;
  element: ReactNode;
}

interface PlannedPage {
  path: string;
  label: string;
  purpose: string;
  needs: string[];
}

/**
 * Pages that exist as routes only, until the backend has a read for them. ``needs`` lists the read
 * endpoints the backend does not have yet; nothing on these pages acts.
 */
const PLANNED: PlannedPage[] = [
  {
    path: "/run-research",
    label: "Run Research",
    purpose: "Request an approved research run. Actions arrive in a later step.",
    needs: ["an approved backend research action"],
  },
  {
    path: "/logs",
    label: "Logs",
    purpose: "System events recorded by the backend.",
    needs: ["GET /system-events"],
  },
  {
    path: "/settings",
    label: "Settings",
    purpose: "The backend's redacted runtime configuration. Read-only.",
    needs: ["a settings view over GET /info"],
  },
];

function planned(path: string): AppRoute {
  const page = PLANNED.find((entry) => entry.path === path);
  if (!page) throw new Error(`No planned page at ${path}`);
  return {
    path: page.path,
    label: page.label,
    element: <PlaceholderPage title={page.label} purpose={page.purpose} needs={page.needs} />,
  };
}

/** The navigation, in order. Pages without a backend read yet are placeholders. */
export const ROUTES: AppRoute[] = [
  { path: "/", label: "Dashboard", element: <DashboardPage /> },
  { path: "/assets", label: "Assets", element: <AssetsPage /> },
  planned("/run-research"),
  { path: "/jobs", label: "Jobs", element: <JobsPage /> },
  { path: "/reports", label: "Reports", element: <ReportsPage /> },
  { path: "/market-data", label: "Market Data", element: <MarketDataPage /> },
  { path: "/scheduler", label: "Scheduler", element: <SchedulerPage /> },
  planned("/logs"),
  planned("/settings"),
];
