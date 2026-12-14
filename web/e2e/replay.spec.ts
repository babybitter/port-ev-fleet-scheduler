import { expect, test } from "@playwright/test";

test.use({
  viewport: { width: 1280, height: 900 },
});

test("loads runs, scrubs to any shift minute within 1s, filters ledger, and inspects ECharts drawer", async ({
  page,
  request,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error") {
      errors.push(message.text());
    }
  });

  // Create and advance a real S001 run so /replay inspects live DB snapshot & event history.
  const sessionResp = await request.post("/api/v1/session", { data: {} });
  expect(sessionResp.status()).toBe(200);
  const session = (await sessionResp.json()) as { csrf_token: string };

  const createResp = await request.post("/api/v1/runs", {
    headers: { "x-csrf-token": session.csrf_token },
    data: { scenario_id: "S001", policy: "rolling_heuristic", seed: 42 },
  });
  expect([200, 201, 202]).toContain(createResp.status());
  const created = (await createResp.json()) as { run_id: string; job_id?: string };

  if (created.job_id) {
    await expect
      .poll(
        async () => {
          const jRes = await request.get(`/api/v1/jobs/${created.job_id}`);
          if (!jRes.ok()) return "pending";
          const jBody = (await jRes.json()) as { status: string };
          return jBody.status;
        },
        { timeout: 15000, intervals: [150, 300] },
      )
      .toBe("completed");
  }

  const advanceResp = await request.post(`/api/v1/runs/${created.run_id}/advance`, {
    headers: { "x-csrf-token": session.csrf_token },
    data: { to_min: 480 },
  });
  expect([200, 202]).toContain(advanceResp.status());

  await expect
    .poll(
      async () => {
        const res = await request.get(`/api/v1/runs/${created.run_id}`);
        if (!res.ok()) return 0;
        const body = (await res.json()) as { sim_time_min: number };
        return body.sim_time_min;
      },
      { timeout: 25000, intervals: [200, 400] },
    )
    .toBeGreaterThanOrEqual(400);

  await page.goto(`/replay?run_id=${created.run_id}`);
  await expect(page.getByRole("heading", { level: 2 })).toHaveText("回放台");
  await expect(page.getByTestId("replay-timebar")).toBeVisible();

  const sceneRoot = page.getByTestId("port-scene-3d");
  await expect(sceneRoot).toHaveAttribute("data-scene-ready", "true", { timeout: 15000 });
  await expect(sceneRoot).toHaveAttribute("data-vehicle-count", "10", { timeout: 15000 });

  const ledger = page.getByTestId("event-ledger-card");
  await expect(ledger).toBeVisible();
  await expect(ledger).toContainText("事件账本（匹配");

  // Warm the event cache via initial load, then scrub to t=240m and verify < 1000 ms latency.
  await expect(page.getByTestId("seek-latency-tag")).toBeVisible({ timeout: 15000 });
  const seekStart = Date.now();
  await page.evaluate(() => {
    const input = document.querySelector<HTMLInputElement>('[data-testid="replay-scrubber"]');
    if (!input) throw new Error("Missing replay-scrubber");
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
    setter?.call(input, "240");
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
    input.dispatchEvent(new PointerEvent("pointerup", { bubbles: true }));
  });

  await expect(page.getByTestId("replay-clock-readout")).toContainText("240.0m", { timeout: 1000 });
  const seekElapsedMs = Date.now() - seekStart;
  expect(seekElapsedMs).toBeLessThan(1000);

  // Switch to 60x playback briefly and confirm simulation clock advances smoothly.
  await page.getByRole("button", { name: "60x" }).click();
  await page.getByRole("button", { name: /播放/ }).click();
  await page.waitForTimeout(350);
  await page.getByRole("button", { name: /暂停/ }).click();

  const readoutText = await page.getByTestId("replay-clock-readout").innerText();
  const minMatch = readoutText.match(/([\d.]+)m\s*\//);
  expect(minMatch).not.toBeNull();
  expect(Number(minMatch![1])).toBeGreaterThan(240.1);

  // Filter event ledger by entity and open the entity inspector drawer with ECharts canvases.
  await page.getByPlaceholder("实体 ID（如 V01）").fill("V01");
  await page.getByRole("button", { name: "V01" }).first().click();

  const drawer = page.getByTestId("entity-inspector-drawer");
  await expect(drawer).toBeVisible();
  const socCanvas = drawer.getByTestId("vehicle-soc-chart").locator("canvas");
  await expect(socCanvas).toBeVisible();
  const socBox = await socCanvas.boundingBox();
  expect(socBox).not.toBeNull();
  expect(socBox!.height).toBeGreaterThan(100);

  // Switch to Charger tab and verify timeline canvas renders cleanly.
  await drawer.getByText(/充电桩 \(\d+\)/).click();
  const chargerCanvas = drawer.getByTestId("charger-timeline-chart").locator("canvas");
  await expect(chargerCanvas).toBeVisible();
  const chargerBox = await chargerCanvas.boundingBox();
  expect(chargerBox).not.toBeNull();
  expect(chargerBox!.height).toBeGreaterThan(100);

  expect(errors).toEqual([]);
});
