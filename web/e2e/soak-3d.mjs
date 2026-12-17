#!/usr/bin/env node
/**
 * Configurable-duration Playwright 3D continuous playback memory soak harness.
 *
 * Measures Chromium JS Heap (with --js-flags=--expose-gc when available),
 * rAF frame cadence, and >50ms long tasks while looping 60x 3D shift playback
 * against the running container stack (default http://127.0.0.1:8080).
 */

import fs from "node:fs";
import path from "node:path";
import { chromium } from "@playwright/test";

function parseArgs(argv) {
  const opts = {
    url: process.env.PORTEV_STACK_URL ?? "http://127.0.0.1:8080",
    durationSeconds: 30,
    sampleIntervalSeconds: 5,
    scenarioId: "S001",
    out: "",
  };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--url" && argv[i + 1]) opts.url = argv[++i];
    else if (arg === "--duration-seconds" && argv[i + 1]) opts.durationSeconds = Number(argv[++i]);
    else if (arg === "--sample-interval" && argv[i + 1])
      opts.sampleIntervalSeconds = Number(argv[++i]);
    else if (arg === "--scenario-id" && argv[i + 1]) opts.scenarioId = argv[++i];
    else if (arg === "--out" && argv[i + 1]) opts.out = argv[++i];
  }
  return opts;
}

function linearSlopeMbPerMin(samples) {
  if (samples.length < 2) return 0;
  const xs = samples.map((s) => s.elapsed_s / 60);
  const ys = samples.map((s) => s.heap_mb);
  const mx = xs.reduce((a, b) => a + b, 0) / xs.length;
  const my = ys.reduce((a, b) => a + b, 0) / ys.length;
  let num = 0;
  let den = 0;
  for (let i = 0; i < xs.length; i += 1) {
    num += (xs[i] - mx) * (ys[i] - my);
    den += (xs[i] - mx) * (xs[i] - mx);
  }
  return den <= 1e-12 ? 0 : Number((num / den).toFixed(4));
}

