import { useCallback, useState } from "react";

/**
 * Keyset paging over opaque cursors, held entirely by the client.
 *
 * The backend issues `next_cursor`; this hook stores it exactly as received
 * and hands it back unchanged. It never decodes, builds or edits a cursor and
 * has no notion of an offset. "Previous" is possible only because the cursors
 * that led to the current page are kept, in order, in `trail`: going back pops
 * one.
 *
 * Changing `scope` (the filters) discards the trail - the stored state, not
 * just the view of it - so returning to an earlier filter starts again at
 * page 1 and never revives a cursor issued under it before (P7S2C-01).
 */
export interface CursorPages {
  /** The cursor for the current page; undefined on the first page. */
  cursor: string | undefined;
  /** 1-based, for display only. */
  pageNumber: number;
  canGoBack: boolean;
  next: (nextCursor: string) => void;
  back: () => void;
  reset: () => void;
}

interface Trail {
  scope: string;
  cursors: string[];
}

export function useCursorPages(scope: string): CursorPages {
  const [trail, setTrail] = useState<Trail>({ scope, cursors: [] });

  // A new scope replaces the stored trail during this render (React's
  // "adjust state when a prop changes" pattern), so the old cursors are gone
  // rather than hidden; this render already reads the cleared trail.
  let current = trail;
  if (trail.scope !== scope) {
    current = { scope, cursors: [] };
    setTrail(current);
  }

  const next = useCallback(
    (nextCursor: string) =>
      setTrail((held) => ({
        scope,
        cursors: held.scope === scope ? [...held.cursors, nextCursor] : [nextCursor],
      })),
    [scope],
  );
  const back = useCallback(
    () =>
      setTrail((held) => ({
        scope,
        cursors: held.scope === scope ? held.cursors.slice(0, -1) : [],
      })),
    [scope],
  );
  const reset = useCallback(() => setTrail({ scope, cursors: [] }), [scope]);

  return {
    cursor: current.cursors.at(-1),
    pageNumber: current.cursors.length + 1,
    canGoBack: current.cursors.length > 0,
    next,
    back,
    reset,
  };
}
