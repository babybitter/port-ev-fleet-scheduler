import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

// The API is developed against a local uvicorn process; the Compose stack and CI
// override this with the nginx origin that fronts both REST and WebSocket traffic.
const api = process.env.API_URL ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  server: {
    proxy: {
      // Not the short form `"/api": api`: it turns `changeOrigin` on, and the
      // API then sees another host than the one in the Origin header, and takes
      // every change for one from another site. The page's own host is passed on,
      // as nginx passes it on in the container stack.
      "/api": { target: api },
      "/ws": { target: api.replace(/^http/, "ws"), ws: true },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    restoreMocks: true,
    coverage: {
      provider: "v8",
      // What is written by hand. Not the tests and their stand-ins; not what is
      // generated from the contracts, which holds types and no code to run; and
      // not the file that mounts the application in index.html, which the tests
      // of the application and the end-to-end tests reach in their own ways.
      include: ["src/**/*.{ts,tsx}"],
      exclude: [
        "src/test/**",
        "src/shared/api/generated/**",
        "src/shared/api/client.types.ts",
        "src/main.tsx",
      ],
      reporter: ["text", "html"],
      // The floor, a little under what the tests reach today. Code that comes
      // without tests lowers the numbers; a floor that fails makes that a
      // decision rather than an accident.
      thresholds: { statements: 90, branches: 85, functions: 90, lines: 90 },
    },
  },
});
