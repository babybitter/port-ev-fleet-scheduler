import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";
import { EvaluationPage } from "@/pages/evaluation/EvaluationPage";
import type { EvaluationDetailResponse, ScenarioSummary } from "@/shared/api/client";

import {
  buildRegimeComparisonOption,
  extractPairedDeltaRows,
  scenariosForRegime,
} from "./evaluationHelpers";

const SAMPLE_SCENARIOS: ScenarioSummary[] = [
  {
    scenario_id: "S001",
    seed: 42,
    load_regime: "normal",
    shift_length_min: 480,
    release_profile: "normal",
    generation_version: "1.0",
    task_count: 40,
    vehicle_count: 10,
    station_count: 3,
    charger_count: 3,
    disturbance_count: 0,
    quality_case_count: 0,
  },
  {
    scenario_id: "S011",
    seed: 43,
    load_regime: "peak",
    shift_length_min: 480,
    release_profile: "peak",
    generation_version: "1.0",
    task_count: 40,
    vehicle_count: 10,
    station_count: 3,
    charger_count: 3,
    disturbance_count: 0,
    quality_case_count: 0,
  },
  {
    scenario_id: "S021",
    seed: 44,
    load_regime: "stress",
    shift_length_min: 480,
    release_profile: "stress",
    generation_version: "1.0",
    task_count: 40,
    vehicle_count: 10,
    station_count: 3,
    charger_count: 3,
    disturbance_count: 0,
    quality_case_count: 0,
  },
];

const COMPLETED_DETAIL: EvaluationDetailResponse = {
  job_id: "EV-TEST0001",
  suite: "web-eval",
  status: "completed",
  seeds: [42, 43, 44],
  policies: ["fcfs_baseline", "rolling_heuristic"],
  scenario_ids: ["S001", "S011", "S021"],
  lease_until: null,
  progress: { total_trials: 6, completed_trials: 6, pending_trials: 0, progress_pct: 100 },
  report: {
    report_version: "1.0",
    suite: "web-eval",
    baseline: "fcfs_baseline",
    policies: ["fcfs_baseline", "rolling_heuristic"],
    fingerprint: {
      code: "1234567890abcdef1234567890abcdef",
      inputs: "abcdef1234567890abcdef1234567890",
      deps: "uv.lock#1234",
    },
    groups: {
      all: {
        scenarios: 3,
        metrics: {
          fcfs_baseline: { on_time_completion_rate_pct: 80.0, energy_per_completed_task_kwh: 14.1 },
          rolling_heuristic: {
            on_time_completion_rate_pct: 90.5,
            energy_per_completed_task_kwh: 12.3,
          },
        },
      },
      normal: {
        scenarios: 1,
        metrics: {
          fcfs_baseline: { on_time_completion_rate_pct: 92.0, energy_per_completed_task_kwh: 12.0 },
          rolling_heuristic: {
            on_time_completion_rate_pct: 95.0,
            energy_per_completed_task_kwh: 11.2,
          },
        },
      },
      peak: {
        scenarios: 1,
        metrics: {
          fcfs_baseline: { on_time_completion_rate_pct: 78.0, energy_per_completed_task_kwh: 14.5 },
          rolling_heuristic: {
            on_time_completion_rate_pct: 89.0,
            energy_per_completed_task_kwh: 12.4,
          },
        },
      },
      stress: {
        scenarios: 1,
        metrics: {
          fcfs_baseline: { on_time_completion_rate_pct: 49.0, energy_per_completed_task_kwh: 16.0 },
          rolling_heuristic: {
            on_time_completion_rate_pct: 80.75,
            energy_per_completed_task_kwh: 13.0,
          },
        },
      },
    },
    paired_delta: {
      "rolling_heuristic-vs-fcfs_baseline": {
        on_time_completion_rate_pct: { mean: 10.5, p90: 31.75, min: 3.0, max: 31.75, n: 3 },
        mean_tardiness_min: { mean: -3.4, p90: -1.2, min: -6.0, max: -1.0, n: 3 },
        by_group: {
          stress: {
            on_time_completion_rate_pct: { mean: 31.75, p90: 31.75, min: 31.75, max: 31.75, n: 1 },
          },
        },
        unfavorable: { all: [{ metric: "energy_cost", mean_delta: 0.2 }] },
      },
    },
    latency_ms: {
      fcfs_baseline: { p50: 0.2, p95: 0.8, max: 1.2, count: 40 },
      rolling_heuristic: { p50: 4.1, p95: 2500.0, max: 3000.0, count: 40 },
    },
  },
};

