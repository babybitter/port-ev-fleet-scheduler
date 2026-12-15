import { expect, test } from "@playwright/test";

test.use({
  viewport: { width: 1280, height: 1024 },
});

test("launches a leased batch evaluation from Evaluation Lab, polls to completion, displays paired deltas & charts, and exports reports", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));

  await page.goto("/evaluation");
  await expect(page.getByRole("heading", { level: 2 })).toHaveText("评估实验室");
  await expect(page.getByTestId("eval-launch-card")).toBeVisible();

  // Pick S001 + S003 via normal regime (default S001, S003 are selected) and launch 2-policy batch eval.
  await page.getByTestId("eval-suite-input").fill("playwright-eval");
  await page.getByTestId("eval-launch-btn").click();

  // Wait for completion (real background trials on S001 & S003 for fcfs_baseline + rolling_heuristic).
  await expect(page.getByTestId("eval-status-tag")).toHaveText("completed", { timeout: 30000 });
  await expect(page.getByTestId("eval-progress-section")).toContainText("4 / 4");
  await expect(page.getByTestId("eval-lease-text")).toContainText("无活动租约");
  await expect(page.getByTestId("eval-fingerprints")).toBeVisible();
  await expect(page.getByTestId("eval-regime-chart")).toBeVisible();
  await expect(page.getByTestId("eval-paired-delta-section")).toContainText(
    "rolling_heuristic-vs-fcfs_baseline",
  );
  await expect(page.getByTestId("eval-latency-section")).toContainText("P95=");

  // Verify JSON and Markdown report downloads return HTTP 200 with non-empty bodies.
  for (const fmt of ["json", "csv", "trials_csv", "markdown"] as const) {
    const href = await page.getByTestId(`eval-export-${fmt}`).getAttribute("href");
    expect(href).toContain(`/export?format=${fmt}`);
    const resp = await page.request.get(href!);
    expect(resp.status()).toBe(200);
    const body = await resp.text();
    expect(body.length).toBeGreaterThan(30);
  }

  expect(errors).toEqual([]);
});
