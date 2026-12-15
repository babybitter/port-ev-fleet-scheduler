import { expect, test } from "@playwright/test";

test.use({
  viewport: { width: 1280, height: 800 },
});

test("lazy-loads 3D chunks on console, switches presets, and sustains steady frame rate", async ({
  page,
}) => {
  const errors: string[] = [];
  const requestedAssets: string[] = [];

  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error") {
      errors.push(message.text());
    }
  });
  page.on("request", (request) => {
    const url = request.url();
    if (url.includes("/assets/")) {
      requestedAssets.push(url);
    }
  });

  // Non-3D route must not fetch 3D chunks before visiting the console.
  await page.goto("/charging");
  await expect(page.getByRole("heading", { level: 2 })).toHaveText("充电配置");
  expect(
    requestedAssets.some((u) => u.includes("PortSceneCanvas") || u.includes("vendor-three")),
  ).toBe(false);

  // Navigate to the console page where PortSceneView mounts lazily.
  await page.getByRole("link", { name: "调度台" }).click();
  await expect(page).toHaveURL(`${test.info().project.use.baseURL}/`);

  const sceneRoot = page.getByTestId("port-scene-3d");
  await expect(sceneRoot).toBeVisible();
  await expect(sceneRoot).toHaveAttribute("data-scene-ready", "true", { timeout: 15000 });

  const canvas = sceneRoot.locator("canvas");
  await expect(canvas).toBeVisible();
  const box = await canvas.boundingBox();
  expect(box).not.toBeNull();
  expect(box!.width).toBeGreaterThan(200);
  expect(box!.height).toBeGreaterThan(200);

  expect(requestedAssets.some((u) => u.includes("PortSceneCanvas"))).toBe(true);
  expect(requestedAssets.some((u) => u.includes("vendor-three"))).toBe(true);

  await expect(sceneRoot.getByText("12 节点 · 17 边 · 3 充电位")).toBeVisible();

  // Switch between camera presets without console or WebGL errors.
  for (const label of ["充电站区", "C01 (N00)", "C02 (N06)", "C03 (N11)", "全局概览"]) {
    await page.getByRole("button", { name: label }).click();
  }

  // Measure rAF cadence and inspect active WebGL renderer over ~1.5s after camera settles.
  const timing = await page.evaluate(async () => {
    const c = document.querySelector("canvas");
    const gl = c?.getContext("webgl2") || c?.getContext("webgl");
    const ext = gl?.getExtension("WEBGL_debug_renderer_info");
    const renderer = ext && gl ? String(gl.getParameter(ext.UNMASKED_RENDERER_WEBGL)) : "unknown";
    const metrics = await new Promise<{ fps: number; frames: number; maxDeltaMs: number }>(
      (resolve) => {
        const deltas: number[] = [];
        let prev = performance.now();
        const start = prev;
        const step = (now: number) => {
          deltas.push(now - prev);
          prev = now;
          if (now - start >= 1500) {
            const totalS = (now - start) / 1000;
            const sortedMax = Math.max(...deltas.slice(1));
            resolve({
              fps: deltas.length / totalS,
              frames: deltas.length,
              maxDeltaMs: sortedMax,
            });
            return;
          }
          requestAnimationFrame(step);
        };
        requestAnimationFrame(step);
      },
    );
    return { renderer, ...metrics };
  });

  console.log("[scene3d e2e] frame timing:", timing);
  const isSoftware = /SwiftShader|llvmpipe|Software/i.test(timing.renderer);
  expect(timing.frames).toBeGreaterThan(isSoftware ? 15 : 70);
  expect(timing.fps).toBeGreaterThanOrEqual(isSoftware ? 10 : 55);
  expect(errors).toEqual([]);
});

test("replays a real 480-minute shift at 60x speed with 10 trucks and zero >50ms long tasks", async ({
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

  // Open an API session with CSRF token, create an S001 run, and advance it across the full shift.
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
      { timeout: 20000, intervals: [200, 400] },
    )
    .toBeGreaterThanOrEqual(400);

  await page.goto(`/?run_id=${created.run_id}&speed=60&t=20`);
  const sceneRoot = page.getByTestId("port-scene-3d");
  await expect(sceneRoot).toBeVisible();
  await expect(sceneRoot).toHaveAttribute("data-scene-ready", "true", { timeout: 15000 });
  await expect(sceneRoot).toHaveAttribute("data-vehicle-count", "10", { timeout: 15000 });

  // Allow initial WebGL shader warm-up and async KPI/ECharts panel mount to settle before steady-state measurement.
  await page.waitForTimeout(900);
  const result = await page.evaluate(async () => {
    const c = document.querySelector("canvas");
    const gl = c?.getContext("webgl2") || c?.getContext("webgl");
    const ext = gl?.getExtension("WEBGL_debug_renderer_info");
    const renderer = ext && gl ? String(gl.getParameter(ext.UNMASKED_RENDERER_WEBGL)) : "unknown";

    const longTasks: number[] = [];
    let observer: PerformanceObserver | null = null;
    if (typeof PerformanceObserver !== "undefined") {
      try {
        observer = new PerformanceObserver((list) => {
          for (const entry of list.getEntries()) {
            if (entry.duration > 50) {
              longTasks.push(entry.duration);
            }
          }
        });
        observer.observe({ entryTypes: ["longtask"] });
      } catch {
        observer = null;
      }
    }

    const timing = await new Promise<{ fps: number; frames: number; maxDeltaMs: number }>(
      (resolve) => {
        const deltas: number[] = [];
        let prev = performance.now();
        const start = prev;
        const step = (now: number) => {
          deltas.push(now - prev);
          prev = now;
          if (now - start >= 2000) {
            const totalS = (now - start) / 1000;
            resolve({
              fps: deltas.length / totalS,
              frames: deltas.length,
              maxDeltaMs: Math.max(...deltas.slice(1)),
            });
            return;
          }
          requestAnimationFrame(step);
        };
        requestAnimationFrame(step);
      },
    );

    observer?.disconnect();
    return { renderer, longTasks, ...timing };
  });

  console.log("[scene3d 60x e2e]", result);
  const isSoftware = /SwiftShader|llvmpipe|Software/i.test(result.renderer);
  if (!isSoftware) {
    expect(result.fps).toBeGreaterThanOrEqual(55);
    expect(result.maxDeltaMs).toBeLessThan(50);
  } else {
    expect(result.frames).toBeGreaterThan(20);
  }
  expect(result.longTasks).toEqual([]);
  expect(errors).toEqual([]);
});
