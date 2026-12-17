import { expect, test } from "@playwright/test";

test.use({
  viewport: { width: 1280, height: 1080 },
});

test("edits TOU tariffs and weight presets, runs sync/202-async charging optimize, diffs plans, and compares algorithms", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));

  await page.goto("/charging");
  await expect(page.getByRole("heading", { level: 2 })).toHaveText("充电配置");
  await expect(page.getByTestId("registered-algorithms-bar")).toContainText("cpsat", {
    timeout: 10000,
  });

  // 1. Apply 24h TOU tariff template then back to 8h shift TOU template.
  await page.getByTestId("tariff-tpl-daily_24h_tou").click();
  await expect(page.getByTestId("tariff-editor-card")).toContainText("4 段");
  await page.getByTestId("tariff-tpl-shift_tou").click();
  await expect(page.getByTestId("tariff-editor-card")).toContainText("3 段");

  // 2. First synchronous solve under balanced preset (< 2s budget, 0 reserve violations).
  const t0 = Date.now();
  await page.getByTestId("run-optimize-btn").click();
  await expect(page.getByTestId("optimize-status-banner")).toBeVisible({ timeout: 5000 });
  expect(Date.now() - t0).toBeLessThan(2000);
  await expect(page.getByTestId("plan-validate-tag")).toContainText("0 余量违规");
  await expect(page.getByTestId("plan-power-chart")).toBeVisible();
  await expect(page.getByTestId("plan-sessions-diff-table")).toContainText("S003-V01");

  // 3. Switch weight preset to cost_peak & re-solve -> diff highlights appear automatically.
  await page.getByTestId("weight-preset-cost_peak").click();
  await page.getByTestId("run-optimize-btn").click();
  await expect(page.getByTestId("plan-diff-section")).toContainText("对比基线", { timeout: 5000 });

  // 4. Horizontal algorithm comparison (heuristic / milp_pulp / cpsat).
  await page.getByTestId("compare-algos-btn").click();
  const compareSection = page.getByTestId("algo-compare-section");
  await expect(compareSection).toBeVisible({ timeout: 10000 });
  await expect(compareSection).toContainText("启发式（最快排充）");
  await expect(compareSection).toContainText("MILP PuLP（电费与削峰优化）");
  await expect(compareSection).toContainText("OR-Tools CP-SAT（综合约束优化）");
  await expect(compareSection).not.toContainText("违规");

  // 5. Toggle 202 async job mode and verify async completion banner.
  await page.getByTestId("async-mode-checkbox").check();
  await page.getByTestId("run-optimize-btn").click();
  await expect(page.getByTestId("async-job-banner")).toContainText("CHG-", { timeout: 10000 });

  // 6. Assemble from real persisted scenario S001 and solve cleanly.
  await page.getByTestId("playground-source-select").click();
  await page.locator(".ant-select-item-option", { hasText: "从场景加载" }).first().click();
  await page.getByTestId("playground-scenario-select").click();
  await page.locator(".ant-select-item-option", { hasText: "S001" }).first().click();
  await page.getByTestId("load-scenario-problem-btn").click();
  await page.getByTestId("toggle-json-editor-btn").click();
  await expect(page.getByTestId("problem-json-textarea")).toHaveValue(/S001-ST01/);
  await page.getByTestId("run-optimize-btn").click();
  await expect(page.getByTestId("plan-validate-tag")).toContainText("0 余量违规", {
    timeout: 5000,
  });

  expect(errors).toEqual([]);
});
