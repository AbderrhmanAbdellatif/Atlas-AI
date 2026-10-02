/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import { API_PREFIXES } from "./src/api/paths.ts";

// The dashboard never talks to the backend across origins. In development the
// Vite server proxies the backend's read-only paths to the loopback API, so
// the backend needs no CORS configuration and stays unchanged.
const API_TARGET = process.env.ATLAS_API_URL ?? "http://127.0.0.1:8000";
const proxied = { target: API_TARGET, changeOrigin: false };

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: Object.fromEntries(API_PREFIXES.map((prefix) => [prefix, proxied])),
  },
  preview: { host: "127.0.0.1", port: 4173 },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    restoreMocks: true,
  },
});
