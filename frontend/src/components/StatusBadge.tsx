import { GLYPH, toneFor } from "./tone";

export function StatusBadge({ status, label }: { status: string | null | undefined; label?: string }) {
  const tone = toneFor(status);
  const text = label ?? status ?? "unknown";
  return (
    <span className={`badge badge--${tone}`} data-tone={tone}>
      <span aria-hidden="true" className="badge__glyph">
        {GLYPH[tone]}
      </span>
      {text}
    </span>
  );
}
