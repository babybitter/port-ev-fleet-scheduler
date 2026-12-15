import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useEffect } from "react";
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
    fireEvent.change(screen.getByPlaceholderText("搜索载荷关键词"), {
      target: { value: "12.4" },
    });
    expect(screen.getByTestId("event-ledger-card").textContent).toContain("匹配 1 / 总计 11 条");
    fireEvent.change(screen.getByPlaceholderText("搜索载荷关键词"), {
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
    fireEvent.click(screen.getByRole("button", { name: /LIVE 直播/, hidden: true }));
    fireEvent.click(screen.getByRole("button", { name: /播放|暂停/, hidden: true }));
    fireEvent.click(screen.getByRole("button", { name: /实体检视抽屉/, hidden: true }));
    await waitFor(() => expect(screen.getByTestId("entity-inspector-drawer")).toBeDefined());
    // Switch to another run from selector dropdown
    const combo = screen.getByRole("combobox", { name: "运行选择", hidden: true });
    fireEvent.mouseDown(combo);
    const secondOpt = await screen.findByText(/R-REPLAY-1 · S001/);
    fireEvent.click(secondOpt);
    await waitFor(() => expect(worldStore.state.runId).toBe("R-REPLAY-1"));
  }, 15_000);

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
    await waitFor(() => expect(screen.getByText(/暂无仿真运行记录/)).toBeDefined());
  });
});
