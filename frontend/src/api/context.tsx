import { createContext, useContext, type ReactNode } from "react";
import type { AtlasApi } from "./client";

const ApiContext = createContext<AtlasApi | null>(null);

export function ApiProvider({ api, children }: { api: AtlasApi; children: ReactNode }) {
  return <ApiContext.Provider value={api}>{children}</ApiContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useApi(): AtlasApi {
  const api = useContext(ApiContext);
  if (api === null) throw new Error("useApi must be used inside <ApiProvider>.");
  return api;
}
