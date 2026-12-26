import { defineConfig } from "vitest/config";

// In development Vite serves the client on :5173 and proxies the API, WebSocket and scene
// files to the Python server on :8000. In production the Python server serves dist/ itself.
const backend = process.env.BOL_BACKEND ?? "http://127.0.0.1:8000";

export default defineConfig({
  server: {
    proxy: {
      "/api": backend,
      "/scene.glb": backend,
      "/scene.json": backend,
      "/ws": { target: backend, ws: true },
    },
  },
  build: {
    target: "es2022",
    sourcemap: true,
    // three.js alone is ~550 kB minified (~140 kB gzipped); fine for a desktop-only game.
    chunkSizeWarningLimit: 800,
  },
  test: {
    environment: "node",
    include: ["test/**/*.test.ts"], // e2e/ is run by Playwright, not Vitest
  },
});
