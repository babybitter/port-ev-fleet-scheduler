/** Opt-in smoke check against the two dedicated demo stacks. No business commands. */
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { chromium } from "@playwright/test";

const origins = ["http://127.0.0.1:8081", "http://127.0.0.1:8082"];
const browser = await chromium.launch();
try {
  const context = await browser.newContext();
  const api = context.request;
  const sample = JSON.parse(
    await readFile(
      new URL("../../contracts/examples/charging-problem.v1.json", import.meta.url),
      "utf8",
    ),
  );
  sample.options.algorithm = "heuristic";
  const pages = await Promise.all(origins.map(() => context.newPage()));
  const external = new Set(),
    errors = [];
  for (const p of pages) {
    p.on("pageerror", (e) => errors.push(e.message));
    p.on("request", (req) => {
      const u = new URL(req.url());
      if (u.protocol.startsWith("http") && !origins.includes(u.origin)) external.add(u.origin);
    });
  }
  const [a, b] = origins;
  const runs = async () =>
    Promise.all(
      origins.map(async (u) =>
        (await (await api.get(u + "/api/v1/runs?limit=50")).json()).map((r) => [
          r.run_id,
          r.revision,
        ]),
      ),
    );
  const before = await runs();
  for (const [i, path] of ["/command/", "/compare?show=1"].entries()) {
    await pages[i].goto(origins[i] + path);
    await pages[i].locator(".tiles").waitFor();
    await pages[i].getByRole("button", { name: "班末结果" }).click();
    const probe = await api.get(origins[i] + "/lab/compare?mode=branch&kind=-1");
    assert.equal(probe.status(), 422);
    assert.equal((await api.get(origins[i] + "/lab/health")).status(), 200);
  }
  assert.deepEqual(await runs(), before);
  const session = async (u) => {
    const r = await api.post(u + "/api/v1/session", { data: {} });
    assert.equal(r.status(), 200);
    return (await r.json()).csrf_token;
  };
  const tokenA = await session(a),
    tokenB = await session(b);
  assert.notEqual(tokenA, tokenB);
  const names = (await context.cookies()).map((c) => c.name);
  assert(names.includes("portev_demo_8081") && names.includes("portev_demo_8082"));
  const solve = (origin, token) =>
    api.post(origin + "/api/v1/charging/optimize?async_mode=true", {
      data: sample,
      headers: { "X-CSRF-Token": token },
    });
  assert.equal((await solve(a, tokenB)).status(), 403);
  const accepted = await solve(a, tokenA);
  assert.equal(accepted.status(), 202);
  const path = "/api/v1/charging/jobs/" + (await accepted.json()).job_id;
  assert.equal((await api.get(b + path)).status(), 404);
  assert.equal((await api.get(a + path)).status(), 200);
  await session(a);
  assert.equal((await api.get(a + path)).status(), 404);
  assert.equal((await solve(a, tokenA)).status(), 403);
  assert.equal((await solve(b, tokenB)).status(), 202);
  await pages[0].goto(a + "/charging");
  await pages[0].getByTestId("run-optimize-btn").waitFor();
  await session(a);
  const codes = [];
  pages[0].on("response", (r) => {
    if (r.url().includes("/charging/optimize")) codes.push(r.status());
  });
  await pages[0].getByTestId("run-optimize-btn").click();
  await pages[0].getByTestId("plan-status-tag").waitFor();
  assert.equal(codes[0], 403);
  assert.ok([200, 202].includes(codes[1]));
  assert.deepEqual([...external], []);
  assert.deepEqual(errors, []);
  console.log(
    JSON.stringify({
      origins,
      names,
      unchangedRuns: before.map((x) => x.length),
      crossCsrf: 403,
      foreignJob: 404,
      sessionRetry: codes,
      external: [...external],
      errors,
    }),
  );
} finally {
  await browser.close();
}
