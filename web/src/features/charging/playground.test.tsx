import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";
import { ChargingPage } from "@/pages/charging/ChargingPage";
import type { ChargingPlanOutput, RunStateResponse, Scenario } from "@/shared/api/client";

import {
  applyConfigVersionToDraft,
  applyHourlyTariffEdit,
  build24HourTariffGrid,
  buildProblemFromRunState,
  buildProblemFromScenario,
  createSampleChargingProblem,
  diffChargingPlans,
  formatShiftClock,
  statusLabelZh,
  statusTagColor,
  TARIFF_TEMPLATES,
  tariffPriceAtMin,
  updateTariffPeriodAt,
} from "./playgroundHelpers";
import { DEFAULT_CHARGING_DRAFT } from "./configValidation";

const SAMPLE_SCENARIO: Scenario = {
  scenario_id: "S003",
  seed: 42,
  load_regime: "peak",
  shift_length_min: 480,
  release_profile: "peak",
  generation_version: "1.0",
  nodes: [{ node_id: "N00", grid_row: 0, grid_col: 0, x_km: 0, y_km: 0, zone_type: "transfer" }],
  edges: [],
  travel_matrix: [],
  tasks: [],
  vehicles: [
    {
      vehicle_id: "S003-V01",
      initial_node: "N00",
      initial_soc_pct: 80,
      battery_capacity_kwh: 137.4,
      reserve_soc_pct: 15,
      charge_threshold_pct: 30,
      charge_target_pct: 80,
      empty_kwh_per_km: 2.4,
    },
  ],
  stations: [{ station_id: "S003-ST01", node_id: "N00", max_power_kw: 180 }],
  chargers: [
    {
      charger_id: "S003-C01",
      station_id: "S003-ST01",
      node_id: "N00",
      power_kw: 60,
      available_from_min: 0,
      available_to_min: 480,
    },
  ],
  tariff: [{ start_min: 0, end_min: 480, price_per_kwh: 0.85, period_type: "flat" }],
  disturbances: [],
  quality_cases: [],
};

const SAMPLE_RUN_STATE: RunStateResponse = {
  run_id: "RUN-S003-1",
  scenario_id: "S003",
  status: "running",
  sim_time_min: 60,
  last_event_seq: 12,
  revision: 1,
  vehicles: [
    {
      vehicle_id: "S003-V01",
      node_id: "N00",
      activity: "idle",
      current_task_id: null,
      target_node: null,
      path: null,
      move_t0: null,
      move_t1: null,
      soc_pct: 32,
      free_from_min: 65,
      quality_status: "valid",
      updated_seq: 12,
    },
  ],
  tasks: [],
  reservations: [
    {
      reservation_id: "RES-1",
      vehicle_id: "S003-V01",
      charger_id: "S003-C01",
      start_min: 70,
      end_min: 110,
      status: "active",
      energy_kwh: 40,
      plan_version: 1,
    },
  ],
  charge_sessions: [],
  soc_log: [],
};

function makePlan(
  overrides: Partial<ChargingPlanOutput> & { status?: ChargingPlanOutput["status"] } = {},
): ChargingPlanOutput {
  return {
    request_id: "REQ-PLAY-2026",
    status: overrides.status ?? "optimal",
    algorithm: overrides.algorithm ?? {
      name: "cpsat",
      version: "1.0.0",
      config_hash: "hash1",
      fallback_from: null,
    },
    solver: overrides.solver ?? {
      engine: "ortools",
      status: "OPTIMAL",
      objective: 42.5,
      best_bound: 42.5,
      gap: 0,
      wall_time_ms: 28.4,
    },
    sessions: overrides.sessions ?? [
      {
        vehicle_id: "S003-V01",
        charger_id: "S003-C01",
        start_min: 130,
        end_min: 190,
        energy_kwh: 60,
        soc_before_pct: 24,
        soc_after_pct: 80,
        wait_min: 0,
      },
      {
        vehicle_id: "S003-V02",
        charger_id: "S003-C02",
        start_min: 100,
        end_min: 160,
        energy_kwh: 55,
        soc_before_pct: 31,
        soc_after_pct: 80,
        wait_min: 5,
      },
    ],
    rejected: overrides.rejected ?? [],
    station_load: overrides.station_load ?? [
      { start_min: 100, end_min: 105, power_kw: 60 },
      { start_min: 130, end_min: 135, power_kw: 120 },
    ],
    metrics: overrides.metrics ?? {
      total_energy_kwh: 115,
      energy_cost: 82.5,
      peak_power_kw: 120,
      total_wait_min: 5,
      reserve_violations: 0,
    },
    warnings: overrides.warnings ?? null,
  };
}

