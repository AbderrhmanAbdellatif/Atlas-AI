/** How many rows each page asks the backend for. Display choices only. */

/** The dashboard overview; each panel links to its full page. */
export const DASHBOARD_LIMITS = { attempts: 8, problems: 8, reports: 5 } as const;

export const JOBS_PAGE_SIZE = 25;
export const REPORTS_PAGE_SIZE = 25;
export const DELIVERIES_PAGE_SIZE = 15;
export const SCHEDULER_GROUPS_PAGE_SIZE = 3;
export const SCHEDULER_ATTEMPTS_LIMIT = 20;
export const ASSETS_PAGE_SIZE = 25;
export const SERIES_PICKER_PAGE_SIZE = 50;
export const MARKET_DATA_PAGE_SIZE = 25;
export const SPECIFICATION_PICKER_PAGE_SIZE = 50;
export const RESEARCH_REQUESTS_PAGE_SIZE = 25;
