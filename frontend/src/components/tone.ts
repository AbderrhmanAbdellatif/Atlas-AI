/**
 * Operational status, never market direction. Each tone carries a glyph and a
 * text label so that colour is never the only signal.
 *
 * This maps a status word the backend sent onto a colour. It decides nothing:
 * which word a stage or a delivery carries is the backend's call.
 */
export type Tone = "ok" | "warn" | "fail" | "idle" | "unknown";

export const GLYPH: Record<Tone, string> = {
  ok: "●",
  warn: "▲",
  fail: "■",
  idle: "○",
  unknown: "◌",
};

/** Map a backend status word onto a tone. Unknown words stay neutral. */
export function toneFor(status: string | null | undefined): Tone {
  switch ((status ?? "").toLowerCase()) {
    case "ok":
    case "succeeded":
    case "running":
    case "confirmed":
    case "confirmed_success":
    case "in_progress":
      return "ok";
    case "degraded":
    case "skipped":
    case "partial":
    case "unknown":
    case "warning":
      return "warn";
    case "error":
    case "failed":
    case "rejected":
    case "refused":
      return "fail";
    case "disabled":
    case "not_scheduled":
    case "no_attempt":
    case "unfinished":
    case "queued":
      return "idle";
    default:
      return "unknown";
  }
}

/** Display words for backend status codes. The code itself is never changed. */
export function statusLabel(status: string | null | undefined): string {
  if (!status) return "none";
  return status.toLowerCase().replaceAll("_", " ");
}