describe("playgroundHelpers pure functions", () => {
  it("formats shift clocks, queries tariff prices, and edits 24h hourly grid", () => {
    expect(formatShiftClock(0)).toBe("00:00");
    expect(formatShiftClock(95)).toBe("01:35");
    expect(formatShiftClock(1440)).toBe("24:00");

    expect(tariffPriceAtMin(TARIFF_TEMPLATES[0]!.periods, 60)).toBe(0.42);
    expect(tariffPriceAtMin(TARIFF_TEMPLATES[0]!.periods, 999)).toBe(1.35);
    expect(tariffPriceAtMin([], 30)).toBe(0.75);

    const grid = build24HourTariffGrid(TARIFF_TEMPLATES[0]!.periods, 480);
    expect(grid).toHaveLength(24);
    expect(grid[0]!.inShift).toBe(true);
    expect(grid[0]!.pricePerKwh).toBe(0.42);
    expect(grid[10]!.inShift).toBe(false);

    // Editing an hour inside shift merges or splits cleanly; editing hour 18 extends shift to 1140m.
    const editedInShift = applyHourlyTariffEdit(TARIFF_TEMPLATES[0]!.periods, 480, 1, {
      price_per_kwh: 0.99,
      period_type: "peak",
    });
    expect(editedInShift.shiftLengthMin).toBe(480);
    expect(tariffPriceAtMin(editedInShift.tariff, 90)).toBe(0.99);

    const editedOutShift = applyHourlyTariffEdit(TARIFF_TEMPLATES[0]!.periods, 480, 18, {
      price_per_kwh: 1.68,
      period_type: "sharp",
    });
    expect(editedOutShift.shiftLengthMin).toBe(1140);
    expect(tariffPriceAtMin(editedOutShift.tariff, 1110)).toBe(1.68);
  });

  it("assembles ChargingProblems from sample, scenario, and live run state", () => {
    const opts = { algorithm: "auto" as const, timeLimitMs: 1500, seed: 42, slotMin: 5 };
    const sample = createSampleChargingProblem(DEFAULT_CHARGING_DRAFT, opts);
    expect(sample.vehicles).toHaveLength(4);
    expect(sample.chargers).toHaveLength(3);
    expect("seq" in sample.tariff[0]!).toBe(false);

    const fromScenario = buildProblemFromScenario(SAMPLE_SCENARIO, DEFAULT_CHARGING_DRAFT, opts);
    expect(fromScenario.scenario_id).toBe("S003");
    expect(fromScenario.vehicles[0]!.node_id).toBe("N00");
    expect(fromScenario.station.station_id).toBe("S003-ST01");

    const fromRun = buildProblemFromRunState(
      SAMPLE_SCENARIO,
      "RUN-S003-1",
      SAMPLE_RUN_STATE,
      DEFAULT_CHARGING_DRAFT,
      opts,
    );
    expect(fromRun.run_id).toBe("RUN-S003-1");
    expect(fromRun.chargers[0]!.bookings).toHaveLength(1);

    // Empty candidate vehicles falls back to scenario vehicles
    const fromEmptyRun = buildProblemFromRunState(
      SAMPLE_SCENARIO,
      "RUN-EMPTY",
      { ...SAMPLE_RUN_STATE, vehicles: [] },
      DEFAULT_CHARGING_DRAFT,
      opts,
    );
    expect(fromEmptyRun.vehicles).toHaveLength(1);
  });

  it("computes session/metric/rejection diffs and status badges accurately", () => {
    const baseline = makePlan({
      rejected: [{ vehicle_id: "S003-V05", reason: "no_capacity" }],
    });
    const next = makePlan({
      status: "fallback",
      algorithm: {
        name: "heuristic",
        version: "1.0.0",
        config_hash: "h",
        fallback_from: "cpsat",
      },
      sessions: [
        {
          vehicle_id: "S003-V01",
          charger_id: "S003-C02",
          start_min: 150,
          end_min: 210,
          energy_kwh: 58,
          soc_before_pct: 24,
          soc_after_pct: 78,
          wait_min: 2,
        },
        {
          vehicle_id: "S003-V03",
          charger_id: "S003-C01",
          start_min: 180,
          end_min: 230,
          energy_kwh: 50,
          soc_before_pct: 29,
          soc_after_pct: 75,
          wait_min: 0,
        },
      ],
      rejected: [{ vehicle_id: "S003-V06", reason: "horizon_exceeded" }],
      metrics: {
        total_energy_kwh: 108,
        energy_cost: 64.2,
        peak_power_kw: 60,
        total_wait_min: 2,
        reserve_violations: 0,
      },
    });

    const noBase = diffChargingPlans(null, baseline);
    expect(noBase.hasBaseline).toBe(false);
    expect(noBase.sessions.every((s) => s.kind === "unchanged")).toBe(true);

    const diff = diffChargingPlans(baseline, next);
    expect(diff.hasBaseline).toBe(true);
    expect(diff.metrics.find((m) => m.key === "energy_cost")?.trend).toBe("improved");
    expect(diff.metrics.find((m) => m.key === "served_vehicles")?.trend).toBe("unchanged");
    expect(diff.sessions.find((s) => s.vehicleId === "S003-V01")?.kind).toBe("changed");
    expect(diff.sessions.find((s) => s.vehicleId === "S003-V02")?.kind).toBe("removed");
    expect(diff.sessions.find((s) => s.vehicleId === "S003-V03")?.kind).toBe("added");
    expect(diff.addedRejected).toEqual(["S003-V06"]);
    expect(diff.removedRejected).toEqual(["S003-V05"]);

    expect(statusTagColor("optimal")).toBe("success");
    expect(statusTagColor("feasible")).toBe("processing");
    expect(statusTagColor("fallback")).toBe("warning");
    expect(statusTagColor("timeout")).toBe("error");
    expect(statusLabelZh("fallback")).toContain("已回退");
    expect(statusLabelZh("timeout")).toContain("超时");
    expect(statusLabelZh("feasible")).toContain("可行");
    expect(statusLabelZh("infeasible")).toContain("不可行");
    expect(statusLabelZh("error")).toContain("错误");

    const applied = applyConfigVersionToDraft({
      config_version_id: "CFG-1",
      kind: "objective_weights",
      version: 1,
      created_by: "operator",
      created_at: "2026-12-15T00:00:00Z",
      shift_length_min: 480,
      stations: [],
      chargers: [],
      tariff: [],
      weights: {},
      notes: null,
    });
    expect(applied.weights.energy_cost).toBe(1.0);
  });
});

