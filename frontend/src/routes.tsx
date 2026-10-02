import type { ReactNode } from "react";
import { DashboardPage } from "./pages/DashboardPage";
import { PlaceholderPage } from "./pages/PlaceholderPage";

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
 * Pages that exist as routes only in Step 1. ``needs`` lists the read
 * endpoints the backend does not have yet; nothing on these pages acts.
 */
const PLANNED: PlannedPage[] = [
  {
    path: "/assets",
    label: "Assets",
    purpose: "Tracked markets and the series collected for each.",
    needs: ["GET /markets"],
  },
  {
    path: "/run-research",
    label: "Run Research",
    purpose: "Request an approved research run. Actions arrive in a later step.",
    needs: ["an approved backend research action"],
  },
  {
    path: "/jobs",
    label: "Jobs",
    purpose: "Scheduled jobs and every attempt, with outcome and error class.",
    needs: ["GET /scheduler/jobs", "GET /scheduler/attempts"],
  },
  {
    path: "/reports",
    label: "Reports",
    purpose: "Stored analysis reports and their hash verification.",
    needs: ["newest-first ordering on GET /research/reports"],
  },
  {
    path: "/market-data",
    label: "Market Data",
    purpose: "Collection runs and data-quality issues per series.",
    needs: ["GET /market-data/collection-runs", "GET /market-data/quality-issues"],
  },
  {
    path: "/scheduler",
    label: "Scheduler",
    purpose: "Scheduler state and recent fires. Read-only.",
    needs: ["GET /scheduler/status"],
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

export const ROUTES: AppRoute[] = [
  { path: "/", label: "Dashboard", element: <DashboardPage /> },
  ...PLANNED.map((page) => ({
    path: page.path,
    label: page.label,
    element: <PlaceholderPage title={page.label} purpose={page.purpose} needs={page.needs} />,
  })),
];
