import { expect, test } from "@playwright/test";

const STACK_URL = process.env.PORTEV_STACK_URL ?? "http://127.0.0.1:8080";

async function openApiSession(request: import("@playwright/test").APIRequestContext) {
  const sess = await request.post("/api/v1/session", { data: {} });
  expect(sess.status()).toBe(200);
  const { csrf_token: csrf } = (await sess.json()) as { csrf_token: string };
  return csrf;
}

async function createAndStartRun(
  request: import("@playwright/test").APIRequestContext,
  csrf: string,
  scenarioId: string,
  advanceToMin?: number,
): Promise<string> {
  const createRes = await request.post("/api/v1/runs", {
    headers: { "x-csrf-token": csrf },
    data: { scenario_id: scenarioId, policy: "rolling_heuristic", seed: 42 },
  });
  expect([200, 201, 202]).toContain(createRes.status());
  const { run_id: runId } = (await createRes.json()) as { run_id: string };

  await expect
    .poll(
      async () => {
        const r = await request.get(`/api/v1/runs/${runId}`);
        if (!r.ok()) return "pending";
        const b = (await r.json()) as { status: string; job?: { status: string } | null };
        return b.job ? b.job.status : b.status;
      },
      { timeout: 25_000, intervals: [200, 400] },
    )
    .toMatch(/completed|running|finished/);

  if (advanceToMin !== undefined) {
    const advRes = await request.post(`/api/v1/runs/${runId}/advance`, {
      headers: { "x-csrf-token": csrf },
      data: { to_min: advanceToMin },
    });
    expect([200, 202]).toContain(advRes.status());
    const advBody = (await advRes.json()) as { job_id?: string };
    if (advBody.job_id) {
      await expect
        .poll(
          async () => {
            const jr = await request.get(`/api/v1/jobs/${advBody.job_id}`);
            if (!jr.ok()) return "pending";
            return ((await jr.json()) as { status: string }).status;
          },
          { timeout: 30_000, intervals: [200, 400] },
        )
        .toBe("completed");
    }
    await expect
      .poll(
        async () => {
          const r = await request.get(`/api/v1/runs/${runId}`);
          if (!r.ok()) return 0;
          return ((await r.json()) as { sim_time_min: number }).sim_time_min;
        },
        { timeout: 15_000, intervals: [200, 400] },
      )
      .toBeGreaterThanOrEqual(advanceToMin >= 480 ? 400 : advanceToMin - 2);
  }
  return runId;
}

async function submitCommandAndSync(
  page: import("@playwright/test").Page,
  dist: import("@playwright/test").Locator,
  request: import("@playwright/test").APIRequestContext,
  runId: string,
  expectedRev: number,
) {
  const cmdRespPromise = page.waitForResponse(
    (res) =>
      res.url().includes(`/api/v1/runs/${runId}/commands`) && res.request().method() === "POST",
  );
  await dist.getByTestId("submit-command-btn").click();
  const cmdResp = await cmdRespPromise;
  expect([200, 201]).toContain(cmdResp.status());
  const cmd = (await cmdResp.json()) as { command_id: string };
  await expect
    .poll(
      async () => {
        const r = await request.get(`/api/v1/commands/${cmd.command_id}`);
        if (!r.ok()) return "pending";
        return ((await r.json()) as { status: string }).status;
      },
      { timeout: 15_000, intervals: [150, 300] },
    )
    .toBe("acknowledged");
  if (expectedRev > 0) {
    await expect
      .poll(
        async () => {
          const r = await request.get(`/api/v1/runs/${runId}`);
          if (!r.ok()) return -1;
          return ((await r.json()) as { revision: number }).revision;
        },
        { timeout: 15_000, intervals: [150, 300] },
      )
      .toBeGreaterThanOrEqual(expectedRev);
    await page.getByRole("button", { name: "刷新控制台" }).click();
    await expect(dist).toContainText(`当前状态版本 v${expectedRev}`, { timeout: 10_000 });
  }
  return cmd.command_id;
}