describe("evaluationHelpers pure functions", () => {
  it("filters scenarios by regime, flattens paired deltas, and builds regime comparison charts", () => {
    expect(scenariosForRegime(SAMPLE_SCENARIOS, "all")).toEqual(["S001", "S011", "S021"]);
    expect(scenariosForRegime(SAMPLE_SCENARIOS, "stress")).toEqual(["S021"]);
    expect(extractPairedDeltaRows(undefined)).toEqual([]);

    // Empty/missing branch coverage on helpers
    expect(extractPairedDeltaRows({ empty: {} })).toEqual([]);
    const sparseOpt = buildRegimeComparisonOption(
      { normal: { scenarios: 0, metrics: {} } } as never,
      ["fcfs_baseline"],
      "on_time_completion_rate_pct",
      "准时率",
    );
    // Missing/unparticipated regimes stay null (never fake 0), while genuine 0 is preserved.
    expect(sparseOpt.series[0]!.data).toEqual([null, null, null, null]);

    const mixedZeroAndNull = buildRegimeComparisonOption(
      {
        normal: {
          scenarios: 1,
          metrics: { fcfs_baseline: { on_time_completion_rate_pct: 0 } },
        },
        stress: {
          scenarios: 2,
          metrics: { fcfs_baseline: { on_time_completion_rate_pct: 75.5 } },
        },
        all: {
          scenarios: 3,
          metrics: { fcfs_baseline: { on_time_completion_rate_pct: 50.33 } },
        },
      } as never,
      ["fcfs_baseline"],
      "on_time_completion_rate_pct",
      "准时率",
    );
    expect(mixedZeroAndNull.series[0]!.data).toEqual([0, null, 75.5, 50.33]);

    const rows = extractPairedDeltaRows(
      COMPLETED_DETAIL.report!.paired_delta as Record<string, unknown>,
    );
    expect(rows).toHaveLength(3);
    expect(rows[0]!.label).toBe("准时完成率");
    expect(rows[0]!.unfavorable).toBe(false);
    expect(rows[1]!.unfavorable).toBe(false);
    expect(rows[2]!.group).toBe("stress");

    const regRow = extractPairedDeltaRows({
      "p-vs-b": {
        on_time_completion_rate_pct: { mean: -2.5, p90: -1, min: -4, max: -1, n: 2 },
        mean_tardiness_min: { mean: 1.2, p90: 2, min: 0.5, max: 2, n: 2 },
      },
    });
    expect(regRow.every((r) => r.unfavorable)).toBe(true);

    const opt = buildRegimeComparisonOption(
      COMPLETED_DETAIL.report!.groups as never,
      ["fcfs_baseline", "rolling_heuristic"],
      "on_time_completion_rate_pct",
      "准时率 (%)",
    );
    expect(opt.series).toHaveLength(2);
    expect(opt.series[0]!.data).toEqual([92, 78, 49, 80]);
  });
});

