import type { ReactNode } from "react";
import { ApiError } from "../api/http";

export function LoadingState({ what }: { what: string }) {
  return (
    <p className="state state--loading" role="status" aria-live="polite">
      Loading {what}…
    </p>
  );
}

export function ErrorState({ error, onRetry }: { error: Error; onRetry?: () => void }) {
  const requestId = error instanceof ApiError ? error.requestId : null;
  return (
    <div className="state state--error" role="alert">
      <p>{error.message}</p>
      {requestId && (
        <p className="state__meta">
          Request id <code>{requestId}</code>
        </p>
      )}
      {onRetry && (
        <button type="button" className="button" onClick={onRetry}>
          Retry
        </button>
      )}
    </div>
  );
}

export function EmptyState({ children }: { children: ReactNode }) {
  return <p className="state state--empty">{children}</p>;
}

/**
 * Shown where the backend has no read endpoint yet. The dashboard does not
 * approximate the missing data from other endpoints.
 */
export function UnavailableState({ needs }: { needs: string }) {
  return (
    <div className="state state--unavailable">
      <p>The backend has no read endpoint for this yet.</p>
      <p className="state__meta">
        Needs <code>{needs}</code> (Step 2)
      </p>
    </div>
  );
}
