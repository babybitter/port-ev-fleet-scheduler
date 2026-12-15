import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/features/scene3d/PortSceneCanvas", () => ({
  default: function MockCanvas({ onReady }: { onReady?: () => void }) {
    useEffect(() => {
      onReady?.();
    }, [onReady]);
    return <div data-testid="mock-console-3d" />;
  },
}));

const { capturedCharts } = vi.hoisted(() => ({
  capturedCharts: [] as Array<{ testId?: string; option: Record<string, unknown> }>,
}));

vi.mock("@/shared/components/EChartPanel", () => ({
  EChartPanel: ({ testId, option }: { testId?: string; option: Record<string, unknown> }) => {
    capturedCharts.push({ testId, option });
    return <div data-testid={testId ?? "mock-echart"} />;
  },
}));

import { Providers } from "@/app/providers";
import { createInitialWorldState, WorldStore, worldStore } from "@/features/world";
import { ConsolePage } from "@/pages/console/ConsolePage";
import type { SimEvent } from "@/shared/api/generated/sim-event.v1";

import {
  buildChargerGanttData,
  buildMultiVehicleSocOption,
  buildQueueCurveData,
  buildVehicleGanttData,
} from "./ganttData";
import { YardCanvas2D } from "./YardCanvas2D";

const SAMPLE_EVENTS: SimEvent[] = [
  {
    seq: 1,
    t: 0,
    type: "vehicle.idle",
    entity: "V01",
    payload: { vehicle_id: "V01", node_id: "N00", since_min: 0, soc_pct: 80 },
  },
  {
    seq: 2,
    t: 5,
    type: "vehicle.departed",
    entity: "V01",
    payload: {
      vehicle_id: "V01",
      from_node: "N00",
      to_node: "N05",
      path: ["N00", "N02", "N05"],
      purpose: "loaded",
      depart_min: 5,
      arrive_min: 15,
      soc_pct: 77,
    },
  },
  {
    seq: 3,
    t: 15,
    type: "vehicle.arrived",
    entity: "V01",
    payload: {
      vehicle_id: "V01",
      node_id: "N05",
      arrive_min: 15,
      soc_pct: 64,
      distance_km: 1.8,
      task_id: "T001",
    },
  },
  {
    seq: 4,
    t: 18,
    type: "charge.queued",
    entity: "V01",
    payload: { vehicle_id: "V01", charger_id: "C01", queued_at_min: 18, queue_position: 1 },
  },
  {
    seq: 5,
    t: 22,
    type: "charge.started",
    entity: "V01",
    payload: {
      vehicle_id: "V01",
      charger_id: "C01",
      start_min: 22,
      wait_min: 4,
      soc_before_pct: 64,
      planned_end_min: 35,
    },
  },
  {
    seq: 6,
    t: 32,
    type: "charge.ended",
    entity: "V01",
    payload: {
      vehicle_id: "V01",
      charger_id: "C01",
      start_min: 22,
      end_min: 32,
      energy_kwh: 38,
      soc_before_pct: 64,
      soc_after_pct: 85,
      wait_min: 4,
      reason: "target_reached",
    },
  },
  {
    seq: 7,
    t: 40,
    type: "charger.outage",
    entity: "C02",
    payload: { until_min: 60 },
  },
  {
    seq: 8,
    t: 45,
    type: "vehicle.delayed",
    entity: "V01",
    payload: { vehicle_id: "V01", delay_min: 10, until_min: 55, task_id: null, reason: "traffic" },
  },
];