describe("EvaluationPage & EvaluationWorkbench", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("shows empty state, launches batch evaluation, displays progress, paired deltas, unfavorable alert, and export links", async () => {
    let detailPolls = 0;
    const jobsList: unknown[] = [];

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const raw =
          typeof input === "string"
            ? input
            : input instanceof Request
              ? input.url
              : input.toString();
        const method = input instanceof Request ? input.method : "GET";
        const url = new URL(raw, "http://localhost");
        const okJson = (body: unknown, status = 200) =>
          new Response(JSON.stringify(body), {
            status,
            headers: { "Content-Type": "application/json" },
          });

        if (url.pathname === "/api/v1/session") {
          return okJson({ role: "operator", csrf_token: "tok-ev" });
        }
        if (url.pathname === "/api/v1/scenarios") {
          return okJson(SAMPLE_SCENARIOS);
        }
        if (url.pathname === "/api/v1/evaluations" && method === "GET") {
          return okJson(jobsList);
        }
        if (url.pathname === "/api/v1/evaluations" && method === "POST") {
          jobsList.push({
            job_id: "EV-TEST0001",
            suite: "web-eval",
            status: "running",
            seeds: [42, 43, 44],
            policies: ["fcfs_baseline", "rolling_heuristic"],
            scenario_ids: ["S001", "S011", "S021"],
            lease_until: "2026-12-15T12:30:00Z",
            progress: {
              total_trials: 6,
              completed_trials: 2,
              pending_trials: 4,
              progress_pct: 33.3,
            },
          });
          return okJson(
            { job_id: "EV-TEST0001", suite: "web-eval", status: "queued", total_trials: 6 },
            202,
          );
        }
        if (url.pathname === "/api/v1/evaluations/EV-TEST0001") {
          detailPolls += 1;
          if (detailPolls === 1) {
            return okJson({
              ...COMPLETED_DETAIL,
              status: "running",
              lease_until: "2026-12-15T12:30:00Z",
              progress: {
                total_trials: 6,
                completed_trials: 3,
                pending_trials: 3,
                progress_pct: 50.0,
              },
              report: null,
            });
          }
          return okJson(COMPLETED_DETAIL);
        }
        return okJson({});
      }),
    );

    render(
      <Providers>
        <MemoryRouter>
          <EvaluationPage />
        </MemoryRouter>
      </Providers>,
    );

    // Empty state before launching any job
    await waitFor(() => expect(screen.getByText(/暂无评估记录/)).toBeDefined());

    // Quick regime select buttons + launch
    fireEvent.click(screen.getByTestId("eval-regime-peak"));
    fireEvent.click(screen.getByTestId("eval-regime-all"));
    fireEvent.click(screen.getByTestId("eval-launch-btn"));

    // Polls until completed -> renders fingerprints, chart, paired deltas, latency, unfavorable, export
    await waitFor(
      () => expect(screen.getByTestId("eval-fingerprints").textContent).toContain("uv.lock#1234"),
      { timeout: 4000 },
    );
    expect(screen.getByTestId("eval-progress-section").textContent).toContain("6 / 6");
    expect(screen.getByTestId("eval-report-scope-bar").textContent).toContain(
      "实际基准：先到先服务（基础对照）",
    );
    expect(screen.getByTestId("eval-group-sample-counts").textContent).toContain(
      "常规负荷：1 场景",
    );
    expect(screen.getByTestId("eval-regime-chart")).toBeDefined();
    expect(screen.getByTestId("eval-paired-delta-section").textContent).toContain(
      "rolling_heuristic-vs-fcfs_baseline",
    );
    expect(screen.getByTestId("eval-paired-delta-section").textContent).toContain("pp");
    expect(screen.getByTestId("eval-paired-delta-section").textContent).toContain("优");
    expect(screen.getByTestId("eval-latency-section").textContent).toContain("P95=2500ms");
    expect(screen.getByTestId("eval-unfavorable-alert")).toBeDefined();
    expect(screen.getByTestId("eval-export-json").getAttribute("href")).toBe(
      "/api/v1/evaluations/EV-TEST0001/export?format=json",
    );
    expect(screen.getByTestId("eval-export-markdown").getAttribute("href")).toBe(
      "/api/v1/evaluations/EV-TEST0001/export?format=markdown",
    );
  });

  it("surfaces launch error alert cleanly when creating an evaluation fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const raw =
          typeof input === "string"
            ? input
            : input instanceof Request
              ? input.url
              : input.toString();
        const method = input instanceof Request ? input.method : "GET";
        const url = new URL(raw, "http://localhost");
        const okJson = (body: unknown, status = 200) =>
          new Response(JSON.stringify(body), {
            status,
            headers: { "Content-Type": "application/json" },
          });
        if (url.pathname === "/api/v1/session") {
          return okJson({ role: "operator", csrf_token: "tok-err" });
        }
        if (url.pathname === "/api/v1/scenarios") return okJson(SAMPLE_SCENARIOS);
        if (url.pathname === "/api/v1/evaluations" && method === "GET") return okJson([]);
        return okJson(
          {
            error: {
              code: "validation_error",
              message: "Unknown policy requested",
              request_id: "req-err-1",
            },
          },
          422,
        );
      }),
    );

    render(
      <Providers>
        <MemoryRouter>
          <EvaluationPage />
        </MemoryRouter>
      </Providers>,
    );

    fireEvent.click(screen.getByTestId("eval-launch-btn"));
    await waitFor(() =>
      expect(screen.getByText(/提交的数据未通过校验.*Unknown policy requested/)).toBeDefined(),
    );
  });

  it("covers custom seed mode, failed job state, metric switching, and job row selection", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const raw =
          typeof input === "string"
            ? input
            : input instanceof Request
              ? input.url
              : input.toString();
        const url = new URL(raw, "http://localhost");
        const okJson = (body: unknown, status = 200) =>
          new Response(JSON.stringify(body), {
            status,
            headers: { "Content-Type": "application/json" },
          });
        if (url.pathname === "/api/v1/session") {
          return okJson({ role: "operator", csrf_token: "tok-custom" });
        }
        if (url.pathname === "/api/v1/scenarios") return okJson(SAMPLE_SCENARIOS);
        if (url.pathname === "/api/v1/evaluations/EV-FAILED-1") {
          return okJson({
            ...COMPLETED_DETAIL,
            job_id: "EV-FAILED-1",
            status: "failed",
            report: null,
          });
        }
        if (url.pathname === "/api/v1/evaluations/EV-DONE-2") {
          return okJson({ ...COMPLETED_DETAIL, job_id: "EV-DONE-2" });
        }
        if (url.pathname === "/api/v1/evaluations") {
          return okJson([
            {
              job_id: "EV-DONE-2",
              suite: "s-done",
              status: "completed",
              seeds: [99],
              policies: ["fcfs_baseline", "rolling_heuristic"],
              scenario_ids: ["S001"],
              lease_until: null,
              progress: {
                total_trials: 2,
                completed_trials: 2,
                pending_trials: 0,
                progress_pct: 100,
              },
            },
            {
              job_id: "EV-FAILED-1",
              suite: "s-fail",
              status: "failed",
              seeds: [99],
              policies: ["fcfs_baseline"],
              scenario_ids: ["S001"],
              lease_until: null,
              progress: {
                total_trials: 1,
                completed_trials: 0,
                pending_trials: 1,
                progress_pct: 0,
              },
            },
          ]);
        }
        return okJson({});
      }),
    );

    render(
      <Providers>
        <MemoryRouter>
          <EvaluationPage />
        </MemoryRouter>
      </Providers>,
    );

    await waitFor(() => expect(screen.getByTestId("eval-fingerprints")).toBeDefined());

    // Click second row (failed job) -> shows exception progress bar, then click back to completed job.
    fireEvent.click(screen.getByText("EV-FAILED-1"));
    await waitFor(() => expect(screen.getByTestId("eval-status-tag").textContent).toBe("执行失败"));
    fireEvent.click(screen.getByText("EV-DONE-2"));
    await waitFor(() => expect(screen.getByTestId("eval-fingerprints")).toBeDefined());

    // Toggle metric selector via combobox to energy_per_completed_task_kwh
    const metricCombo = screen.getByLabelText("图表指标").closest(".ant-select")!;
    const input =
      metricCombo.querySelector("input[role='combobox']") ?? screen.getByLabelText("图表指标");
    fireEvent.mouseDown(input);
    const energyOpt = await screen.findAllByText(/单任务耗电量/);
    fireEvent.click(energyOpt[energyOpt.length - 1]!);

    // Click baseline select, toggle custom seed, and clear suite to test fallback
    const baseCombo = screen
      .getByTestId("eval-baseline-select")
      .querySelector("input[role='combobox']")!;
    fireEvent.mouseDown(baseCombo);
    const rollOpts = await screen.findAllByText(/滚动启发式/);
    fireEvent.click(rollOpts[rollOpts.length - 1]!);
    const seedCombo = screen.getByLabelText("种子模式").closest(".ant-select")!;
    fireEvent.mouseDown(seedCombo.querySelector("input[role='combobox']") ?? seedCombo);
    const customOpts = await screen.findAllByText("自定义种子");
    fireEvent.click(customOpts[customOpts.length - 1]!);
    fireEvent.change(screen.getByTestId("eval-custom-seed-input"), { target: { value: "77" } });
    fireEvent.change(screen.getByTestId("eval-suite-input"), { target: { value: "   " } });
    fireEvent.change(screen.getByLabelText("并发工作数"), { target: { value: "4" } });
    fireEvent.click(screen.getByTestId("eval-regime-normal"));
    fireEvent.click(screen.getByTestId("eval-regime-stress"));
    // Clear scenarios & re-select regime via empty suite fallback, plus toggle policy checkboxes
    fireEvent.click(screen.getByRole("checkbox", { name: /固定基线/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /固定基线/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /CP-SAT/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /强化学习/ }));
    fireEvent.click(screen.getByRole("checkbox", { name: /联合滚动/ }));
  });

  it("automatically renews session on 403 session_required when launching an evaluation", async () => {
    let postTries = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const raw =
          typeof input === "string"
            ? input
            : input instanceof Request
              ? input.url
              : input.toString();
        const method = input instanceof Request ? input.method : "GET";
        const url = new URL(raw, "http://localhost");
        const okJson = (body: unknown, status = 200) =>
          new Response(JSON.stringify(body), {
            status,
            headers: { "Content-Type": "application/json" },
          });
        if (url.pathname === "/api/v1/session") {
          return okJson({ role: "operator", csrf_token: "tok-renewed" });
        }
        if (url.pathname === "/api/v1/scenarios") return okJson(SAMPLE_SCENARIOS);
        if (url.pathname === "/api/v1/evaluations" && method === "POST") {
          postTries += 1;
          if (postTries === 1) {
            return okJson(
              {
                error: {
                  code: "session_required",
                  message: "Session expired",
                  request_id: "req-exp",
                },
              },
              403,
            );
          }
          return okJson(
            { job_id: "EV-DONE-2", suite: "renewed", status: "queued", total_trials: 2 },
            202,
          );
        }
        if (url.pathname === "/api/v1/evaluations/EV-DONE-2") {
          return okJson(COMPLETED_DETAIL);
        }
        return okJson([]);
      }),
    );

    render(
      <Providers>
        <MemoryRouter>
          <EvaluationPage />
        </MemoryRouter>
      </Providers>,
    );

    fireEvent.click(screen.getByTestId("eval-launch-btn"));
    await waitFor(() => expect(postTries).toBe(2));
    await waitFor(() => expect(screen.getByTestId("eval-status-tag").textContent).toBe("已完成"));
    fireEvent.click(screen.getByRole("button", { name: /刷新作业状态/ }));
  });

  it("surfaces error alerts when evaluation list or detail queries fail", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const raw =
          typeof input === "string"
            ? input
            : input instanceof Request
              ? input.url
              : input.toString();
        const url = new URL(raw, "http://localhost");
        if (url.pathname === "/api/v1/evaluations") {
          return new Response(
            JSON.stringify({
              error: { code: "internal", message: "db offline", request_id: "r1" },
            }),
            { status: 500, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } });
      }),
    );

    render(
      <Providers>
        <MemoryRouter>
          <EvaluationPage />
        </MemoryRouter>
      </Providers>,
    );

    await waitFor(() => expect(screen.getByText("评估基础数据加载失败")).toBeDefined(), {
      timeout: 5000,
    });
    const retryBtns = screen.getAllByRole("button", { name: /^重\s*试$/ });
    fireEvent.click(retryBtns[0]!);
  });
});
