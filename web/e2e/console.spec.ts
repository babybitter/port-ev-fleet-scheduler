import { expect, test } from "@playwright/test";

test.use({
  viewport: { width: 1280, height: 960 },
});

test("creates and advances a run from Console, traces KPIs to events, toggles 2D/3D, and renders all Gantt/SOC charts", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error") {
      errors.push(message.text());
    }
  });

  await page.goto("/");
  await expect(page.getByRole("heading", { level: 2 })).toHaveText("调度台");
  await expect(page.getByTestId("run-control-bar")).toBeVisible();
  await expect(page.getByTestId("kpi-strip-empty")).toContainText("尚未选择运行");
  await expect(page.getByTestId("advance-full-btn")).toBeDisabled();
  await expect(page.getByTestId("port-scene-3d")).toHaveAttribute("data-scene-ready", "true", {
    timeout: 15000,
  });

  // Create a fresh S001 rolling_heuristic run from the UI and capture its run_id from POST /api/v1/runs.
  await expect(page.getByTestId("scenario-select")).toContainText("S001", { timeout: 15000 });
  const createResponsePromise = page.waitForResponse(
    (res) => res.url().endsWith("/api/v1/runs") && res.request().method() === "POST",
  );
  await page.getByTestId("create-run-btn").click();
  const createResp = await createResponsePromise;
  expect([200, 201, 202]).toContain(createResp.status());
  const created = (await createResp.json()) as { run_id: string };
  const newRunId = created.run_id;

  // Wait until the newly created run starts and completes run.start.
  await expect
    .poll(
      async () => {
        const res = await page.request.get(`/api/v1/runs/${newRunId}`);
        if (!res.ok()) return "pending";
        const body = (await res.json()) as { status: string; job?: { status: string } | null };
        return body.job?.status === "completed" ? body.status : "starting";
      },
      { timeout: 20000, intervals: [200, 400] },
    )
    .toMatch(/running|finished/);

  // Advance the entire 480-minute shift from the Console toolbar.
  const fullBtn = page.getByTestId("advance-full-btn");
  await expect(fullBtn).toBeEnabled({ timeout: 10000 });
  await fullBtn.click();
  await expect
    .poll(
      async () => {
        const res = await page.request.get(`/api/v1/runs/${newRunId}`);
        if (!res.ok()) return "running";
        const body = (await res.json()) as { status: string };
        return body.status;
      },
      { timeout: 30000, intervals: [300, 500] },
    )
    .toBe("finished");
  await expect(page.getByTestId("run-control-bar")).toContainText("已完成", { timeout: 15000 });

  // Verify clickable KPI strip opens event traceability table with concrete #seq event links.
  const kpiStrip = page.getByTestId("kpi-strip");
  await expect(kpiStrip).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("kpi-card-completed")).toContainText("/ 40", { timeout: 15000 });
  await page.getByTestId("kpi-card-completed").click();

  const tracePanel = page.getByTestId("kpi-trace-panel");
  await expect(tracePanel).toBeVisible();
  await expect(tracePanel).toContainText("task.completed", { timeout: 10000 });

  // Verify baseline comparison ECharts canvas renders cleanly.
  const baseChart = page.getByTestId("baseline-comparison-chart").locator("canvas");
  await expect(baseChart).toBeVisible();
  const baseBox = await baseChart.boundingBox();
  expect(baseBox).not.toBeNull();
  expect(baseBox!.height).toBeGreaterThan(100);

  // Verify decision rationale panel is populated.
  await expect(page.getByTestId("decision-rationale-panel")).toContainText("调度决策理由");

  // Toggle 3D -> 2D topology map and verify SVG renders with vehicles.
  await page.getByText("2D 平面图").click();
  const yard2d = page.getByTestId("yard-canvas-2d");
  await expect(yard2d).toBeVisible();
  await expect(yard2d.locator("svg")).toBeVisible();
  expect(await yard2d.locator("svg circle").count()).toBeGreaterThanOrEqual(10);

  // Verify all 4 resource Gantt & multi-vehicle SOC chart tabs render cleanly.
  const ganttCard = page.getByTestId("resource-gantt-card");
  await expect(ganttCard).toBeVisible();
  await expect(ganttCard.getByTestId("vehicle-gantt-chart")).toBeVisible();
  expect(await ganttCard.getByTestId("vehicle-gantt-bar").count()).toBeGreaterThan(10);

  await ganttCard.getByText(/充电桩占用甘特图/).click();
  await expect(ganttCard.getByTestId("charger-gantt-chart").locator("canvas")).toBeVisible();

  await ganttCard.getByText("充电排队车辆曲线").click();
  await expect(ganttCard.getByTestId("charge-queue-chart").locator("canvas")).toBeVisible();

  await ganttCard.getByText(/多车剩余电量曲线对比/).click();
  await expect(ganttCard.getByTestId("multi-vehicle-soc-chart").locator("canvas")).toBeVisible();

  expect(errors).toEqual([]);
});

test("filters baseline deep links and never sends a command to a reference run", async ({
  page,
}) => {
  const paths: string[] = [];
  page.on("request", (request) => {
    if (request.url().includes("/runs/S006-BASELINE")) paths.push(request.url());
  });
  await page.goto("/?run_id=S006-BASELINE");
  await expect(page.getByTestId("kpi-strip-empty")).toBeVisible();
  await expect(page.getByTestId("advance-full-btn")).toBeDisabled();
  await page.getByTestId("console-run-select").click();
  await expect(
    page.locator(".ant-select-item-option-content").filter({ hasText: /-BASELINE/ }),
  ).toHaveCount(0);
  await page.goto("/replay?run_id=S006-BASELINE");
  await expect(page.getByTestId("run-selector")).not.toContainText("S006-BASELINE");
  expect(paths).toEqual([]);
});