describe("dispatch ganttData & ConsolePage", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    capturedCharts.length = 0;
    window.history.replaceState({}, "", "/");
  });

  it("derives vehicle Gantt, charger Gantt, queue step curve, and SOC curves identically from events", () => {
    const store = new WorldStore({ notifyIntervalMs: 0, playoutDelayS: 0 });
    store.reset("R-GANTT");
    store.ingestEvents(SAMPLE_EVENTS, { immediate: true });
    const world = store.getState();

    const vGantt = buildVehicleGanttData(SAMPLE_EVENTS, world, 480);
    expect(vGantt.vehicleIds).toEqual(["V01"]);
    expect(vGantt.bars.map((b) => [b.kind, b.startMin, b.endMin])).toEqual([
      ["loaded", 5, 15],
      ["charging", 22, 32],
      ["delayed", 45, 55],
    ]);

    const cGantt = buildChargerGanttData(SAMPLE_EVENTS, world, 480);
    expect(cGantt.chargerIds).toEqual(["C01", "C02"]);
    expect(cGantt.bars.map((b) => [b.chargerId, b.kind, b.startMin, b.endMin])).toEqual([
      ["C01", "charging", 22, 32],
      ["C02", "outage", 40, 60],
    ]);

    const qCurve = buildQueueCurveData(SAMPLE_EVENTS, 480);
    expect(qCurve.points).toEqual([
      [0, 0],
      [18, 1],
      [22, 0],
      [480, 0],
    ]);

    // Also verify wait_min fallback when explicit charge.queued events are absent.
    const noQueued = SAMPLE_EVENTS.filter((e) => e.type !== "charge.queued");
    const qFallback = buildQueueCurveData(noQueued, 480);
    expect(qFallback.points).toEqual([
      [0, 0],
      [18, 1],
      [22, 0],
      [480, 0],
    ]);

    const soc = buildMultiVehicleSocOption(SAMPLE_EVENTS, world, 480);
    expect(soc.vehicleIds).toEqual(["V01"]);

    // Verify custom Gantt renderItem callback returns rect geometry cleanly.
    const renderItem = (
      vGantt.option.series as Array<{ renderItem: (p: unknown, a: unknown) => { type: string } }>
    )[0]!.renderItem;
    const shape = renderItem(
      {},
      {
        value: (idx: number) => [0, 5, 15][idx] ?? 0,
        coord: ([x, y]: [number, number]) => [x, y * 24],
        style: () => ({ fill: "#2563EB" }),
      },
    );
    expect(shape.type).toBe("rect");

    // Exercise tooltip formatter branch and additional event purposes
    const tip = (
      vGantt.option.tooltip as { formatter?: (p: { name: string; value: number[] }) => string }
    ).formatter?.({ name: "载货", value: [0, 5, 15] });
    expect(tip).toContain("5.0m → 15.0m");

    const extraEvents: SimEvent[] = [
      {
        seq: 10,
        t: 60,
        type: "vehicle.departed",
        entity: "V01",
        payload: {
          vehicle_id: "V01",
          from_node: "N05",
          to_node: "N00",
          path: ["N05", "N00"],
          purpose: "empty",
          depart_min: 60,
          arrive_min: 68,
          soc_pct: 85,
        },
      },
      {
        seq: 11,
        t: 68,
        type: "vehicle.arrived",
        entity: "V01",
        payload: {
          vehicle_id: "V01",
          node_id: "N00",
          arrive_min: 68,
          soc_pct: 82,
          distance_km: 0.65,
          task_id: null,
        },
      },
      {
        seq: 12,
        t: 70,
        type: "vehicle.departed",
        entity: "V01",
        payload: {
          vehicle_id: "V01",
          from_node: "N00",
          to_node: "N06",
          path: ["N00", "N06"],
          purpose: "to_charger",
          depart_min: 70,
          arrive_min: 78,
          soc_pct: 80,
        },
      },
      {
        seq: 13,
        t: 80,
        type: "charge.ended",
        entity: "V02",
        payload: {
          vehicle_id: "V02",
          charger_id: "C03",
          start_min: 72,
          end_min: 80,
          energy_kwh: 20,
          soc_before_pct: 50,
          soc_after_pct: 65,
          wait_min: 0,
          reason: "need_covered",
        },
      },
    ];
    const extraGantt = buildVehicleGanttData(extraEvents, world, 480);
    expect(extraGantt.bars.map((b) => b.kind).sort()).toEqual(["charging", "empty", "to_charger"]);

    // Empty vehicle fallback when state has vehicle but no trajectory events yet
    const baseWorld = createInitialWorldState();
    const initWorld = {
      ...baseWorld,
      vehicles: {
        V02: {
          vehicleId: "V02",
          nodeId: "N01",
          activity: "idle" as const,
          currentTaskId: null,
          targetNode: null,
          path: null,
          moveT0: null,
          moveT1: null,
          movePurpose: null,
          socPct: 75,
          departSocPct: null,
          freeFromMin: 0,
          qualityStatus: "valid" as const,
          socAlert: "ok" as const,
          chargerId: null,
          delayedUntilMin: null,
          chargingPlannedEndMin: null,
          updatedSeq: 0,
          batteryCapacityKwh: 200,
        },
      },
    };
    const fallbackSoc = buildMultiVehicleSocOption([], initWorld, 480);
    expect(fallbackSoc.vehicleIds).toEqual(["V02"]);

    // Open moves/sessions (no arrival/end yet) + charge.cancelled
    const openEvents: SimEvent[] = [
      SAMPLE_EVENTS[1]!,
      SAMPLE_EVENTS[3]!,
      SAMPLE_EVENTS[4]!,
      {
        seq: 9,
        t: 25,
        type: "charge.cancelled",
        entity: "V02",
        payload: {
          vehicle_id: "V02",
          charger_id: "C01",
          cancelled_at_min: 25,
          reservation_start_min: 20,
          reason: "preempted",
        },
      },
    ];
    const openV = buildVehicleGanttData(openEvents, world, 480);
    expect(openV.bars.some((b) => b.kind === "charging")).toBe(true);
    const openC = buildChargerGanttData(openEvents, world, 480);
    expect(openC.bars.some((b) => b.label.includes("进行中"))).toBe(true);
    const cRender = (
      openC.option.series as Array<{ renderItem: (p: unknown, a: unknown) => { type: string } }>
    )[0]!.renderItem;
    expect(
      cRender(
        { coordSys: { x: 0, y: 0, width: 600, height: 100 } },
        {
          value: (idx: number) => [0, 22, 35][idx] ?? 0,
          coord: ([x, y]: [number, number]) => [x, y * 24],
          size: () => [10, 24],
          style: () => ({ fill: "#0EA5E9" }),
        },
      ).type,
    ).toBe("rect");
    expect(buildQueueCurveData(openEvents, 480).points.length).toBeGreaterThanOrEqual(3);
  });

  it("renders YardCanvas2D across all vehicle and charger states without scenario prop", async () => {
    const { worldStore } = await import("@/features/world");
    const onSelect = vi.fn();
    worldStore.reset("R-2D");
    worldStore.ingestEvents(
      [
        {
          seq: 1,
          t: 0,
          type: "vehicle.idle",
          entity: "V01",
          payload: { vehicle_id: "V01", node_id: "N00", since_min: 0, soc_pct: 80 },
        },
        {
          seq: 2,
          t: 10,
          type: "vehicle.departed",
          entity: "V01",
          payload: {
            vehicle_id: "V01",
            from_node: "N00",
            to_node: "N05",
            path: ["N00", "N01", "N05"],
            purpose: "loaded",
            depart_min: 10,
            arrive_min: 16,
            soc_pct: 78,
          },
        },
        {
          seq: 3,
          t: 10,
          type: "vehicle.departed",
          entity: "V02",
          payload: {
            vehicle_id: "V02",
            from_node: "N02",
            to_node: "N06",
            path: ["N02", "N06"],
            purpose: "to_charger",
            depart_min: 10,
            arrive_min: 14,
            soc_pct: 60,
          },
        },
        {
          seq: 4,
          t: 11,
          type: "charge.started",
          entity: "V03",
          payload: {
            vehicle_id: "V03",
            charger_id: "C01",
            start_min: 11,
            wait_min: 0,
            soc_before_pct: 45,
            planned_end_min: 25,
          },
        },
        {
          seq: 5,
          t: 11,
          type: "quality.quarantined",
          entity: "V04",
          payload: {
            case_id: "Q1",
            entity_type: "vehicle",
            entity_id: "V04",
            fault_type: "soc_outlier",
            handling: "quarantine",
            field_name: "soc_pct",
            injected_value: "-5",
          },
        },
        {
          seq: 6,
          t: 11,
          type: "vehicle.delayed",
          entity: "V05",
          payload: {
            vehicle_id: "V05",
            delay_min: 15,
            until_min: 26,
            reason: "traffic",
            task_id: null,
          },
        },
        {
          seq: 7,
          t: 12,
          type: "charger.outage",
          entity: "C02",
          payload: { until_min: 40 },
        },
      ],
      { immediate: true },
    );

    render(<YardCanvas2D scenario={null} selectedVehicleId="V01" onSelectVehicle={onSelect} />);
    const svg = screen.getByRole("img", { name: "港区二维路网态势图" });
    const circles = svg.querySelectorAll("circle");
    expect(circles.length).toBeGreaterThanOrEqual(5);
    fireEvent.click(circles[circles.length - 1]!);
    expect(onSelect).toHaveBeenCalled();
  });

  it("drives ConsolePage run creation, advance/cancel/retry actions, 2D/3D toggle, decisions, and Gantt tabs", async () => {
    const failedRun = {
      run_id: "R-CON-1",
      scenario_id: "S001",
      load_regime: "normal",
      policy: "rolling_heuristic",
      policy_version: "1.0.0",
      config_version_id: null,
      seed: 42,
      status: "running",
      outcome: null,
      sim_time_min: 60,
      shift_length_min: 480,
      last_event_seq: 8,
      running: true,
      revision: 3,
      job: { job_id: "J-FAIL-1", op: "run.advance", status: "failed" },
      worker: { state: "idle", pid: 222, heartbeat_ms: 5 },
    };

    const requests: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const raw =
          typeof input === "string"
            ? input
            : input instanceof Request
              ? input.url
              : input.toString();
        const url = new URL(raw, "http://localhost");
        requests.push(
          `${init?.method ?? (input instanceof Request ? input.method : "GET")} ${url.pathname}`,
        );

        if (url.pathname === "/api/v1/session") {
          return new Response(JSON.stringify({ role: "operator", csrf_token: "tok-1" }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url.pathname === "/api/v1/scenarios") {
          return new Response(
            JSON.stringify([
              {
                scenario_id: "S001",
                seed: 42,
                load_regime: "normal",
                shift_length_min: 480,
                release_profile: "uniform",
                generation_version: "1.0",
                task_count: 40,
                vehicle_count: 10,
                charger_count: 3,
                station_count: 3,
                disturbance_count: 0,
                quality_case_count: 0,
              },
            ]),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.pathname === "/api/v1/scenarios/S001") {
          return new Response(
            JSON.stringify({
              scenario_id: "S001",
              seed: 42,
              load_regime: "normal",
              shift_length_min: 480,
              release_profile: null,
              generation_version: "1.0",
              nodes: [
                {
                  node_id: "N00",
                  grid_row: 0,
                  grid_col: 0,
                  x_km: 0,
                  y_km: 0,
                  zone_type: "transfer",
                },
                { node_id: "N05", grid_row: 1, grid_col: 2, x_km: 2, y_km: 1, zone_type: "yard" },
              ],
              edges: [
                {
                  edge_id: "E01",
                  from_node: "N00",
                  to_node: "N05",
                  distance_km: 2.2,
                  travel_min_empty: 5,
                  traffic_factor: 1,
                  direction: "bidirectional",
                },
              ],
              travel_matrix: [],
              tasks: [],
              vehicles: [],
              stations: [],
              chargers: [
                {
                  charger_id: "C01",
                  station_id: "ST01",
                  node_id: "N00",
                  power_kw: 120,
                  available_from_min: 0,
                  available_to_min: 480,
                },
              ],
              tariff: [],
              disturbances: [],
              quality_cases: [],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.pathname === "/api/v1/capabilities") {
          return new Response(
            JSON.stringify({
              policies: [
                { name: "fcfs_baseline", version: "1.0" },
                { name: "rolling_heuristic", version: "1.0" },
                { name: "joint_rolling", version: "1.0" },
                { name: "cpsat_rolling", version: "1.0" },
                { name: "rl_policy", version: "1.0" },
              ],
              state_format: "v1",
              max_unacknowledged: 100,
              limits: { max_vehicles: 32, max_tasks: 200, max_nodes: 64 },
              code_fingerprint: "abc",
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (
          url.pathname === "/api/v1/runs" &&
          (init?.method ?? (input instanceof Request ? input.method : "GET")) === "GET"
        ) {
          return new Response(
            JSON.stringify([
              failedRun,
              { ...failedRun, run_id: "R-CON-2", status: "finished", sim_time_min: 480, job: null },
            ]),
            {
              status: 200,
              headers: { "Content-Type": "application/json" },
            },
          );
        }
        if (
          url.pathname === "/api/v1/runs" ||
          url.pathname.endsWith("/advance") ||
          url.pathname.endsWith("/snapshot") ||
          url.pathname.endsWith("/retry")
        ) {
          return new Response(JSON.stringify({ run_id: "R-CON-1", job_id: "J-NEW-1" }), {
            status: 202,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url.pathname.startsWith("/api/v1/jobs/")) {
          return new Response(
            JSON.stringify({ job_id: "J-NEW-1", run_id: "R-CON-1", status: "completed" }),
            {
              status: 200,
              headers: { "Content-Type": "application/json" },
            },
          );
        }
        if (url.pathname.endsWith("/commands")) {
          return new Response(
            JSON.stringify({
              command_id: "CMD-1",
              run_id: "R-CON-1",
              actor: "operator",
              expected_revision: 3,
              action: "run.cancel",
              args: {},
              status: "queued",
              revision: null,
              error: null,
              created_at: "2026-12-15T00:00:00Z",
              updated_at: "2026-12-15T00:00:00Z",
            }),
            { status: 201, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.pathname.startsWith("/api/v1/commands/")) {
          return new Response(
            JSON.stringify({
              command_id: "CMD-1",
              run_id: "R-CON-1",
              actor: "operator",
              expected_revision: 3,
              action: "disturbance.inject",
              args: {},
              status: "acknowledged",
              revision: 4,
              error: null,
              created_at: "2026-12-15T00:00:00Z",
              updated_at: "2026-12-15T00:00:01Z",
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.pathname.endsWith("/kpi")) {
          return new Response(
            JSON.stringify({
              run_id: "R-CON-1",
              scenario_id: "S001",
              status: "running",
              sim_time_min: 60,
              source: "live_events",
              summary: {
                run_id: "R-CON-1",
                scenario_id: "S001",
                load_regime: "normal",
                policy: "rolling_heuristic",
                seed: 42,
                task_count: 40,
                completed_tasks: 5,
                completion_rate_pct: 12.5,
                on_time_tasks: 5,
                on_time_completion_rate_pct: 12.5,
                mean_tardiness_min: 0,
                p90_tardiness_min: 0,
                charging_sessions: 1,
                mean_charge_wait_min_per_session: 4,
                total_charge_queue_min: 4,
                total_energy_used_kwh: 60,
                energy_per_completed_task_kwh: 12,
                total_charge_delivered_kwh: 38,
                reserve_violations: 0,
                unassigned_tasks: 0,
                energy_cost: 30,
                peak_charge_power_kw: 120,
                vehicle_utilization_pct: 40,
                replan_latency_ms: { p50: 10, p95: 15, max: 20 },
                quality_handling_rate_pct: 100,
              },
              task_results: [],
              baseline: null,
              event_refs: {
                on_time_tasks: [
                  {
                    seq: 6,
                    t: 32,
                    type: "task.completed",
                    entity: "T001",
                    detail: "Task T001 done (tardiness 0.0m, 12.00 kWh)",
                  },
                ],
                completed_tasks: [
                  {
                    seq: 6,
                    t: 32,
                    type: "task.completed",
                    entity: "T001",
                    detail: "Task T001 done (tardiness 0.0m, 12.00 kWh)",
                  },
                ],
              },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.pathname.endsWith("/decisions")) {
          return new Response(
            JSON.stringify({
              run_id: "R-CON-1",
              total: 1,
              offset: 0,
              limit: 100,
              items: [
                {
                  run_id: "R-CON-1",
                  decision_seq: 1,
                  plan_id: "R-CON-1:P1",
                  sim_time_min: 5,
                  trigger: "task.released",
                  action_type: "assign",
                  task_id: "T001",
                  vehicle_id: "V01",
                  charger_id: null,
                  rationale: "Nearest vehicle V01 finishes earliest",
                  candidates: [{ outcome: "rejected", score: 25, action: { vehicle_id: "V02" } }],
                  objective_value: 12.5,
                  compute_ms: 8.2,
                  inputs_hash: "a".repeat(64),
                },
              ],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.pathname.endsWith("/plans")) {
          return new Response(
            JSON.stringify({
              run_id: "R-CON-1",
              run_revision: 3,
              run_status: "running",
              items: [
                {
                  plan_id: "R-CON-1:P1",
                  run_id: "R-CON-1",
                  plan_version: 1,
                  base_revision: 3,
                  policy_id: "rolling_heuristic",
                  status: "proposed",
                  objective_value: 12.5,
                  kpi_predicted: null,
                  decisions: [],
                },
              ],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.pathname.endsWith("/decision")) {
          return new Response(
            JSON.stringify({
              action_id: "UA-CON-1",
              plan_id: "R-CON-1:P1",
              run_id: "R-CON-1",
              action: "approve",
              plan_status: "approved",
              revision: 4,
              actor: "operator",
              reason: "ok",
              diff: null,
              created_at: "2026-12-15T00:00:00Z",
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.pathname.endsWith("/audit")) {
          return new Response(
            JSON.stringify({
              run_id: "R-CON-1",
              commands: [],
              user_actions: [],
              observation_receipts: [],
              jobs: [],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.pathname.endsWith("/events")) {
          return new Response(
            JSON.stringify({
              run_id: "R-CON-1",
              after_seq: 0,
              last_seq: SAMPLE_EVENTS.length,
              events: SAMPLE_EVENTS,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response(JSON.stringify({ error: { code: "not_found", message: "none" } }), {
          status: 404,
          headers: { "Content-Type": "application/json" },
        });
      }),
    );

    render(
      <Providers>
        <MemoryRouter>
          <ConsolePage />
        </MemoryRouter>
      </Providers>,
    );

    await waitFor(
      () =>
        expect(screen.getByTestId("decision-rationale-panel").textContent).toContain(
          "Nearest vehicle V01",
        ),
      { timeout: 4000 },
    );
    await waitFor(() => expect(worldStore.state.vehicles.V01).toBeDefined());

    // Exercise config version input
    fireEvent.change(screen.getByPlaceholderText("配置版本(可选)"), {
      target: { value: "CFG-V1" },
    });

    // Switch 3D -> 2D topology view and click a vehicle circle
    const mode2dInput = screen.getByText("2D 态势图").closest("label")!.querySelector("input")!;
    fireEvent.click(mode2dInput);
    await waitFor(() => expect(screen.getByTestId("yard-canvas-2d")).toBeDefined());
    const yardCircles = screen.getByTestId("yard-canvas-2d").querySelectorAll("circle");
    if (yardCircles.length > 0) {
      fireEvent.click(yardCircles[yardCircles.length - 1]!);
    }

    // Click KPI card to expand trace panel and exercise ConsolePage onJumpToEvent
    fireEvent.click(screen.getByTestId("kpi-card-completed"));
    await waitFor(() => expect(screen.getByTestId("kpi-trace-panel")).toBeDefined());
    fireEvent.click(screen.getByRole("button", { name: "32.0m" }));
    fireEvent.click(screen.getByRole("button", { name: "收起溯源" }));

    // Expand decision row to inspect excluded candidates & inputs_hash
    const expandBtn = document.querySelector(".ant-table-row-expand-icon");
    if (expandBtn) {
      fireEvent.click(expandBtn);
      await waitFor(() =>
        expect(screen.getByTestId("decision-rationale-panel").textContent).toContain("inputs_hash"),
      );
    }

    // Filter decision rationale (matching and non-matching)
    const filterInput = screen.getByPlaceholderText("筛选车号/任务/理由...");
    fireEvent.change(filterInput, { target: { value: "V01" } });
    fireEvent.change(filterInput, { target: { value: "NO_MATCH_XYZ" } });
    fireEvent.change(filterInput, { target: { value: "" } });

    // Switch resource Gantt tabs cleanly
    fireEvent.click(screen.getByText(/充电桩占用甘特图/));
    await waitFor(() => expect(screen.getByTestId("charger-gantt-chart")).toBeDefined());
    fireEvent.click(screen.getByText("充电队列长度曲线"));
    await waitFor(() => expect(screen.getByTestId("charge-queue-chart")).toBeDefined());
    fireEvent.click(screen.getByText(/多车 SOC 轨迹对比/));
    await waitFor(() => expect(screen.getByTestId("multi-vehicle-soc-chart")).toBeDefined());

    // Click Retry Failed Job first while actionBusy=false, then sequentially trigger other run actions.
    fireEvent.click(screen.getByRole("button", { name: /重试失败作业/ }));
    await waitFor(() =>
      expect(requests.some((r) => r.includes("POST /api/v1/jobs/J-FAIL-1/retry"))).toBe(true),
    );
    await waitFor(() =>
      expect((screen.getByTestId("create-run-btn") as HTMLButtonElement).disabled).toBe(false),
    );

    fireEvent.click(screen.getByTestId("create-run-btn"));
    await waitFor(() => expect(requests.some((r) => r.includes("POST /api/v1/runs"))).toBe(true));
    await waitFor(() => expect(worldStore.state.vehicles.V01).toBeDefined(), { timeout: 3000 });
    await waitFor(() =>
      expect((screen.getByTestId("advance-full-btn") as HTMLButtonElement).disabled).toBe(false),
    );

    fireEvent.click(screen.getByTestId("advance-full-btn"));
    await waitFor(() => expect(requests.some((r) => r.includes("/advance"))).toBe(true));
    await waitFor(() =>
      expect((screen.getByRole("button", { name: /单步决策/ }) as HTMLButtonElement).disabled).toBe(
        false,
      ),
    );

    fireEvent.click(screen.getByRole("button", { name: /单步决策/ }));
    await waitFor(() =>
      expect(
        (screen.getByRole("button", { name: /推进 \+60m/ }) as HTMLButtonElement).disabled,
      ).toBe(false),
    );
    fireEvent.click(screen.getByRole("button", { name: /推进 \+60m/ }));
    await waitFor(() =>
      expect((screen.getByRole("button", { name: /生成快照/ }) as HTMLButtonElement).disabled).toBe(
        false,
      ),
    );
    fireEvent.click(screen.getByRole("button", { name: /生成快照/ }));
    await waitFor(() => expect(requests.some((r) => r.includes("/snapshot"))).toBe(true));
    await waitFor(() =>
      expect((screen.getByRole("button", { name: /取消运行/ }) as HTMLButtonElement).disabled).toBe(
        false,
      ),
    );

    fireEvent.click(screen.getByRole("button", { name: /取消运行/ }));
    await waitFor(() => expect(requests.some((r) => r.includes("/commands"))).toBe(true));
    fireEvent.click(screen.getByTestId("submit-command-btn"));
    await waitFor(() => expect(screen.getByTestId("action-receipt-bar")).toBeDefined());
    fireEvent.click(screen.getByTestId("approve-plan-btn-R-CON-1:P1"));
    await waitFor(() => expect(screen.getByLabelText("审批原因")).toBeDefined());
    fireEvent.click(screen.getByRole("button", { name: /提\s*交\s*审\s*批/ }));
    await waitFor(() => expect(requests.some((r) => r.includes("/decision"))).toBe(true));
    fireEvent.click(screen.getByRole("button", { name: "刷新控制台" }));
    await waitFor(() => expect(requests.some((r) => r.includes("GET /api/v1/runs"))).toBe(true));

    // Switch to another run from selector dropdown cleanly
    const runCombo = screen
      .getByTestId("console-run-select")
      .querySelector("input[role='combobox']")!;
    fireEvent.mouseDown(runCombo);
    const runOpts = await screen.findAllByText(/R-CON-2 · S001/);
    fireEvent.click(runOpts[runOpts.length - 1]!);
  }, 15_000);

  it("surfaces action error alert cleanly when creating a run fails", async () => {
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
        if (url.pathname === "/api/v1/scenarios") {
          return new Response("[]", {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url.pathname === "/api/v1/runs") {
          return new Response(
            JSON.stringify({
              error: {
                code: "conflict",
                message: "Run quota exceeded",
                request_id: "req-quota-1",
              },
            }),
            { status: 409, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } });
      }),
    );

    render(
      <Providers>
        <MemoryRouter>
          <ConsolePage />
        </MemoryRouter>
      </Providers>,
    );
    fireEvent.click(screen.getByTestId("create-run-btn"));
    await waitFor(() => expect(screen.getByText("操作失败")).toBeDefined());
    expect(screen.getByText("Run quota exceeded")).toBeDefined();
    const closeIcon = document.querySelector(".ant-alert-close-icon");
    if (closeIcon) {
      fireEvent.click(closeIcon);
    }
  });
});
