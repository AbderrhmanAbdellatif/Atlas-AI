import type { ReactNode } from "react";
import type { Resource } from "../hooks/useResource";
import { ErrorState, LoadingState } from "./States";

/** Loading, error (with retry) or the rendered data - one place, every panel. */
export function ResourceView<T>({
  resource,
  what,
  onRetry,
  children,
}: {
  resource: Resource<T>;
  what: string;
  onRetry: () => void;
  children: (data: T) => ReactNode;
}) {
  if (resource.state === "loading") return <LoadingState what={what} />;
  if (resource.state === "error") return <ErrorState error={resource.error} onRetry={onRetry} />;
  return <>{children(resource.data)}</>;
}
