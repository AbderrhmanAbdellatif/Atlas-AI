/**
 * Operational status, never market direction. Each tone carries a glyph and a
 * text label so that colour is never the only signal.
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
      return "ok";
    case "degraded":
    case "skipped":
    case "partial":
      return "warn";
    case "error":
    case "failed":
      return "fail";
    case "disabled":
      return "idle";
    default:
      return "unknown";
  }
}
