import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useEffect } from "react";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/features/scene3d/PortSceneCanvas", () => ({
  default: function MockCanvas({
    onReady,
    onSelectVehicle,
  }: {
    onReady?: () => void;
    onSelectVehicle?: (id: string | null) => void;
  }) {
    useEffect(() => {
      onReady?.();
    }, [onReady]);
    return (
      <div data-testid="mock-replay-canvas">
        <button type="button" onClick={() => onSelectVehicle?.("V01")}>
          select-V01
        </button>
      </div>
    );
  },
}));

const { lastChartOptions } = vi.hoisted(() => ({
  lastChartOptions: [] as Array<Record<string, unknown>>,
}));

vi.mock("@/shared/components/EChartPanel", () => ({
  EChartPanel: ({ testId, option }: { testId?: string; option: Record<string, unknown> }) => {
    lastChartOptions.push(option);
    return <div data-testid={testId ?? "mock-echart"} />;
  },
}));

import { Providers } from "@/app/providers";
import { worldStore } from "@/features/world";
import { ReplayPage } from "@/pages/replay/ReplayPage";
import { forgetSession } from "@/shared/api/client";

const RUN_FINISHED = {
  run_id: "R-REPLAY-1",
  scenario_id: "S001",
  load_regime: "normal",
  policy: "rolling_heuristic",
  policy_version: "1.0.0",
  config_version_id: null,
  seed: 42,
  status: "finished",
  outcome: "completed",
  sim_time_min: 120,
  shift_length_min: 480,
  last_event_seq: 9,
  running: false,
  revision: 0,
  job: null,
  worker: { state: "stopped", pid: null, heartbeat_ms: null },
};

const RUN_LIVE = {
  ...RUN_FINISHED,
  run_id: "R-LIVE-2",
  status: "running",
  outcome: null,
  running: true,
};

const EVENTS_FIXTURE = [
  {
    seq: 1,
    t: 0,
    type: "vehicle.idle",
    entity: "V01",
    payload: { vehicle_id: "V01", node_id: "N00", since_min: 0, soc_pct: 82 },
  },
  {
    seq: 2,
    t: 10,
    type: "task.released",
    entity: "T001",
    payload: {
      task_id: "T001",
      vehicle_id: null,
      origin_node: "N00",
      destination_node: "N05",
      release_min: 10,
      deadline_min: 45,
      priority: 1,
    },
  },
  {
    seq: 3,
    t: 11,
    type: "task.assigned",
    entity: "T001",
    payload: {
      task_id: "T001",
      vehicle_id: "V01",
      plan_id: "P1",
      plan_version: 1,
      planned_start_min: 12,
      planned_finish_min: 22,
    },
  },
  {
    seq: 4,
    t: 12,
    type: "vehicle.departed",
    entity: "V01",
    payload: {
      vehicle_id: "V01",
      from_node: "N00",
      to_node: "N05",
      path: ["N00", "N02", "N05"],
      purpose: "loaded",
      depart_min: 12,
      arrive_min: 20,
      soc_pct: 78,
    },
  },
  {
    seq: 5,
    t: 20,
    type: "vehicle.arrived",
    entity: "V01",
    payload: {
      vehicle_id: "V01",
      node_id: "N05",
      arrive_min: 20,
      soc_pct: 64,
      distance_km: 1.5,
      task_id: "T001",
    },
  },
  {
    seq: 6,
    t: 22,
    type: "task.completed",
    entity: "T001",
    payload: {
      task_id: "T001",
      vehicle_id: "V01",
      start_min: 12,
      finish_min: 22,
      tardiness_min: 0,
      on_time: true,
      energy_kwh: 12.4,
    },
  },
  {
    seq: 7,
    t: 25,
    type: "charge.started",
    entity: "V01",
    payload: {
      vehicle_id: "V01",
      charger_id: "C01",
      start_min: 25,
      wait_min: 0,
      soc_before_pct: 55,
      planned_end_min: 40,
    },
  },
  {
    seq: 8,
    t: 40,
    type: "charge.ended",
    entity: "V01",
    payload: {
      vehicle_id: "V01",
      charger_id: "C01",
      start_min: 25,
      end_min: 40,
      energy_kwh: 50,
      soc_before_pct: 55,
      soc_after_pct: 73,
      wait_min: 0,
      reason: "target_reached",
    },
  },
  {
    seq: 9,
    t: 42,
    type: "disturbance.injected",
    entity: "D1",
    payload: {
      disturbance_id: "D1",
      event_type: "charger_outage",
      target_id: "C01",
      start_min: 42,
      duration_min: 15,
      magnitude: 1,
      unit: "charger_count",
      apply_at_min: 42,
    },
  },
  {
    seq: 10,
    t: 43,
    type: "plan.proposed",
    entity: "P1",
    payload: {
      plan_id: "P1",
      plan_version: 2,
      base_revision: 0,
      policy: "rolling_heuristic",
      trigger: "periodic",
      assignments: 1,
      charging_sessions: 1,
      kpi_delta: {},
    },
  },
  {
    seq: 11,
    t: 44,
    type: "run.started",
    entity: "R-LIVE-2",
    payload: { run_id: "R-LIVE-2", sim_time_min: 0, speed: 1, policy: "rolling_heuristic" },
  },
];

