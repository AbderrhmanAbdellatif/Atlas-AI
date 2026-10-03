import type { StageCounts } from "./api/types";

/** Display formatting only. Nothing here computes a research quantity. */

export function formatUtc(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return `${date.toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

/** Seconds, as the backend reports them, in the largest whole unit. */
export function formatAge(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "—";
  if (seconds < 60) return `${seconds} s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h ago`;
  return `${Math.floor(seconds / 86400)} d ago`;
}

/** The first characters of an identifier or hash; the full value goes in a title. */
export function abbreviate(id: string, length = 12): string {
  return id.length > length ? `${id.slice(0, length)}…` : id;
}

/** Backend job-type codes in words. The code is shown alongside, unchanged. */
export const JOB_TYPE_LABEL: Record<string, string> = {
  collect_market_data: "Collection",
  run_research: "Research",
  build_report: "Report",
  deliver_report: "Delivery",
};

const COUNT_ORDER: (keyof StageCounts)[] = [
  "succeeded",
  "running",
  "skipped",
  "failed",
  "no_attempt",
];

/** "2 succeeded, 1 skipped" - the backend's counts, only the non-zero ones. */
export function describeCounts(counts: StageCounts): string {
  const parts = COUNT_ORDER.filter((key) => counts[key] > 0).map(
    (key) => `${counts[key]} ${key.replace("_", " ")}`,
  );
  return parts.length > 0 ? parts.join(", ") : "no jobs";
}