async function ensureRun(baseURL, scenarioId) {
  const sessRes = await fetch(`${baseURL}/api/v1/session`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: "{}",
  });
  if (!sessRes.ok) throw new Error(`session open failed: ${sessRes.status}`);
  const cookie = sessRes.headers.get("set-cookie")?.split(";")[0] ?? "";
  const { csrf_token: csrf } = await sessRes.json();

  const createRes = await fetch(`${baseURL}/api/v1/runs`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-csrf-token": csrf,
      cookie,
    },
    body: JSON.stringify({ scenario_id: scenarioId, policy: "rolling_heuristic", seed: 42 }),
  });
  if (!createRes.ok) throw new Error(`run create failed: ${createRes.status}`);
  const { run_id: runId } = await createRes.json();

  const advRes = await fetch(`${baseURL}/api/v1/runs/${runId}/advance`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-csrf-token": csrf,
      cookie,
    },
    body: JSON.stringify({ to_min: 480 }),
  });
  if (!advRes.ok) throw new Error(`advance failed: ${advRes.status}`);

  const deadline = Date.now() + 30_000;
  while (Date.now() < deadline) {
    const r = await fetch(`${baseURL}/api/v1/runs/${runId}`);
    if (r.ok) {
      const body = await r.json();
      if (body.sim_time_min >= 400) return runId;
    }
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error(`run ${runId} did not advance to 480m in time`);
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  const baseURL = opts.url.replace(/\/$/, "");
  const runId = await ensureRun(baseURL, opts.scenarioId);

  const launchArgs = ["--js-flags=--expose-gc"];
  if (process.platform === "win32") {
    launchArgs.push("--use-gl=angle", "--use-angle=d3d11");
  }
  const browser = await chromium.launch({ headless: true, args: launchArgs });
  const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const page = await context.newPage();
  const cdp = await context.newCDPSession(page);
  await cdp.send("Performance.enable");
  await page.addInitScript(() => {
    window.__soakLongTasks = [];
    try {
      const obs = new PerformanceObserver((list) => {
        for (const e of list.getEntries()) {
          if (e.duration > 50) window.__soakLongTasks.push(e.duration);
        }
      });
      obs.observe({ entryTypes: ["longtask"] });
    } catch {
      // ignore unsupported environments
    }
  });

  const pageErrors = [];
  page.on("pageerror", (err) => pageErrors.push(err.message));

  await page.goto(`${baseURL}/replay?run_id=${runId}`);
  const sceneRoot = page.getByTestId("port-scene-3d");
  await sceneRoot.waitFor({ state: "visible", timeout: 15_000 });
  await page.waitForFunction(
    () =>
      document.querySelector('[data-testid="port-scene-3d"]')?.getAttribute("data-scene-ready") ===
      "true",
    { timeout: 15_000 },
  );
  await page.waitForTimeout(1000);
  // Select 60x speed and start continuous playback; reset longtask counter after warm-up.
  await page.getByRole("button", { name: "60x" }).click();
  await page.getByRole("button", { name: /播放/ }).click();
  await page.waitForTimeout(500);
  await page.evaluate(() => {
    window.__soakLongTasks = [];
  });

  const samples = [];
  const loopTransitions = [];
  let rewindCount = 0;
  let lastClockMin = null;
  let lastQualityTier = null;
  let lastFrameDeltaMs = null;
  let currentLoopStartMin = null;
  let maxClockMinSeen = 0;

  // Install lightweight passive rAF delta monitor on the page (zero simulation clock interference).
  await page.evaluate(() => {
    window.__soakFrameCount = 0;
    window.__soakLastFrameTs = performance.now();
    window.__soakLastDeltaMs = 0;
    function trackFrame(now) {
      window.__soakFrameCount += 1;
      window.__soakLastDeltaMs = now - window.__soakLastFrameTs;
      window.__soakLastFrameTs = now;
      requestAnimationFrame(trackFrame);
    }
    requestAnimationFrame(trackFrame);
  });

  const tStart = Date.now();

  while (true) {
    const elapsedS = (Date.now() - tStart) / 1000;
    await cdp.send("HeapProfiler.collectGarbage").catch(() => {});
    const metrics = await cdp.send("Performance.getMetrics");
    const heapMetric = metrics.metrics.find((m) => m.name === "JSHeapUsedSize");
    if (!heapMetric) throw new Error("CDP Performance.getMetrics missing JSHeapUsedSize");
    const heapMb = Number((heapMetric.value / (1024 * 1024)).toFixed(3));

    const sampleMeta = await page.evaluate(() => {
      const root = document.querySelector('[data-testid="port-scene-3d"]');
      const clk = document.querySelector('[data-testid="replay-clock-readout"]')?.textContent ?? "";
      const m = clk.match(/([\d.]+)m\s*\//);
      return {
        clock_min: m ? Number(m[1]) : null,
        quality_tier: root ? Number(root.getAttribute("data-quality-tier")) : null,
        frame_delta_ms: Number((window.__soakLastDeltaMs ?? 0).toFixed(2)),
        total_frames: window.__soakFrameCount ?? 0,
      };
    });

    if (currentLoopStartMin === null && sampleMeta.clock_min !== null) {
      currentLoopStartMin = sampleMeta.clock_min;
    }
    if (sampleMeta.clock_min !== null) {
      lastClockMin = sampleMeta.clock_min;
      if (lastClockMin > maxClockMinSeen) maxClockMinSeen = lastClockMin;
    }
    lastQualityTier = sampleMeta.quality_tier;
    lastFrameDeltaMs = sampleMeta.frame_delta_ms;

    samples.push({
      elapsed_s: Number(elapsedS.toFixed(2)),
      heap_mb: heapMb,
      clock_min: sampleMeta.clock_min,
      quality_tier: sampleMeta.quality_tier,
      frame_delta_ms: sampleMeta.frame_delta_ms,
    });

    if (elapsedS >= opts.durationSeconds) break;

    await page.waitForTimeout(
      Math.min(opts.sampleIntervalSeconds, Math.max(0.5, opts.durationSeconds - elapsedS)) * 1000,
    );
    // Loop seamlessly back to t=0 if playback reached the end of the 480-min shift.
    const clockText = await page.getByTestId("replay-clock-readout").innerText();
    const match = clockText.match(/([\d.]+)m\s*\//);
    if (match && Number(match[1]) >= 450) {
      const endMin = Number(match[1]);
      await page.evaluate(() => {
        const input = document.querySelector('[data-testid="replay-scrubber"]');
        if (!input) return;
        const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
        setter?.call(input, "0");
        input.dispatchEvent(new Event("input", { bubbles: true }));
        input.dispatchEvent(new Event("change", { bubbles: true }));
        input.dispatchEvent(new PointerEvent("pointerup", { bubbles: true }));
      });
      const playBtn = page.getByRole("button", { name: /播放/ });
      if (await playBtn.isVisible()) {
        await playBtn.click();
      }
      rewindCount += 1;
      loopTransitions.push({
        loop: rewindCount,
        start_min: currentLoopStartMin ?? 0,
        end_min: endMin,
        rewound_at_s: Number(((Date.now() - tStart) / 1000).toFixed(2)),
      });
      currentLoopStartMin = 0;
    }
  }

  const soakWindow = await page.evaluate(() => ({
    longTasksCount: (window.__soakLongTasks ?? []).length,
    totalFrames: window.__soakFrameCount ?? 0,
  }));
  const longTasksCount = soakWindow.longTasksCount;
  const durationSecondsActual = Number(((Date.now() - tStart) / 1000).toFixed(2));
  const avgFps = Number((soakWindow.totalFrames / Math.max(1, durationSecondsActual)).toFixed(2));
  const renderer = await page.evaluate(() => {
    const c = document.querySelector("canvas");
    const gl = c?.getContext("webgl2") || c?.getContext("webgl");
    const ext = gl?.getExtension("WEBGL_debug_renderer_info");
    return ext && gl ? String(gl.getParameter(ext.UNMASKED_RENDERER_WEBGL)) : "unknown";
  });
  await browser.close();

  const startHeap = samples[0]?.heap_mb ?? 0;
  const endHeap = samples[samples.length - 1]?.heap_mb ?? 0;
  const peakHeap = Math.max(...samples.map((s) => s.heap_mb), 0);
  const deltaMb = Number((endHeap - startHeap).toFixed(3));
  const slope = linearSlopeMbPerMin(samples);
  const clockProgressed = maxClockMinSeen >= 100 && (opts.durationSeconds < 60 || rewindCount >= 1);
  const passed =
    pageErrors.length === 0 &&
    clockProgressed &&
    deltaMb <= 64 &&
    (slope <= 4.0 || samples.length < 4);

  const result = {
    run_id: runId,
    renderer,
    duration_s: durationSecondsActual,
    sample_interval_s: opts.sampleIntervalSeconds,
    samples_count: samples.length,
    total_frames: soakWindow.totalFrames,
    avg_fps: avgFps,
    last_frame_delta_ms: lastFrameDeltaMs,
    last_quality_tier: lastQualityTier,
    last_clock_min: lastClockMin,
    max_clock_min_seen: maxClockMinSeen,
    rewind_count: rewindCount,
    completed_loops: loopTransitions.length,
    loop_transitions: loopTransitions,
    samples,
    start_heap_mb: startHeap,
    end_heap_mb: endHeap,
    peak_heap_mb: peakHeap,
    delta_mb: deltaMb,
    slope_mb_per_min: slope,
    long_tasks_count: longTasksCount,
    page_errors: pageErrors,
    passed,
  };

  const jsonText = JSON.stringify(result, null, 2) + "\n";
  if (opts.out) {
    fs.mkdirSync(path.dirname(opts.out), { recursive: true });
    fs.writeFileSync(opts.out, jsonText, "utf-8");
  }
  process.stdout.write(jsonText);
  if (!passed) process.exit(1);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
