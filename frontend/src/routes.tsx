import type { ReactNode } from "react";
import { AssetsPage } from "./pages/AssetsPage";
import { DashboardPage } from "./pages/DashboardPage";
import { JobsPage } from "./pages/JobsPage";
import { MarketDataPage } from "./pages/MarketDataPage";
import { PlaceholderPage } from "./pages/PlaceholderPage";
import { ReportsPage } from "./pages/ReportsPage";
import { RunResearchPage } from "./pages/RunResearchPage";
import { SchedulerPage } from "./pages/SchedulerPage";
import { SettingsPage } from "./pages/SettingsPage";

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
    path: "/logs",
    label: "Logs",
    purpose: "System events recorded by the backend.",
    needs: ["GET /system-events"],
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

/** The navigation, in order. Logs has no backend read yet and stays a placeholder. */
export const ROUTES: AppRoute[] = [
  { path: "/", label: "Dashboard", element: <DashboardPage /> },
  { path: "/assets", label: "Assets", element: <AssetsPage /> },
  { path: "/run-research", label: "Run Research", element: <RunResearchPage /> },
  { path: "/jobs", label: "Jobs", element: <JobsPage /> },
  { path: "/reports", label: "Reports", element: <ReportsPage /> },
  { path: "/market-data", label: "Market Data", element: <MarketDataPage /> },
  { path: "/scheduler", label: "Scheduler", element: <SchedulerPage /> },
  planned("/logs"),
  { path: "/settings", label: "Settings", element: <SettingsPage /> },
];