describe("TariffEditorPanel, WeightsPresetPanel & ChargingPlaygroundPanel on ChargingPage", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("edits TOU templates, 24h hourly grid, weight presets, sync/async optimize, algorithm compare, and scenario/run assembly", async () => {
    let optimizeCall = 0;
    let asyncPollCount = 0;
    const plan1 = makePlan({
      status: "fallback",
      algorithm: {
        name: "heuristic",
        version: "1.0.0",
        config_hash: "h1",
        fallback_from: "cpsat",
      },
      warnings: ["CP-SAT timed out; fell back to heuristic"],
      rejected: [{ vehicle_id: "S003-V04", reason: "no_capacity" }],
    });
    const plan2 = makePlan({
      status: "optimal",
      sessions: [
        {
          vehicle_id: "S003-V01",
          charger_id: "S003-C02",
          start_min: 140,
          end_min: 195,
          energy_kwh: 55,
          soc_before_pct: 24,
          soc_after_pct: 76,
          wait_min: 0,
        },
        {
          vehicle_id: "S003-V03",
          charger_id: "S003-C01",
          start_min: 160,
          end_min: 215,
          energy_kwh: 52,
          soc_before_pct: 28,
          soc_after_pct: 75,
          wait_min: 0,
        },
      ],
      metrics: {
        total_energy_kwh: 107,
        energy_cost: 58.4,
        peak_power_kw: 60,
        total_wait_min: 0,
        reserve_violations: 0,
      },
    });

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
          return okJson({ role: "operator", csrf_token: "tok-pg" });
        }
        if (url.pathname === "/api/v1/configs") {
          return okJson([]);
        }
        if (url.pathname === "/api/v1/charging/algorithms") {
          return okJson({
            default_algorithm: "auto",
            fallback_chain: ["cpsat", "milp_pulp", "heuristic"],
            algorithms: [
              { name: "heuristic", version: "1.0.0", capabilities: ["tou"], options_schema: {} },
              { name: "cpsat", version: "1.0.0", capabilities: ["milp"], options_schema: {} },
            ],
          });
        }
        if (url.pathname === "/api/v1/scenarios" && method === "GET") {
          return okJson([
            {
              scenario_id: "S003",
              seed: 42,
              load_regime: "peak",
              task_count: 40,
              vehicle_count: 10,
              charger_count: 3,
            },
          ]);
        }
        if (url.pathname === "/api/v1/scenarios/S003") {
          return okJson(SAMPLE_SCENARIO);
        }
        if (url.pathname === "/api/v1/runs" && method === "GET") {
          return okJson([
            {
              run_id: "RUN-S003-1",
              scenario_id: "S003",
              load_regime: "peak",
              policy: "rolling_heuristic",
              policy_version: "1.0.0",
              config_version_id: null,
              seed: 42,
              status: "running",
              outcome: null,
              sim_time_min: 60,
              shift_length_min: 480,
              last_event_seq: 12,
              running: false,
              revision: 1,
              job: null,
              worker: { state: "idle", pid: 1, heartbeat_ms: 5 },
            },
          ]);
        }
        if (url.pathname === "/api/v1/runs/RUN-S003-1") {
          return okJson({
            run_id: "RUN-S003-1",
            scenario_id: "S003",
            load_regime: "peak",
            policy: "rolling_heuristic",
            policy_version: "1.0.0",
            config_version_id: null,
            seed: 42,
            status: "running",
            outcome: null,
            sim_time_min: 60,
            shift_length_min: 480,
            last_event_seq: 12,
            running: false,
            revision: 1,
            job: null,
            worker: { state: "idle", pid: 1, heartbeat_ms: 5 },
          });
        }
        if (url.pathname === "/api/v1/runs/RUN-S003-1/state") {
          return okJson(SAMPLE_RUN_STATE);
        }
        if (url.pathname === "/api/v1/charging/optimize") {
          const urlObj = new URL(raw, "http://localhost");
          if (urlObj.searchParams.get("async_mode") === "true") {
            return okJson({ job_id: "CHG-ASYNC-1", request_id: "REQ-1", status: "queued" }, 202);
          }
          optimizeCall += 1;
          return okJson(optimizeCall % 2 === 1 ? plan1 : plan2, 200);
        }
        if (url.pathname === "/api/v1/charging/jobs/CHG-ASYNC-1") {
          asyncPollCount += 1;
          if (asyncPollCount === 1) {
            return okJson({
              job_id: "CHG-ASYNC-1",
              request_id: "REQ-1",
              status: "running",
              plan: null,
              error: null,
              created_at: "2026-12-15T00:00:00Z",
              started_at: "2026-12-15T00:00:00Z",
              finished_at: null,
            });
          }
          return okJson({
            job_id: "CHG-ASYNC-1",
            request_id: "REQ-1",
            status: "completed",
            plan: plan2,
            error: null,
            created_at: "2026-12-15T00:00:00Z",
            started_at: "2026-12-15T00:00:00Z",
            finished_at: "2026-12-15T00:00:01Z",
          });
        }
        if (url.pathname === "/api/v1/charging/validate") {
          return okJson({
            valid: true,
            violations: [],
            reserve_violations: 0,
            metrics: plan2.metrics,
          });
        }
        return okJson({});
      }),
    );

    render(
      <Providers>
        <MemoryRouter>
          <ChargingPage />
        </MemoryRouter>
      </Providers>,
    );

    // 1. Registered algorithms bar loads from /api/v1/charging/algorithms
    await waitFor(() =>
      expect(screen.getByTestId("registered-algorithms-bar").textContent).toContain("cpsat"),
    );

    // 2. Tariff templates & editing
    fireEvent.click(screen.getByTestId("tariff-tpl-daily_24h_tou"));
    fireEvent.click(screen.getByTestId("tariff-tpl-flat_rate"));
    fireEvent.click(screen.getByTestId("tariff-tpl-shift_tou"));
    fireEvent.click(screen.getByTestId("add-tariff-period-btn"));
    fireEvent.click(screen.getByLabelText("删时段-3"));
    fireEvent.change(screen.getByLabelText("电价起-0"), { target: { value: "0" } });
    fireEvent.change(screen.getByLabelText("电价止-0"), { target: { value: "180" } });
    fireEvent.change(screen.getByLabelText("电价单价-0"), { target: { value: "0.45" } });
    fireEvent.change(screen.getByLabelText("24h电价-2"), { target: { value: "0.50" } });

    // 3. Weight preset
    fireEvent.click(screen.getByTestId("weight-preset-cost_peak"));
    expect(screen.getByTestId("weights-preset-card").textContent).toContain("电费与削峰优先");

    // 4. First sync optimize -> fallback status + fallback_from + independent validation
    fireEvent.click(screen.getByTestId("run-optimize-btn"));
    await waitFor(() =>
      expect(screen.getByTestId("plan-status-tag").textContent).toContain("fallback"),
    );
    expect(screen.getByTestId("plan-fallback-tag").textContent).toContain("cpsat");
    expect(screen.getByTestId("plan-validate-tag").textContent).toContain("0 余量违规");
    expect(screen.getByTestId("plan-power-chart")).toBeDefined();
    expect(screen.getByTestId("plan-sessions-diff-table").textContent).toContain("S003-V01");

    // 5. Second sync optimize -> automatic diff highlight against previous plan
    fireEvent.click(screen.getByTestId("weight-preset-low_wait"));
    fireEvent.click(screen.getByTestId("run-optimize-btn"));
    await waitFor(() =>
      expect(screen.getByTestId("plan-sessions-diff-table").textContent).toContain("新增"),
    );
    expect(screen.getByTestId("plan-sessions-diff-table").textContent).toContain("移除");
    expect(screen.getByTestId("plan-sessions-diff-table").textContent).toContain("变更");

    // Pin baseline
    fireEvent.click(screen.getByTestId("pin-baseline-btn"));

    // 6. Async 202 mode -> polls /jobs/CHG-ASYNC-1 until completed
    fireEvent.click(screen.getByTestId("async-mode-checkbox"));
    fireEvent.click(screen.getByTestId("run-optimize-btn"));
    await waitFor(() =>
      expect(screen.getByTestId("async-job-banner").textContent).toContain("CHG-ASYNC-1"),
    );

    // 7. Multi-algorithm horizontal comparison
    fireEvent.click(screen.getByTestId("compare-algos-btn"));
    await waitFor(() =>
      expect(screen.getByTestId("algo-compare-section").textContent).toContain("milp_pulp"),
    );
    expect(screen.getByTestId("algo-compare-section").textContent).toContain("heuristic");
    expect(screen.getByTestId("algo-compare-section").textContent).toContain("cpsat");

    // 8. Assemble from scenario, assemble from run state, and validate bad JSON
    fireEvent.click(screen.getByTestId("toggle-json-editor-btn"));
    const sourceCombo = screen
      .getByTestId("playground-source-select")
      .querySelector("input[role='combobox']")!;
    fireEvent.mouseDown(sourceCombo);
    const scenOpts = await screen.findAllByText("从场景装配");
    fireEvent.click(scenOpts[scenOpts.length - 1]!);
    fireEvent.click(screen.getByTestId("load-scenario-problem-btn"));
    await waitFor(() =>
      expect(
        (screen.getByLabelText("ChargingProblem JSON") as HTMLTextAreaElement).value,
      ).toContain("S003-ST01"),
    );

    fireEvent.mouseDown(sourceCombo);
    const runOpts = await screen.findAllByText("从运行状态装配");
    fireEvent.click(runOpts[runOpts.length - 1]!);
    fireEvent.click(screen.getByTestId("load-run-problem-btn"));
    await waitFor(() =>
      expect(
        (screen.getByLabelText("ChargingProblem JSON") as HTMLTextAreaElement).value,
      ).toContain("RUN-S003-1"),
    );

    fireEvent.change(screen.getByLabelText("ChargingProblem JSON"), {
      target: { value: "{invalid json" },
    });
    fireEvent.click(screen.getByTestId("run-optimize-btn"));
    await waitFor(() => expect(screen.getByText(/JSON 解析失败/)).toBeDefined());

    // Collapse JSON editor again
    fireEvent.click(screen.getByTestId("toggle-json-editor-btn"));
  });

  it("handles shift span toggle, empty tariff alert, validation violations, empty load, and optimize/async error paths", async () => {
    expect(
      updateTariffPeriodAt(TARIFF_TEMPLATES[0]!.periods, 99, { price_per_kwh: 1 }),
    ).toHaveLength(3);
    let failMode: "empty_plan" | "async_fail" | "http_422" = "empty_plan";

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
          return okJson({ role: "operator", csrf_token: "tok-err" });
        }
        if (url.pathname === "/api/v1/runs" && url.searchParams.get("limit") === "20") {
          return okJson([]);
        }
        if (url.pathname === "/api/v1/charging/optimize") {
          if (url.searchParams.get("async_mode") === "true") {
            return okJson({ job_id: "CHG-FAIL-1", request_id: "REQ-1", status: "queued" }, 202);
          }
          if (failMode === "http_422") {
            return okJson(
              {
                error: {
                  code: "validation_error",
                  message: "Infeasible station limit",
                  request_id: "req-422",
                },
              },
              422,
            );
          }
          return okJson(
            makePlan({
              status: "timeout",
              sessions: [],
              station_load: [],
              warnings: [],
            }),
            200,
          );
        }
        if (url.pathname === "/api/v1/charging/jobs/CHG-FAIL-1") {
          return okJson({
            job_id: "CHG-FAIL-1",
            request_id: "REQ-1",
            status: "failed",
            plan: null,
            error: { field: "optimize", message: "Worker solver crashed" },
            created_at: "2026-12-15T00:00:00Z",
            started_at: "2026-12-15T00:00:00Z",
            finished_at: "2026-12-15T00:00:01Z",
          });
        }
        if (url.pathname === "/api/v1/charging/validate") {
          return okJson({
            valid: false,
            violations: ["Vehicle V01 drops below reserve SOC"],
            reserve_violations: 1,
            metrics: {
              total_energy_kwh: 0,
              energy_cost: 0,
              peak_power_kw: 0,
              total_wait_min: 0,
              reserve_violations: 1,
            },
          });
        }
        return okJson({});
      }),
    );

    render(
      <Providers>
        <MemoryRouter>
          <ChargingPage />
        </MemoryRouter>
      </Providers>,
    );

    // Shift span dropdown -> 24h, then delete all periods -> empty tariff Alert
    const shiftCombo = screen
      .getByTestId("shift-length-select")
      .querySelector("input[role='combobox']")!;
    fireEvent.mouseDown(shiftCombo);
    const opt24 = await screen.findAllByText(/24 小时全天/);
    fireEvent.click(opt24[opt24.length - 1]!);
    await waitFor(() =>
      expect(screen.getByTestId("tariff-editor-card").textContent).toContain("4 段"),
    );

    for (let i = 0; i < 4; i++) {
      fireEvent.click(screen.getByLabelText("删时段-0"));
    }
    await waitFor(() => expect(screen.getByText(/当前未配置分时电价时段/)).toBeDefined());

    // Empty run list error path
    const sourceCombo = screen
      .getByTestId("playground-source-select")
      .querySelector("input[role='combobox']")!;
    fireEvent.mouseDown(sourceCombo);
    const runOpt = await screen.findAllByText("从运行状态装配");
    fireEvent.click(runOpt[runOpt.length - 1]!);
    fireEvent.click(screen.getByTestId("load-run-problem-btn"));
    await waitFor(() => expect(screen.getByText(/当前没有可用的历史或实时运行/)).toBeDefined());

    // Switch back to sample, solve with empty station_load + validation violation
    fireEvent.mouseDown(sourceCombo);
    const sampleOpt = await screen.findAllByText("内置 S003 样例");
    fireEvent.click(sampleOpt[sampleOpt.length - 1]!);
    fireEvent.click(screen.getByTestId("run-optimize-btn"));
    await waitFor(() => expect(screen.getByText(/独立校验失败/)).toBeDefined());
    expect(screen.getByText(/当前方案无站级功率输出/)).toBeDefined();

    // Async job failed path
    fireEvent.click(screen.getByTestId("async-mode-checkbox"));
    fireEvent.click(screen.getByTestId("run-optimize-btn"));
    await waitFor(() => expect(screen.getByText(/Worker solver crashed/)).toBeDefined());

    // Uncheck async -> HTTP 422 solveError path
    fireEvent.click(screen.getByTestId("async-mode-checkbox"));
    failMode = "http_422";
    fireEvent.click(screen.getByTestId("run-optimize-btn"));
    await waitFor(() => expect(screen.getByText(/Infeasible station limit/)).toBeDefined());
  });
});
