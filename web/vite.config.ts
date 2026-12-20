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
  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            {
              name: "vendor-react",
              test: /node_modules[\\/](react|react-dom|react-router|react-is|scheduler|@tanstack)[\\/]/,
              priority: 40,
            },
            {
              name: "vendor-three",
              test: /node_modules[\\/]three[\\/]/,
              maxSize: 420_000,
              priority: 30,
            },
            {
              name: "vendor-r3f",
              test: /node_modules[\\/](@react-three|three-stdlib|suspend-react|its-fine|camera-controls|react-reconciler|maath|troika-)[\\/]?/,
              priority: 25,
            },
            {
              name: "vendor-antd-icons",
              test: /node_modules[\\/]@ant-design[\\/]/,
              priority: 24,
            },
            {
              name: "vendor-rc",
              test: /node_modules[\\/](@rc-component|rc-)/,
              priority: 22,
            },
            {
              name: "vendor-antd",
              test: /node_modules[\\/]antd[\\/]/,
              priority: 20,
            },
            {
              name: "vendor-zrender",
              test: /node_modules[\\/]zrender[\\/]/,
              priority: 22,
            },
            {
              name: "vendor-echarts",
              test: /node_modules[\\/]echarts[\\/]/,
              priority: 20,
            },
          ],
        },
      },
    },
  },
  server: {
    proxy: {
      // Not the short form `"/api": api`: it turns `changeOrigin` on, and the
      // API then sees another host than the one in the Origin header, and takes
      // every change for one from another site. The page's own host is passed on,
      // as nginx passes it on in the container stack.
      "/lab/": {
        target: process.env.LAB_URL ?? "http://127.0.0.1:8001",
        configure(proxy) {
          proxy.on("proxyReq", (req) => {
            for (const name of ["cookie", "authorization", "x-csrf-token"]) req.removeHeader(name);
          });
        },
      },
      "/api": { target: api },
      "/ws": { target: api.replace(/^http/, "ws"), ws: true },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    restoreMocks: true,
    testTimeout: 15_000,
    // Cap worker concurrency so jsdom + V8 coverage runs reliably without thrashing
    // multi-core hosts when Ant Design and ECharts test files execute in parallel.
    maxWorkers: 4,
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
