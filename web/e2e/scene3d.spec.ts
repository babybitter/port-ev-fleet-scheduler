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
  await page.goto("/replay");
  await expect(page.getByRole("heading", { level: 2 })).toHaveText("回放台");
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
