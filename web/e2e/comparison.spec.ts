import { expect, test } from "@playwright/test";

test("recomputes a historical pair and runs the S006 demonstration presets", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/overview");
  await expect(page.locator(".pair-count")).toContainText("30");
  await page.getByText("高峰", { exact: true }).first().click();
  await page.getByRole("button", { name: /准时完成率/ }).click();
  await expect(
    page.getByRole("button", { name: /准时完成率/ }).filter({ hasText: /93.25.*91.75/ }),
  ).toBeVisible();
  await page.getByText(/^退步 \d/).click();
  await page.getByText("当前引擎重算 →").first().click();
  await expect(page.getByText(/当前引擎重算 · v/)).toBeVisible();
  await page.getByRole("button", { name: "班末结果" }).click();
  await expect(page.getByText(/480.0 \/ 480/)).toBeVisible();
  await page.goto("/compare?show=1");
  await expect(page.getByText(/急单专项 · 5/)).toBeVisible();
  await page.getByRole("button", { name: "一键看结果" }).click();
  await expect(page.locator(".exUrgent")).toContainText("完成 5");
  await page.getByRole("button", { name: "C03 停运" }).click();
  await expect(page.getByText(/S006-C03 停运/)).toBeVisible();
  await page.getByRole("button", { name: "双算法同场" }).click();
  await expect(page.getByText(/当前引擎重算 · v/)).toBeVisible();
  await page.getByRole("button", { name: "恢复初始状态" }).click();
  await expect(page.locator(".maps")).toHaveCount(0);
  await page.getByRole("link", { name: "退出演示" }).click();
  await expect(page.getByRole("button", { name: "生成同步对比" })).toBeVisible();
  expect(errors).toEqual([]);
});

test("command playback links the split, trace, scoring and independent savings record", async ({
  page,
}) => {
  await page.goto("/command/");
  await expect(page.getByText("实际节费实验结论", { exact: true })).toBeVisible();
  await expect(page.locator(".record")).toContainText("金额待同步");
  await page.getByRole("button", { name: "调整实验条件" }).click();
  await expect(page.getByLabel("场景", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "收起参数" }).click();
  await page.getByRole("button", { name: "切换全屏" }).click();
  await expect.poll(() => page.evaluate(() => Boolean(document.fullscreenElement))).toBe(true);
  await page.getByRole("button", { name: "切换全屏" }).click();
  await page.getByRole("button", { name: "定位首次分歧" }).click();
  await expect(page.locator(".command-tools")).toContainText("首次分歧 ·");
  await page.getByRole("button", { name: "只看滚动" }).click();
  await page.getByRole("button", { name: "恢复双屏" }).click();
  await page.getByRole("button", { name: /右.*旋/ }).click();
  await page.getByRole("button", { name: /放.*大/ }).click();
  await page.getByText("调整参数测算").click();
  await expect(page.getByRole("status").filter({ hasText: "班次未结束" })).toBeVisible();
  await page.getByRole("button", { name: "班末结果" }).click();
  await expect(page.getByText(/年度外推/)).toBeVisible();
  await page.getByLabel("每日班次").fill("4");
  await expect(page.getByText(/超出范围/)).toBeVisible();
  await page.getByText("恢复实验记录").click();
  await expect(page.locator(".record")).toContainText("金额待同步");
  await expect(page.getByText(/年度外推/)).toHaveCount(0);
  await page.getByText("查看决策与执行").click();
  await expect(page.locator(".ant-drawer")).toContainText("当前有效派单");
  await page.keyboard.press("Escape");
  await page.getByText("评分演算 · 教学示例").click();
  await page.getByLabel("示例优先级").selectOption("3");
  await page.getByRole("button", { name: /重.*置/, exact: true }).click();
  await expect(page.getByText("当前进度尚无分歧", { exact: false })).toBeVisible();
});
