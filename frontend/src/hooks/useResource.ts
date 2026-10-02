import { useCallback, useEffect, useState } from "react";
import type { AtlasApi } from "../api/client";
import { useApi } from "../api/context";

export type Resource<T> =
  | { state: "loading" }
  | { state: "error"; error: Error }
  | { state: "ready"; data: T };

/** A loader must be a stable (module-level) function so it does not refetch per render. */
export type Loader<T> = (api: AtlasApi, signal: AbortSignal) => Promise<T>;

export function useResource<T>(loader: Loader<T>): [Resource<T>, () => void] {
  const api = useApi();
  const [resource, setResource] = useState<Resource<T>>({ state: "loading" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    loader(api, controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) setResource({ state: "ready", data });
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        setResource({
          state: "error",
          error: error instanceof Error ? error : new Error(String(error)),
        });
      },
    );
    return () => controller.abort();
  }, [api, loader, attempt]);

  const reload = useCallback(() => {
    setResource({ state: "loading" });
    setAttempt((n) => n + 1);
  }, []);

  return [resource, reload];
}
