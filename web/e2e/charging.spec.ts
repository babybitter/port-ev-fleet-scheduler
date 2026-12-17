import { expect, test } from "@playwright/test";

test.use({
  viewport: { width: 1280, height: 960 },
});

test("validates illegal inputs, batch-generates chargers, imports/exports CSV, and saves immutable config versions with diffs", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));

  await page.goto("/charging");
  await expect(page.getByRole("heading", { level: 2 })).toHaveText("充电配置");
  await expect(page.getByTestId("chargers-table-card")).toContainText("3 台");

  // 1. Illegal negative power is blocked by client validation.
  await page.getByLabel("功率-0").fill("-10");
  await expect(page.getByTestId("config-validation-alert")).toContainText("额定功率必须大于 0");

  // Restore positive power and batch-generate 2 additional chargers.
  await page.getByLabel("功率-0").fill("60");
  await expect(page.getByTestId("config-validation-alert")).toHaveCount(0);
  await page.getByTestId("batch-generate-btn").click();
  await expect(page.getByTestId("chargers-table-card")).toContainText("5 台");

  // 2. Save first immutable version V1.
  await page.getByLabel("版本备注").fill("Playwright E2E V1");
  await page.getByTestId("save-config-btn").click();
  const savedBanner = page.getByTestId("config-saved-banner");
  await expect(savedBanner).toBeVisible({ timeout: 10000 });
  const firstBannerText = await savedBanner.innerText();
  const v1Match = firstBannerText.match(/(CFG-V\d+-[A-Z0-9]+)/);
  expect(v1Match).not.toBeNull();
  const v1Id = v1Match![1]!;

  // 3. Modify charger power on ST02 (within 180 kW cap) & save again -> new version with diff.
  await page.getByLabel("功率-1").fill("75");
  await page.getByLabel("版本备注").fill("Playwright E2E V2");
  await page.getByTestId("save-config-btn").click();
  await expect(page.getByTestId("config-diff-list")).toContainText("充电桩清单", {
    timeout: 10000,
  });
  await expect(savedBanner).not.toContainText(v1Id);
  const secondBannerText = await savedBanner.innerText();
  const v2Match = secondBannerText.match(/(CFG-V\d+-[A-Z0-9]+)/);
  expect(v2Match).not.toBeNull();
  const v2Id = v2Match![1]!;
  expect(v2Id).not.toBe(v1Id);

  // 4. Reload V1 from backend -> verify V1 remained immutable (5 chargers, power 60).
  await page.getByTestId("config-version-select").click();
  await page.locator(".ant-select-item-option", { hasText: v1Id }).first().click();
  await expect(page.getByTestId("chargers-table-card")).toContainText("5 台");
  await expect(page.getByLabel("功率-1")).toHaveValue("60");

  // 5. Export & re-import CSV with server validation.
  await page.getByTestId("export-csv-btn").click();
  await page.getByTestId("import-csv-btn").click();
  await expect(page.getByText(/前后端双重校验并导入/)).toBeVisible({ timeout: 10000 });

  // 6. Reload V2 from backend -> verify V2 also remained immutable (5 chargers, power 75).
  await page.getByTestId("config-version-select").click();
  await page.locator(".ant-select-item-option", { hasText: v2Id }).first().click();
  await expect(page.getByTestId("chargers-table-card")).toContainText("5 台");
  await expect(page.getByLabel("功率-1")).toHaveValue("75");

  expect(errors).toEqual([]);
});
