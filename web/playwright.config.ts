import { defineConfig, devices } from "@playwright/test";

// The end-to-end tests look at the application as a person gets it: the pages
// served by nginx, the API behind it. They start nothing themselves. The
// address of the stack is given by `bash infra/scripts/test.sh`; without it the
// local container stack is assumed, as `infra/compose.yaml` maps it.
const baseURL = process.env.PORTEV_STACK_URL ?? "http://127.0.0.1:8080";

export default defineConfig({
  testDir: "./e2e",
  // One browser, the one Playwright downloads itself, so that a run means the
  // same on every machine. The other engines are looked at by hand.
  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
        // Enable hardware D3D11 ANGLE on Windows workstations while keeping Linux CI headless-safe.
        ...(process.platform === "win32" && !process.env.CI
          ? { launchOptions: { args: ["--use-gl=angle", "--use-angle=d3d11"] } }
          : {}),
      },
    },
  ],
  // A test marked `only` is for one machine and one moment; it stops a run on CI.
  forbidOnly: Boolean(process.env.CI),
  // What failed has to fail again on a rerun before it is looked at.
  retries: 0,
  workers: process.env.CI ? 1 : 1,
  reporter: process.env.CI ? [["github"], ["html", { open: "never" }]] : [["list"]],
  use: {
    baseURL,
    // Kept when a test fails, and only then, to see what the page was like.
    trace: "retain-on-failure",
  },
});
