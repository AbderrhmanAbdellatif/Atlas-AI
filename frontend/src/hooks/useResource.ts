import { useCallback, useEffect, useState } from "react";
import type { AtlasApi } from "../api/client";
import { useApi } from "../api/context";

export type Resource<T> =
  | { state: "loading" }
  | { state: "error"; error: Error }
  | { state: "ready"; data: T };

/**
 * A loader must be stable for as long as its inputs are: a module-level
 * function, or one memoised with useCallback on the filters and cursor it
 * closes over. A new loader is a new request, and shows "loading" until it
 * answers - never the previous request's data under the new filters.
 */
export type Loader<T> = (api: AtlasApi, signal: AbortSignal) => Promise<T>;

interface Settled<T> {
  loader: Loader<T>;
  attempt: number;
  outcome: Resource<T>;
}

export function useResource<T>(loader: Loader<T>): [Resource<T>, () => void] {
  const api = useApi();
  const [attempt, setAttempt] = useState(0);
  const [settled, setSettled] = useState<Settled<T> | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    loader(api, controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) {
          setSettled({ loader, attempt, outcome: { state: "ready", data } });
        }
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        setSettled({
          loader,
          attempt,
          outcome: {
            state: "error",
            error: error instanceof Error ? error : new Error(String(error)),
          },
        });
      },
    );
    return () => controller.abort();
  }, [api, loader, attempt]);

  const reload = useCallback(() => setAttempt((n) => n + 1), []);
  const current =
    settled !== null && settled.loader === loader && settled.attempt === attempt
      ? settled.outcome
      : ({ state: "loading" } as const);
  return [current, reload];
}
