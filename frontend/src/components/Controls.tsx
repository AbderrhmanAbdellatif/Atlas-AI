import { useId } from "react";
import type { CursorPages } from "../hooks/useCursorPages";

/**
 * A filter over one of the backend's fixed vocabularies. The options are the
 * vocabulary itself; there is no free-text input anywhere in the dashboard.
 */
export function FilterSelect<T extends string>({
  label,
  value,
  options,
  onChange,
  describe = (option) => option.toLowerCase().replaceAll("_", " "),
}: {
  label: string;
  value: T | "";
  options: readonly T[];
  onChange: (value: T | "") => void;
  describe?: (option: T) => string;
}) {
  const id = useId();
  return (
    <span className="filter">
      <label htmlFor={id}>{label}</label>
      <select
        id={id}
        className="filter__select"
        value={value}
        onChange={(event) => onChange(event.target.value as T | "")}
      >
        <option value="">All</option>
        {options.map((option) => (
          <option key={option} value={option}>
            {describe(option)}
          </option>
        ))}
      </select>
    </span>
  );
}

/** Previous / Next over the client-held cursor trail. No page numbers to jump to. */
export function Pager({
  pages,
  nextCursor,
  disabled,
}: {
  pages: CursorPages;
  nextCursor: string | null | undefined;
  disabled?: boolean;
}) {
  return (
    <nav className="pager" aria-label="Pages">
      <button
        type="button"
        className="button"
        onClick={pages.back}
        disabled={disabled || !pages.canGoBack}
      >
        Previous page
      </button>
      <span className="pager__page">Page {pages.pageNumber}</span>
      <button
        type="button"
        className="button"
        onClick={() => nextCursor && pages.next(nextCursor)}
        disabled={disabled || !nextCursor}
      >
        Next page
      </button>
    </nav>
  );
}
