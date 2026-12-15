import { expect, test } from "@playwright/test";

test.use({
  viewport: { width: 1280, height: 960 },
});

test("executes confirmation flow: stale revision rejection reason, valid disturbance injection, plan approval, and audit persistence", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));

  await page.goto("/");
  await expect(page.getByRole("heading", { level: 2 })).toHaveText("调度台");

  // Create a fresh S001 run and step once so at least one proposed Plan exists in DB.
  await expect(page.getByTestId("scenario-select")).toContainText("S001", { timeout: 15000 });
  const createPromise = page.waitForResponse(
    (res) => res.url().endsWith("/api/v1/runs") && res.request().method() === "POST",
  );
  await page.getByTestId("create-run-btn").click();
  const created = (await (await createPromise).json()) as { run_id: string };
  const runId = created.run_id;

  await expect
    .poll(
      async () => {
        const res = await page.request.get(`/api/v1/runs/${runId}`);
        if (!res.ok()) return "pending";
        const body = (await res.json()) as { status: string; job?: { status: string } | null };
        return body.job?.status === "completed" ? body.status : "starting";
      },
      { timeout: 20000, intervals: [200, 400] },
    )
    .toMatch(/running|finished/);

  // Step once to generate a proposed plan via the real worker.
  await page.getByRole("button", { name: /单步决策/ }).click();
  await expect
    .poll(
      async () => {
        const res = await page.request.get(`/api/v1/runs/${runId}/plans`);
        if (!res.ok()) return 0;
        const body = (await res.json()) as { items: unknown[] };
        return body.items.length;
      },
      { timeout: 20000, intervals: [250, 500] },
    )
    .toBeGreaterThanOrEqual(1);

  // 1. Trigger stale-revision disturbance command -> verify explicit rejection reason in ActionReceiptBar & Audit Trail.
  const distPanel = page.getByTestId("disturbance-panel");
  await expect(distPanel).toBeVisible({ timeout: 15000 });
  await page.getByTestId("toggle-stale-rev-btn").click();
  await page.getByTestId("submit-command-btn").click();

  const receiptBar = page.getByTestId("action-receipt-bar");
  await expect(receiptBar).toBeVisible({ timeout: 10000 });
  await expect(receiptBar).toContainText("rejected");
  await expect(receiptBar).toContainText("拒绝原因：");

  // 2. Send a valid disturbance command at current revision -> verify acknowledged receipt.
  await page.getByTestId("toggle-stale-rev-btn").click();
  await page.getByTestId("submit-command-btn").click();
  await expect(receiptBar).toContainText("acknowledged", { timeout: 15000 });

  // 3. Propose a reviewable plan snapshot at the new revision, approve it, and verify user_action audit.
  const planPanel = page.getByTestId("plan-approval-panel");
  await expect(planPanel).toBeVisible();
  await page.getByTestId("propose-plan-btn").click();
  const approveBtn = planPanel
    .locator('button[data-testid^="approve-plan-btn-"]:not([disabled])')
    .first();
  await expect(approveBtn).toBeVisible({ timeout: 15000 });
  await approveBtn.click();

  await page.getByLabel("审批原因").fill("Confirmed by Playwright E2E");
  await page.getByRole("button", { name: /提\s*交\s*审\s*批/ }).click();
  await expect(receiptBar).toContainText("approved", { timeout: 10000 });

  // 4. Verify AuditTrailPanel shows persisted command history and user_action record.
  const auditPanel = page.getByTestId("audit-trail-panel");
  await expect(auditPanel).toBeVisible();
  await auditPanel.getByText(/人工审批记录/).click();
  await expect(auditPanel).toContainText("Confirmed by Playwright E2E", { timeout: 10000 });

  expect(errors).toEqual([]);
});