describe("ReplayPage", () => {
  afterEach(() => {
    forgetSession();
    worldStore.reset();
    vi.unstubAllGlobals();
  });

  it("loads runs, scrubs timeline, filters ledger, and renders vehicle/charger/task charts", async () => {
    lastChartOptions.length = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const rawUrl =
          typeof input === "string"
            ? input
            : input instanceof Request
              ? input.url
              : input.toString();
        const url = new URL(rawUrl, "http://localhost");
        if (url.pathname === "/api/v1/runs") {
          return new Response(JSON.stringify([RUN_LIVE, RUN_FINISHED]), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url.pathname.endsWith("/snapshots")) {
          return new Response(JSON.stringify({ error: { code: "not_found", message: "none" } }), {
            status: 404,
            headers: { "Content-Type": "application/json" },
          });
        }
        return new Response(
          JSON.stringify({
            run_id: url.pathname.split("/")[4],
            after_seq: 0,
            last_seq: EVENTS_FIXTURE.length,
            events: EVENTS_FIXTURE,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }),
    );

    render(
      <Providers>
        <ReplayPage />
      </Providers>,
    );

    await waitFor(() =>
      expect(screen.getByTestId("seek-latency-tag").textContent).toContain("跳转耗时"),
    );

    // Scrub timeline to t=45 and commit
    const scrubber = screen.getByTestId("replay-scrubber") as HTMLInputElement;
    fireEvent.change(scrubber, { target: { value: "45" } });
    fireEvent.pointerUp(scrubber);

    await waitFor(() =>
      expect(screen.getByTestId("replay-clock-readout").textContent).toContain("45.0m"),
    );

    // Switch playback speed to 60x, toggle play/pause, refresh runs
    fireEvent.click(screen.getByRole("button", { name: "60x" }));
    fireEvent.click(screen.getByRole("button", { name: /播放/ }));
    expect(worldStore.clock.speed).toBe(60);
    fireEvent.click(await screen.findByRole("button", { name: /暂停/ }));
    fireEvent.click(screen.getByRole("button", { name: "刷新运行列表" }));

    // Filter ledger: uncheck cutoff, switch family select, search by entity & keyword
    fireEvent.click(screen.getByRole("checkbox", { name: "仅截止当前时刻" }));
    const familyCombo = screen.getByRole("combobox", { name: "事件类型筛选" });
    fireEvent.mouseDown(familyCombo);
    fireEvent.click(await screen.findByText("充电 (charge.*)"));
    expect(screen.getByTestId("event-ledger-card").textContent).toContain("匹配 2 / 总计 11 条");
    fireEvent.mouseDown(familyCombo);
    const allOpts = await screen.findAllByText("全部事件");
    fireEvent.click(allOpts[allOpts.length - 1]!);
    fireEvent.change(screen.getByPlaceholderText("实体 ID（如 V01）"), {
      target: { value: "C01" },
    });
    expect(screen.getByTestId("event-ledger-card").textContent).toContain("匹配 3 / 总计 11 条");
    fireEvent.change(screen.getByPlaceholderText("实体 ID（如 V01）"), {
      target: { value: "" },
    });
    fireEvent.change(screen.getByPlaceholderText("搜索事件详情关键词"), {
      target: { value: "12.4" },
    });
    expect(screen.getByTestId("event-ledger-card").textContent).toContain("匹配 1 / 总计 11 条");
    fireEvent.change(screen.getByPlaceholderText("搜索事件详情关键词"), {
      target: { value: "" },
    });

    // Open vehicle inspector via quick vehicle pill and charger inspector via quick charger pill at t=45
    fireEvent.click(screen.getAllByRole("button", { name: "V01" })[0]!);
    await waitFor(() => expect(screen.getByTestId("vehicle-soc-chart")).toBeDefined());
    fireEvent.click(document.querySelector(".ant-drawer-close")!);

    fireEvent.click(screen.getAllByRole("button", { name: "C01" })[0]!);
    await waitFor(() => expect(screen.getByTestId("charger-timeline-chart")).toBeDefined());
    fireEvent.click(document.querySelector(".ant-drawer-close")!);

    // Click truck from 3D canvas to open inspector drawer for V01
    fireEvent.click(screen.getByRole("button", { name: "select-V01" }));
    await waitFor(() => expect(screen.getByTestId("entity-inspector-drawer")).toBeDefined());
    expect(screen.getByTestId("vehicle-soc-chart")).toBeDefined();

    // Switch to Chargers tab via Segmented radio input and invoke ECharts custom renderItem callback
    const chargerTabInput = screen
      .getByText(/^充电桩 \(\d+\)$/)
      .closest("label")!
      .querySelector("input")!;
    fireEvent.click(chargerTabInput);
    await waitFor(() => expect(screen.getByTestId("charger-timeline-chart")).toBeDefined());
    // Also exercise drawer session seek timestamp button (25.0m)
    const drawerEl = screen.getByTestId("entity-inspector-drawer");
    const sessionSeekBtn = within(drawerEl).queryAllByRole("button", { name: "25.0m" })[0];
    if (sessionSeekBtn) {
      fireEvent.click(sessionSeekBtn);
    }
    const chargerOpt = lastChartOptions.find(
      (opt) =>
        Array.isArray(opt.series) &&
        (opt.series[0] as Record<string, unknown>)?.name === "充电与停运时段",
    );
    const renderItem = (
      chargerOpt?.series as Array<{
        renderItem?: (p: unknown, api: unknown) => unknown;
      }>
    )?.[0]?.renderItem;
    expect(renderItem).toBeTypeOf("function");
    const rect = renderItem?.(
      { coordSys: { x: 0, y: 0, width: 300, height: 100 } },
      {
        value: (idx: number) => [0, 25, 40][idx] ?? 0,
        coord: ([x, y]: [number, number]) => [x, y * 20],
        size: () => [10, 20],
        style: () => ({ fill: "#0EA5E9" }),
      },
    ) as { type: string };
    expect(rect.type).toBe("rect");

    // Switch to Task tab via Segmented radio input cleanly
    const taskTabInput = screen
      .getByText(/^任务 \(\d+\)$/)
      .closest("label")!
      .querySelector("input")!;
    fireEvent.click(taskTabInput);
    await waitFor(() =>
      expect(screen.getByTestId("entity-inspector-drawer").textContent).toContain("N00 → N05"),
    );

    // Close drawer, inspect T001 via EventLedgerPanel entity link, close, click 10.0m, trigger LIVE
    const closeBtn = document.querySelector(".ant-drawer-close");
    expect(closeBtn).not.toBeNull();
    fireEvent.click(closeBtn!);
    fireEvent.click(
      within(screen.getByTestId("event-ledger-card")).getAllByRole("button", { name: "T001" })[0]!,
    );
    await waitFor(() =>
      expect(screen.getByTestId("entity-inspector-drawer").textContent).toContain("N00 → N05"),
    );
    fireEvent.click(document.querySelector(".ant-drawer-close")!);
    fireEvent.click(
      within(screen.getByTestId("event-ledger-card")).getByRole("button", { name: "10.0m" }),
    );
    await waitFor(() =>
      expect(screen.getByTestId("replay-clock-readout").textContent).toContain("10.0m"),
    );
    fireEvent.click(screen.getByRole("button", { name: /实时跟踪 \(LIVE\)/, hidden: true }));
    fireEvent.click(screen.getByRole("button", { name: /播放|暂停/, hidden: true }));
    fireEvent.click(screen.getByRole("button", { name: /实体检视抽屉/, hidden: true }));
    await waitFor(() => expect(screen.getByTestId("entity-inspector-drawer")).toBeDefined());
    // Switch to another run from selector dropdown
    const combo = screen.getByRole("combobox", { name: "运行选择", hidden: true });
    fireEvent.mouseDown(combo);
    const secondOpt = await screen.findByText(/R-REPLAY-1 · S001/);
    fireEvent.click(secondOpt);
    await waitFor(() => expect(worldStore.state.runId).toBe("R-REPLAY-1"));
  }, 30_000);

  it("displays alert when seeking fails and shows empty card when no runs exist", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const rawUrl =
          typeof input === "string"
            ? input
            : input instanceof Request
              ? input.url
              : input.toString();
        const url = new URL(rawUrl, "http://localhost");
        if (url.pathname === "/api/v1/runs") {
          return new Response(JSON.stringify([RUN_FINISHED]), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        return new Response(JSON.stringify({ error: { code: "boom", message: "seek failed" } }), {
          status: 500,
          headers: { "Content-Type": "application/json" },
        });
      }),
    );

    render(
      <Providers>
        <ReplayPage />
      </Providers>,
    );

    await waitFor(() => expect(screen.getByText("回放加载失败")).toBeDefined());
    const alertClose = document.querySelector(".ant-alert-close-icon");
    if (alertClose) {
      fireEvent.click(alertClose);
    }

    // Empty run list renders Empty prompt
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } }),
      ),
    );
    window.history.replaceState({}, "", "/replay?run_id=");
    render(
      <Providers>
        <ReplayPage />
      </Providers>,
    );
    await waitFor(() => expect(screen.getByText(/暂无模拟运行记录/)).toBeDefined());
  });

  it("seeks to query ?run_id=&t=&seq= even for the already-loaded run and restores snapshot SOC via scenario capacity", async () => {
    const origSearch = window.location.search;
    window.history.replaceState({}, "", "/replay?run_id=R-REPLAY-1&t=25.5&seq=7");
    worldStore.reset("R-REPLAY-1");
    worldStore.goLive();

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const rawUrl =
          typeof input === "string"
            ? input
            : input instanceof Request
              ? input.url
              : input.toString();
        const url = new URL(rawUrl, "http://localhost");
        if (url.pathname === "/api/v1/runs") {
          return new Response(JSON.stringify([RUN_FINISHED]), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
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
                  zone_type: "yard",
                },
              ],
              edges: [],
              travel_matrix: [],
              tasks: [],
              vehicles: [
                {
                  vehicle_id: "S001-V01",
                  initial_node: "N00",
                  initial_soc_pct: 80,
                  battery_capacity_kwh: 150,
                  reserve_soc_pct: 15,
                  charge_threshold_pct: 35,
                  charge_target_pct: 80,
                  empty_kwh_per_km: 2.2,
                },
              ],
              stations: [{ station_id: "S001-ST01", node_id: "N00", max_power_kw: 180 }],
              chargers: [
                {
                  charger_id: "S001-C01",
                  station_id: "S001-ST01",
                  node_id: "N00",
                  power_kw: 60,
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
        if (url.pathname.endsWith("/snapshots")) {
          return new Response(
            JSON.stringify({
              run_id: "R-REPLAY-1",
              snapshot_seq: 1,
              sim_time_min: 20,
              last_event_seq: 5,
              state: {
                world: {
                  vehicles: [
                    {
                      vehicle_id: "S001-V01",
                      stands: { node_id: "N00", soc_kwh: 120 },
                      when_free: { from_min: 20 },
                      activity: "idle",
                    },
                  ],
                  tasks: [],
                  chargers: [{ charger_id: "S001-C01", status: "available" }],
                },
              },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response(
          JSON.stringify({
            run_id: "R-REPLAY-1",
            after_seq: 5,
            last_seq: 7,
            events: EVENTS_FIXTURE.slice(5, 7),
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }),
    );

    render(
      <Providers>
        <ReplayPage />
      </Providers>,
    );

    await waitFor(() =>
      expect(screen.getByTestId("replay-clock-readout").textContent).toContain("25.5m"),
    );
    await waitFor(() => expect(worldStore.getState().vehicles["S001-V01"]?.socPct).toBe(80));
    window.history.replaceState({}, "", origSearch || "/");
  });

  it("keeps initial t=25.567 seek when scenario metadata returns before snapshot and fetches out-of-list run metadata", async () => {
    const origSearch = window.location.search;
    window.history.replaceState({}, "", "/replay?run_id=R-OLD-99&t=25.567&seq=7");
    worldStore.reset();

    let resolveSnap!: (res: Response) => void;
    const seekTimes: number[] = [];

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const rawUrl =
          typeof input === "string"
            ? input
            : input instanceof Request
              ? input.url
              : input.toString();
        const url = new URL(rawUrl, "http://localhost");
        // R-OLD-99 is NOT in the top-50 listRuns response!
        if (url.pathname === "/api/v1/runs") {
          return new Response(JSON.stringify([RUN_FINISHED]), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url.pathname === "/api/v1/runs/R-OLD-99") {
          return new Response(
            JSON.stringify({ ...RUN_FINISHED, run_id: "R-OLD-99", scenario_id: "S001" }),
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
                { node_id: "N00", grid_row: 0, grid_col: 0, x_km: 0, y_km: 0, zone_type: "yard" },
              ],
              edges: [],
              travel_matrix: [],
              tasks: [],
              vehicles: [
                {
                  vehicle_id: "S001-V01",
                  initial_node: "N00",
                  initial_soc_pct: 80,
                  battery_capacity_kwh: 150,
                  reserve_soc_pct: 15,
                  charge_threshold_pct: 35,
                  charge_target_pct: 80,
                  empty_kwh_per_km: 2.2,
                },
              ],
              stations: [{ station_id: "S001-ST01", node_id: "N00", max_power_kw: 180 }],
              chargers: [
                {
                  charger_id: "S001-C01",
                  station_id: "S001-ST01",
                  node_id: "N00",
                  power_kw: 60,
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
        if (url.pathname.endsWith("/snapshots")) {
          seekTimes.push(Number(url.searchParams.get("at_min") ?? "0"));
          return new Promise<Response>((resolve) => {
            resolveSnap = resolve;
          });
        }
        return new Response(
          JSON.stringify({
            run_id: "R-OLD-99",
            after_seq: 5,
            last_seq: 7,
            events: EVENTS_FIXTURE.slice(5, 7),
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }),
    );

    render(
      <Providers>
        <ReplayPage />
      </Providers>,
    );

    // Scenario & out-of-list run metadata return BEFORE snapshot resolves!
    await waitFor(() => expect(seekTimes.length).toBeGreaterThanOrEqual(1));
    resolveSnap(
      new Response(
        JSON.stringify({
          run_id: "R-OLD-99",
          snapshot_seq: 1,
          sim_time_min: 20,
          last_event_seq: 5,
          state: {
            world: {
              vehicles: [
                {
                  vehicle_id: "S001-V01",
                  stands: { node_id: "N00", soc_kwh: 120 },
                  when_free: { from_min: 20 },
                  activity: "idle",
                },
              ],
              tasks: [],
              chargers: [{ charger_id: "S001-C01", status: "available" }],
            },
          },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    // Clock MUST stay at 25.6m (never reset to 0m!) and SOC MUST be 80% (120/150)
    await waitFor(() =>
      expect(screen.getByTestId("replay-clock-readout").textContent).toContain("25.6m"),
    );
    expect(seekTimes.every((t) => t === 25.567)).toBe(true);
    await waitFor(() => expect(worldStore.getState().vehicles["S001-V01"]?.socPct).toBe(80));
    // Jump target banner is visible for R-OLD-99, and filtering it out exposes the "显示该事件" recovery button
    expect(screen.getByTestId("event-highlight-banner")).toBeDefined();
    fireEvent.change(screen.getByLabelText("关键词搜索"), { target: { value: "NO_SUCH_PAYLOAD" } });
    const showBtn = await screen.findByRole("button", { name: "显示该事件" });
    fireEvent.click(showBtn);
    expect(screen.getByTestId("event-highlight-banner").textContent).toContain("#7");

    // Clears jump highlight when manually switching to R-REPLAY-1
    const combo = screen.getByRole("combobox", { name: "运行选择" });
    fireEvent.mouseDown(combo);
    fireEvent.click((await screen.findAllByText(/R-REPLAY-1 · S001/)).at(-1)!);
    await waitFor(() => expect(screen.queryByTestId("event-highlight-banner")).toBeNull());
    window.history.replaceState({}, "", origSearch || "/");
  });

  it("surfaces unknown-SOC warning when scenario metadata fails and filters highlight banner cleanly", async () => {
    const origSearch = window.location.search;
    window.history.replaceState({}, "", "/replay?run_id=R-REPLAY-1&t=15&seq=5");
    worldStore.reset();

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const rawUrl =
          typeof input === "string"
            ? input
            : input instanceof Request
              ? input.url
              : input.toString();
        const url = new URL(rawUrl, "http://localhost");
        if (url.pathname === "/api/v1/runs") {
          return new Response(JSON.stringify([RUN_FINISHED]), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url.pathname.startsWith("/api/v1/scenarios/")) {
          return new Response(
            JSON.stringify({ error: { code: "internal", message: "scen down", request_id: "rs" } }),
            { status: 500, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.pathname.endsWith("/snapshots")) {
          return new Response(
            JSON.stringify({
              run_id: "R-REPLAY-1",
              snapshot_seq: 1,
              sim_time_min: 10,
              last_event_seq: 5,
              state: {
                world: {
                  vehicles: [
                    {
                      vehicle_id: "S001-V01",
                      stands: { node_id: "N00", soc_kwh: 120 },
                      when_free: { from_min: 10 },
                      activity: "idle",
                    },
                  ],
                  tasks: [],
                  chargers: [],
                },
              },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response(
          JSON.stringify({
            run_id: "R-REPLAY-1",
            after_seq: 5,
            last_seq: 6,
            events: [EVENTS_FIXTURE[0]],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }),
    );

    render(
      <Providers>
        <ReplayPage />
      </Providers>,
    );

    await waitFor(() => expect(screen.getByTestId("replay-scenario-error")).toBeDefined(), {
      timeout: 4000,
    });
    expect(screen.getByTestId("replay-unknown-soc-alert")).toBeDefined();
    fireEvent.click(screen.getAllByRole("button", { name: "S001-V01" })[0]!);
    await waitFor(() => expect(screen.getByTestId("drawer-soc-unknown")).toBeDefined());
    expect(screen.getByTestId("entity-inspector-drawer").textContent).not.toContain("50.0%");
    expect(screen.getByTestId("event-highlight-banner").textContent).toContain("历史快照");

    // Exercise scenario retry button & jump-to-event hidden-by-filter recovery
    const retryBtns = screen.getAllByRole("button", { name: /重\s*试/ });
    fireEvent.click(retryBtns[0]!);
    fireEvent.click(screen.getByRole("checkbox", { name: "仅截止当前时刻" }));
    fireEvent.change(screen.getByLabelText("关键词搜索"), { target: { value: "NOMATCH_XYZ" } });
    await waitFor(() => expect(screen.getByText(/当前筛选条件下暂无匹配事件/)).toBeDefined());
    window.history.replaceState({}, "", origSearch || "/");
  });

  it("re-seeks R1 on same-route query update after manual R2 selection, clears stale drawer entity, and cancels pending seek on unmount", async () => {
    worldStore.reset();
    worldStore.invalidatePendingSeeks();
    const seekLog: Array<{ runId: string; atMin: string }> = [];

    const RUN_R1 = { ...RUN_FINISHED, run_id: "R1", scenario_id: "S001" };
    const RUN_R2 = { ...RUN_FINISHED, run_id: "R2", scenario_id: "S001" };

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const rawUrl =
          typeof input === "string"
            ? input
            : input instanceof Request
              ? input.url
              : input.toString();
        const url = new URL(rawUrl, "http://localhost");
        if (url.pathname === "/api/v1/runs") {
          return new Response(JSON.stringify([RUN_R1, RUN_R2]), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url.pathname.startsWith("/api/v1/scenarios/")) {
          return new Response(
            JSON.stringify({
              scenario_id: "S001",
              load_regime: "normal",
              shift_length_min: 480,
              nodes: [],
              edges: [],
              chargers: [],
              vehicles: [{ vehicle_id: "R1-V01", battery_capacity_kwh: 150 }],
              tasks: [],
              tariff: [],
              disturbances: [],
              quality_cases: [],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.pathname.endsWith("/snapshots")) {
          const parts = url.pathname.split("/");
          const runId = parts[4]!;
          const atMin = url.searchParams.get("at_min") ?? "0";
          seekLog.push({ runId, atMin });
          return new Response(JSON.stringify({ error: { code: "not_found", message: "none" } }), {
            status: 404,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url.pathname.endsWith("/events")) {
          const runId = url.pathname.split("/")[4]!;
          return new Response(
            JSON.stringify({
              run_id: runId,
              after_seq: 0,
              last_seq: 2,
              events: [
                {
                  seq: 7,
                  t: 25.567,
                  type: "vehicle.idle",
                  entity: `${runId}-V01`,
                  payload: {
                    vehicle_id: `${runId}-V01`,
                    node_id: "N00",
                    since_min: 25.567,
                    soc_pct: 70,
                  },
                },
                {
                  seq: 17,
                  t: 49.1,
                  type: "vehicle.idle",
                  entity: `${runId}-V01`,
                  payload: {
                    vehicle_id: `${runId}-V01`,
                    node_id: "N00",
                    since_min: 49.1,
                    soc_pct: 64,
                  },
                },
              ],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } });
      }),
    );

    let navTo: ((to: string) => void) | null = null;
    function NavHelper() {
      const navigate = useNavigate();
      useEffect(() => {
        navTo = (to: string) => void navigate(to);
      }, [navigate]);
      return null;
    }

    const { unmount } = render(
      <Providers>
        <MemoryRouter initialEntries={["/replay?run_id=R1&t=25.567&seq=7"]}>
          <NavHelper />
          <Routes>
            <Route path="/replay" element={<ReplayPage />} />
          </Routes>
        </MemoryRouter>
      </Providers>,
    );

    // 1. Initial R1 exact jump succeeds
    await waitFor(() =>
      expect(screen.getByTestId("replay-clock-readout").textContent).toContain("25.6m"),
    );
    expect(worldStore.getState().runId).toBe("R1");
    expect(worldStore.getState().vehicles["R1-V01"]?.socPct).toBe(70);

    // Open inspector drawer on R1-V01
    fireEvent.click(screen.getAllByRole("button", { name: "R1-V01" })[0]!);
    await waitFor(() => expect(screen.getByTestId("entity-inspector-drawer")).toBeDefined());
    expect(screen.queryByTestId("drawer-soc-unknown")).toBeNull();

    // 2. Manually select R2 -> drawer closes & jump highlight clears
    const combo = screen.getByRole("combobox", { name: "运行选择" });
    fireEvent.mouseDown(combo);
    fireEvent.click((await screen.findAllByText(/R2 · S001/)).at(-1)!);
    await waitFor(() => expect(worldStore.getState().runId).toBe("R2"));
    expect(screen.getByTestId("entity-inspector-drawer").className).not.toContain(
      "ant-drawer-open",
    );

    // 3. Same-route URL navigation back to R1 with NEW t=49.1 & seq=17
    navTo!("/replay?run_id=R1&t=49.1&seq=17");
    await waitFor(() => expect(worldStore.getState().runId).toBe("R1"));
    await waitFor(() =>
      expect(screen.getByTestId("replay-clock-readout").textContent).toContain("49.1m"),
    );
    expect(worldStore.getState().vehicles["R1-V01"]?.socPct).toBe(64);
    expect(screen.getByTestId("replay-jump-tag").textContent).toContain("事件 #17");

    // 4. Unmount ReplayPage while a snapshot seek is pending -> late snapshot MUST NOT switch mode or restart replay timer
    worldStore.goLive();
    let releaseSnap: ((value: null) => void) | null = null;
    const pendingSeek = worldStore.seek("R1", 10, {
      readRunSnapshot: () =>
        new Promise((resolve) => {
          releaseSnap = resolve;
        }),
      readRunEvents: async () => ({ run_id: "R1", after_seq: 0, last_seq: 0, events: [] }),
    });
    unmount();
    releaseSnap!(null);
    const applied = await pendingSeek;
    expect(applied).toBe(false);
    expect(worldStore.mode).toBe("live");
    expect(seekLog.length).toBeGreaterThanOrEqual(3);
  });

  it("surfaces out-of-list run detail error alert with retry action", async () => {
    window.history.replaceState({}, "", "/replay?run_id=R-MISSING-99");
    let failDetail = true;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const rawUrl =
          typeof input === "string"
            ? input
            : input instanceof Request
              ? input.url
              : input.toString();
        const url = new URL(rawUrl, "http://localhost");
        if (url.pathname === "/api/v1/runs") {
          return new Response(JSON.stringify([RUN_FINISHED]), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url.pathname === "/api/v1/runs/R-MISSING-99") {
          if (failDetail) {
            return new Response(
              JSON.stringify({
                error: { code: "not_found", message: "run missing", request_id: "r" },
              }),
              { status: 404, headers: { "Content-Type": "application/json" } },
            );
          }
          return new Response(JSON.stringify({ ...RUN_FINISHED, run_id: "R-MISSING-99" }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url.pathname.endsWith("/snapshots")) {
          return new Response(JSON.stringify({ error: { code: "not_found", message: "none" } }), {
            status: 404,
            headers: { "Content-Type": "application/json" },
          });
        }
        return new Response(
          JSON.stringify({ run_id: "R-MISSING-99", after_seq: 0, last_seq: 0, events: [] }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }),
    );

    render(
      <Providers>
        <ReplayPage />
      </Providers>,
    );

    await waitFor(() => expect(screen.getByTestId("replay-fallback-run-error")).toBeDefined(), {
      timeout: 4000,
    });
    failDetail = false;
    fireEvent.click(screen.getByTestId("replay-fallback-run-error").querySelector("button")!);
    await waitFor(() => expect(screen.queryByTestId("replay-fallback-run-error")).toBeNull());
    window.history.replaceState({}, "", "/");
  });

  it("labels >12 entity quick-switch scope and >30 recent events truncation in EntityInspectorDrawer and ledger scope", async () => {
    const { EntityInspectorDrawer: DrawerComp } =
      await import("@/features/replay/EntityInspectorDrawer");
    let picked: unknown = null;
    const manyEvents = Array.from({ length: 35 }, (_, idx) => ({
      seq: idx + 1,
      t: idx,
      type: "vehicle.idle" as const,
      entity: "V01",
      payload: { vehicle_id: "V01", node_id: "N00", since_min: idx, soc_pct: 80 },
    }));
    const manyVehicles = Object.fromEntries(
      Array.from({ length: 14 }, (_, idx) => {
        const id = `V${String(idx + 1).padStart(2, "0")}`;
        return [
          id,
          {
            vehicleId: id,
            nodeId: "N00",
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
            updatedSeq: 1,
            batteryCapacityKwh: 150,
          },
        ];
      }),
    );
    const { unmount } = render(
      <DrawerComp
        open
        selected={{ kind: "vehicle", id: "V01" }}
        state={{ ...worldStore.getState(), vehicles: manyVehicles }}
        events={manyEvents}
        simTimeMin={40}
        onClose={() => undefined}
        onSelectEntity={(ent) => {
          picked = ent;
        }}
        onSeek={() => undefined}
      />,
    );
    expect(screen.getByTestId("entity-inspector-drawer").textContent).toContain(
      "快捷按钮展示前 12 / 共 14 项",
    );
    expect(screen.getByTestId("entity-inspector-drawer").textContent).toContain(
      "展示最近 30 / 共 35 条",
    );
    const fullSel = screen.getByRole("combobox", { name: "切换实体完整编号" });
    fireEvent.mouseDown(fullSel);
    const v13Opt = screen.queryByText("V13");
    if (v13Opt) {
      fireEvent.click(v13Opt);
      expect(picked).toEqual({ kind: "vehicle", id: "V13" });
    } else {
      fireEvent.keyDown(fullSel, { key: "ArrowDown" });
      fireEvent.keyDown(fullSel, { key: "Enter" });
    }
    expect(screen.getByTestId("drawer-entity-full-select")).toBeDefined();
    unmount();
  });
});