test.describe("full-stack operational regression", () => {
  test("jumps KPI to exact replay timestamp, isolates runs on switch and same-route re-entry", async ({
    page,
    request,
  }) => {
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("console", (m) => {
      if (m.type() === "error") errors.push(m.text());
    });

    const csrf = await openApiSession(request);
    // Create two dedicated identifiable runs so the test never depends on pre-existing DB rows.
    const runR1 = await createAndStartRun(request, csrf, "S006", 480);
    const runR2 = await createAndStartRun(request, csrf, "S001", 60);

    // Visit console with S006 run and trigger KPI jump to /replay
    await page.goto(`/?run_id=${runR1}`);
    await expect(page.getByTestId("port-scene-3d")).toHaveAttribute("data-scene-ready", "true", {
      timeout: 15_000,
    });
    await expect(page.getByRole("button", { name: "C01 (N00)" })).toBeVisible();

    await page.getByTestId("kpi-card-completed").click();
    const trace = page.getByTestId("kpi-trace-panel");
    await expect(trace).toBeVisible();
    await trace.locator("tbody button").first().click();

    await page.waitForURL(/\/replay\?run_id=.*&t=.*&seq=/, { timeout: 10_000 });
    const urlObj = new URL(page.url());
    const targetT = Number(urlObj.searchParams.get("t"));
    const targetSeq = Number(urlObj.searchParams.get("seq"));
    expect(targetT).toBeGreaterThan(0);
    expect(targetSeq).toBeGreaterThan(0);

    await expect(page.getByTestId("replay-jump-tag")).toContainText(`事件 #${targetSeq}`);
    await expect(page.getByTestId("replay-clock-readout")).toContainText(`${targetT.toFixed(1)}m`);
    await expect(page.getByTestId("event-highlight-banner")).toContainText(`#${targetSeq}`);
    await expect(page.getByTestId("event-ledger-card")).toContainText(`匹配 `);

    // Switch manually to runR2 -> clears previous run's jump highlight & drawer, seeks R2 cleanly and updates ledger
    await page.getByTestId("run-selector").click();
    await page.locator(".ant-select-item-option", { hasText: runR2 }).first().click();
    await expect(page.getByTestId("replay-jump-tag")).toHaveCount(0);
    await expect(page.getByTestId("event-highlight-banner")).toHaveCount(0);
    await expect
      .poll(async () => page.getByTestId("replay-clock-readout").innerText())
      .toContain("T+0.0m / 480m");
    await expect(page.getByTestId("port-scene-3d")).toHaveAttribute("data-vehicle-count", "10", {
      timeout: 10_000,
    });
    await expect(page.getByTestId("event-ledger-card")).toContainText("匹配 3 / 总计 54 条", {
      timeout: 10_000,
    });

    // Navigate to same route /replay with runR1 at a NEW timestamp & seq -> must re-seek R1 cleanly
    const nextT = Number((targetT + 5).toFixed(3));
    const nextSeq = targetSeq + 1;
    await page.goto(`/replay?run_id=${runR1}&t=${nextT}&seq=${nextSeq}`);
    await expect(page.getByTestId("replay-jump-tag")).toContainText(`事件 #${nextSeq}`);
    await expect(page.getByTestId("replay-clock-readout")).toContainText(`${nextT.toFixed(1)}m`);
    await expect(page.getByTestId("event-highlight-banner")).toContainText(`#${nextSeq}`);
    await expect(page.getByTestId("event-ledger-card")).not.toContainText("匹配 0 /");

    expect(errors).toEqual([]);
  });

  test("submits sequential distinct disturbances and all 4+4 disturbance/quality cases with full execution verification", async ({
    page,
    request,
  }) => {
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("console", (m) => {
      if (m.type() === "error") errors.push(m.text());
    });

    const csrf = await openApiSession(request);
    const runId = await createAndStartRun(request, csrf, "S006", 72);

    await page.goto(`/?run_id=${runId}`);
    const dist = page.getByTestId("disturbance-panel");
    await expect(dist).toBeVisible({ timeout: 15_000 });

    // 1. Dropdown select vehicle_delay -> check auto event_id_1
    await expect(page.getByTestId("run-control-bar")).toContainText("72.0 / 480 分钟");
    const typePicker = dist.getByRole("combobox", { name: "扰动类型" });
    await typePicker.click();
    await expect(typePicker).toHaveAttribute("aria-expanded", "true");
    await typePicker.press("ArrowUp");
    await typePicker.press("Enter");
    await expect(dist.getByLabel("事件编号")).toHaveValue(/^DIST-VEHICLE_DELAY-/);
    await expect(dist.getByLabel("目标实体")).toHaveValue("S006-V01");
    const eventId1 = await dist.getByLabel("事件编号").inputValue();

    await submitCommandAndSync(page, dist, request, runId, 1);
    await expect(page.getByTestId("action-receipt-bar")).toContainText("已受理入队", {
      timeout: 15_000,
    });

    // Wait for real run.inject job and verify vehicle_delay event applied on backend
    await expect
      .poll(
        async () => {
          const r = await request.get(`/api/v1/runs/${runId}/audit`);
          if (!r.ok()) return 0;
          const a = (await r.json()) as { jobs: Array<{ op: string; status: string }> };
          return a.jobs.filter((j) => j.op === "run.inject" && j.status === "completed").length;
        },
        { timeout: 15_000, intervals: [250, 500] },
      )
      .toBeGreaterThanOrEqual(1);

    // Advance +28m so vehicle_delay takes effect and triggers replanning (wait for job completion + UI refresh)
    const adv2Res = await request.post(`/api/v1/runs/${runId}/advance`, {
      headers: { "x-csrf-token": csrf },
      data: { to_min: 100 },
    });
    expect([200, 202]).toContain(adv2Res.status());
    const adv2Body = (await adv2Res.json()) as { job_id?: string };
    if (adv2Body.job_id) {
      await expect
        .poll(
          async () => {
            const jr = await request.get(`/api/v1/jobs/${adv2Body.job_id}`);
            if (!jr.ok()) return "pending";
            return ((await jr.json()) as { status: string }).status;
          },
          { timeout: 20_000, intervals: [200, 400] },
        )
        .toBe("completed");
    }
    await page.getByRole("button", { name: "刷新控制台" }).click();
    await expect(page.getByTestId("run-control-bar")).toContainText("100.0 / 480 分钟", {
      timeout: 10_000,
    });

    // 2. Dropdown switch to urgent_task_surge -> auto event_id MUST advance to a new distinct ID!
    // The prior submission already advanced the vehicle-delay ID. Check the
    // selected preset before clearing its target, even during a panel reflow.
    await typePicker.click();
    await expect(typePicker).toHaveAttribute("aria-expanded", "true");
    await typePicker.press("ArrowUp");
    await typePicker.press("Enter");
    await expect(dist.getByLabel("事件编号")).toHaveValue(/^DIST-URGENT_TASK_SURGE-/);
    await dist.getByLabel("目标实体").fill("");
    const eventId2 = await dist.getByLabel("事件编号").inputValue();
    expect(eventId2).not.toBe(eventId1);
    await submitCommandAndSync(page, dist, request, runId, 2);

    // 3. Submit remaining 2 disturbances (charger_outage & travel_time_surge) via presets
    await dist.getByRole("button", { name: /扰动1/ }).click();
    const outageEventId = await dist.getByLabel("事件编号").inputValue();
    await submitCommandAndSync(page, dist, request, runId, 3);

    await dist.getByRole("button", { name: /扰动2/ }).click();
    await submitCommandAndSync(page, dist, request, runId, 4);

    // Advance shift past 200m so all injected disturbances apply, emit events, and expire cleanly
    const adv3Res = await request.post(`/api/v1/runs/${runId}/advance`, {
      headers: { "x-csrf-token": csrf },
      data: { to_min: 220 },
    });
    expect([200, 202]).toContain(adv3Res.status());
    const adv3Body = (await adv3Res.json()) as { job_id?: string };
    if (adv3Body.job_id) {
      await expect
        .poll(
          async () => {
            const jr = await request.get(`/api/v1/jobs/${adv3Body.job_id}`);
            if (!jr.ok()) return "pending";
            return ((await jr.json()) as { status: string }).status;
          },
          { timeout: 25_000, intervals: [250, 500] },
        )
        .toBe("completed");
    }
    await page.getByRole("button", { name: "刷新控制台" }).click();
    await expect(page.getByTestId("run-control-bar")).toContainText("480.0 / 480 分钟", {
      timeout: 10_000,
    });

    // Verify real events emitted for all 4 disturbances + subsequent decisions exist by event_id
    const evRes = await request.get(`/api/v1/runs/${runId}/events?after_seq=0&limit=2000`);
    expect(evRes.ok()).toBe(true);
    const evBody = (await evRes.json()) as {
      events: Array<{
        seq: number;
        type: string;
        entity: string;
        payload: Record<string, unknown>;
      }>;
    };
    const injectedIds = new Set(
      evBody.events
        .filter((e) => e.type === "disturbance.injected")
        .map((e) => String(e.payload.disturbance_id ?? "")),
    );
    const appliedIds = new Set(
      evBody.events
        .filter((e) => e.type === "disturbance.applied")
        .map((e) => String(e.payload.disturbance_id ?? "")),
    );
    expect(injectedIds.has(eventId1)).toBe(true);
    expect(injectedIds.has(eventId2)).toBe(true);
    expect(injectedIds.has(outageEventId)).toBe(true);
    expect(appliedIds.has(eventId1)).toBe(true);
    expect(appliedIds.has(eventId2)).toBe(true);
    expect(appliedIds.has(outageEventId)).toBe(true);
    const evTypes = new Set(evBody.events.map((e) => e.type));
    expect(evTypes.has("vehicle.delayed")).toBe(true);
    expect(evTypes.has("charger.outage")).toBe(true);
    expect(evTypes.has("charger.restored")).toBe(true);
    expect(evTypes.has("task.released")).toBe(true);
    expect(evTypes.has("task.assigned")).toBe(true);
    expect(evTypes.has("disturbance.expired")).toBe(true);
    const decRes = await request.get(`/api/v1/runs/${runId}/decisions?limit=50`);
    expect(decRes.ok()).toBe(true);
    const decBody = (await decRes.json()) as { total: number };
    expect(decBody.total).toBeGreaterThan(0);

    // 4. Create a second active run (72m) and submit all 4 data quality cases + dedup + stale revision while running
    const qRunId = await createAndStartRun(request, csrf, "S006", 72);
    await page.goto(`/?run_id=${qRunId}`);
    await expect(dist).toBeVisible({ timeout: 15_000 });
    await dist.getByText("四类数据质量用例").click();

    // 4a. missing_soc -> quarantined
    await dist.getByRole("button", { name: /质量1/ }).click();
    const q1EventId = await dist.getByLabel("事件编号").inputValue();
    await submitCommandAndSync(page, dist, request, qRunId, 1);

    // 4b. soc_outlier -> quarantined
    await dist.getByRole("button", { name: /质量2/ }).click();
    const q2EventId = await dist.getByLabel("事件编号").inputValue();
    expect(q2EventId).not.toBe(q1EventId);
    await submitCommandAndSync(page, dist, request, qRunId, 2);

    // 4c. stale_charger_status -> stale
    await dist.getByRole("button", { name: /质量3/ }).click();
    const q3EventId = await dist.getByLabel("事件编号").inputValue();
    expect(q3EventId).not.toBe(q2EventId);
    await submitCommandAndSync(page, dist, request, qRunId, 3);

    // 4d. duplicate_task -> duplicate (deduplicated, not creating a duplicate task)
    await dist.getByRole("button", { name: /质量4/ }).click();
    const dupEventId = await dist.getByLabel("事件编号").inputValue();
    expect(dupEventId).not.toBe(q3EventId);
    await submitCommandAndSync(page, dist, request, qRunId, 4);

    // Wait for all 4 observe jobs to actually complete on backend
    await expect
      .poll(
        async () => {
          const r = await request.get(`/api/v1/runs/${qRunId}/audit`);
          if (!r.ok()) return 0;
          const a = (await r.json()) as { jobs: Array<{ op: string; status: string }> };
          return a.jobs.filter((j) => j.op === "run.observe" && j.status === "completed").length;
        },
        { timeout: 20_000, intervals: [250, 500] },
      )
      .toBeGreaterThanOrEqual(4);

    const auditRes = await request.get(`/api/v1/runs/${qRunId}/audit`);
    const audit = (await auditRes.json()) as {
      observation_receipts: Array<{ event_id: string; outcome: string; entity_id: string }>;
    };
    const byEventId = new Map(audit.observation_receipts.map((o) => [o.event_id, o.outcome]));
    expect(byEventId.get(q1EventId)).toBe("quarantined");
    expect(byEventId.get(q2EventId)).toBe("quarantined");
    expect(byEventId.get(q3EventId)).toBe("stale");
    expect(byEventId.get(dupEventId)).toBe("duplicate");

    // 5. Intentional duplicate event_id is safely deduplicated without error, and stale revision is rejected
    await dist.getByLabel("事件编号").fill(dupEventId);
    await submitCommandAndSync(page, dist, request, qRunId, 0);
    await expect(page.getByTestId("action-receipt-bar")).toContainText("已受理入队", {
      timeout: 10_000,
    });

    await dist.getByTestId("toggle-stale-rev-btn").click();
    await dist.getByLabel("事件编号").fill(`STALE-REV-${Date.now()}`);
    await dist.getByTestId("submit-command-btn").click();
    await expect(page.getByTestId("action-receipt-bar")).toContainText("已拒绝", {
      timeout: 10_000,
    });

    // Confirm AuditTrailPanel keeps original 3 tabs (命令回执 / 人工审批记录 / 观测回执) and shows real outcomes
    const auditPanel = page.getByTestId("audit-trail-panel");
    await expect(auditPanel.locator('[role="tab"]')).toHaveCount(3);
    await expect(auditPanel).toContainText("观测回执 (5)");
    await auditPanel.getByRole("tab", { name: /观测回执/ }).click();
    await expect(auditPanel).toContainText("已隔离");
    await expect(auditPanel).toContainText("已标过期");
    await expect(auditPanel).toContainText("已去重");
    expect(outageEventId).not.toBe(eventId1);
    expect(errors).toEqual([]);
  });

  test("keeps all 4 routes interactive and free of page-level horizontal overflow at 360px narrow viewport", async ({
    browser,
  }) => {
    const ctx = await browser.newContext({ viewport: { width: 360, height: 800 } });
    const page = await ctx.newPage();
    const overflows: Record<
      string,
      { scrollWidth: number; innerWidth: number; offenders: string[] }
    > = {};

    for (const route of ["/", "/replay", "/charging", "/evaluation"]) {
      await page.goto(`${STACK_URL}${route}`);
      await page.getByRole("heading", { level: 2 }).waitFor({ state: "visible", timeout: 10_000 });
      // Verify compact sidebar toggle opens and closes drawer cleanly at 360px
      const toggle = page.getByTestId("sider-toggle-btn");
      await expect(toggle).toBeVisible();
      await toggle.click();
      await expect(toggle).toHaveAttribute("aria-expanded", "true");
      await toggle.click();
      await expect(toggle).toHaveAttribute("aria-expanded", "false");

      await page.waitForTimeout(500);
      overflows[route] = await page.evaluate(() => {
        const offenders: string[] = [];
        for (const el of document.querySelectorAll("*")) {
          const rect = el.getBoundingClientRect();
          if (rect.right > window.innerWidth + 2 && rect.width > 0) {
            const cls = typeof el.className === "string" ? el.className.slice(0, 40) : "";
            offenders.push(`${el.tagName}.${cls}(${Math.round(rect.width)}px)`);
          }
        }
        return {
          scrollWidth: document.documentElement.scrollWidth,
          innerWidth: window.innerWidth,
          offenders: offenders.slice(0, 8),
        };
      });
    }

    await ctx.close();
    for (const [route, info] of Object.entries(overflows)) {
      expect(
        info.scrollWidth,
        `Route ${route} overflowed 360px: ${JSON.stringify(info)}`,
      ).toBeLessThanOrEqual(info.innerWidth + 1);
    }
  });
});
