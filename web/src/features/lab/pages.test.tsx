import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import Compare from "@/pages/Compare";
import Overview from "@/pages/Overview";
import Trace from "@/pages/Trace";
import type { DispatchDecisionPage } from "@/shared/api/client";
import { historyKey } from "./replay";
import { initial } from "./model";
import { Providers } from "@/app/providers";

afterEach(() => {
  localStorage.clear();
  vi.unstubAllGlobals();
});
function source(mode = "branch", kind = 1) {
  const task = "S006-LIVE-T01";
  const side = (v: string, delay: number) => {
    const base = {
      vehicle_id: v,
      task_id: task,
      node_id: "A",
      charger_id: "S006-C03",
      planned_finish_min: 145,
    };
    const events = [
      ["vehicle.idle", 0, v, {}],
      ["vehicle.idle", 0, "V3", { vehicle_id: "V3" }],
      ["task.assigned", 10, task, {}],
      ["vehicle.departed", 15, v, { path: ["A", "B"], arrive_min: 20 }],
      ["charge.queued", 20, v, {}],
      ["charge.started", 21, v, { wait_min: 1 }],
      ["disturbance.applied", 130, "S006-LIVE", {}],
      ["charge.cancelled", 130, v, {}],
      [
        "task.released",
        130,
        task,
        { deadline_min: 141, origin_node: "A", destination_node: "B", priority: 1 },
      ],
      ["task.assigned", 130, task, {}],
      ["task.started", 132, task, {}],
      [
        "task.completed",
        145,
        task,
        { tardiness_min: delay, with_travel_kwh: 6 + delay, energy_kwh: 2 },
      ],
      ["run.finished", 480, "run", {}],
    ].map(([k, t, id, p], i) => ({ k, t, id, seq: i + 1, p: { ...base, ...(p as object) } }));
    const option = {
      vehicle: v,
      task,
      priority: 1,
      wait: 1,
      energy: 6,
      finish: 145,
      late: 0,
      score: -0.485,
    };
    return {
      events,
      timings: [[130, 1, 4]],
      scores: [{ seq: 10, t: 130, options: [option] }],
      replans:
        kind < 0
          ? []
          : [
              {
                seq: 7,
                t: 130,
                phase: "disturbance.applied",
                direct: [],
                reopened: [task],
                released: [task],
                retained: [],
                locked: [],
                releases: [9],
                cancellations: [8],
                assignments: [10],
                introduced: [task],
                road_factor: 1,
              },
            ],
    };
  };
  return {
    version: "1.0",
    sid: "S006",
    seed: 42,
    mode,
    left: side("V1", 2),
    right: side("V2", 0),
    event:
      kind < 0
        ? null
        : {
            event_id: "S006-LIVE",
            event_type: [
              "charger_outage",
              "urgent_task_surge",
              "travel_time_surge",
              "vehicle_delay",
            ][kind],
            target_id: "S006-C03",
            start_min: 130,
            duration_min: 25,
            magnitude: 1,
          },
    nodes: [
      { node_id: "A", grid_col: "0", grid_row: "0" },
      { node_id: "B", grid_col: "1", grid_row: "1" },
    ],
    edges: [{ from_node: "A", to_node: "B" }],
    chargers: [{ node_id: "A", charger_id: "S006-C03" }],
  };
}
function view(path: string, command = false) {
  return render(
    <Providers>
      <MemoryRouter initialEntries={[path]}>
        {path.startsWith("/overview") ? <Overview /> : <Compare command={command} />}
      </MemoryRouter>
    </Providers>,
  );
}
function fixture() {
  const fetch = vi.fn(async (url: string) => {
    const p = new URL(url, "http://localhost").searchParams;
    return Response.json(source(p.get("mode")!, Number(p.get("kind"))));
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}
it("traces released and reassigned work through exact event positions and scoring", async () => {
  const events = source().right.events.map((e) => ({
    seq: e.seq,
    t: Number(e.t),
    entity: String(e.id),
    type: String(e.k),
    payload: e.p,
  }));
  const decision = {
    task_id: "S006-LIVE-T01",
    vehicle_id: "V2",
    sim_time_min: 130,
    decision_seq: 3,
    rationale: "no_feasible_vehicle",
    candidates: [],
  };
  const decisions = {
    items: [
      decision,
      { ...decision, sim_time_min: 199, rationale: "future" },
      { ...decision, task_id: "T9" },
    ],
  } as unknown as DispatchDecisionPage;
  render(<Trace events={events} decisions={decisions} rolling />);
  fireEvent.click(screen.getByText("查看决策与执行"));
  expect(await screen.findByText("无可用车辆满足约束")).toBeDefined();
  expect(screen.queryByText("future")).toBeNull();
  fireEvent.click(document.querySelector(".ant-drawer-close")!);
});
it("renders filtered historical cases, the peak loss and a no-loss metric", () => {
  const scroll = vi.fn();
  Element.prototype.scrollIntoView = scroll;
  view("/overview");
  expect(document.querySelectorAll("tbody tr")).toHaveLength(30);
  fireEvent.click(screen.getByText("高峰", { selector: ".ant-segmented-item-label" }));
  fireEvent.click(screen.getByRole("button", { name: /准时完成率/ }));
  expect(screen.getByText(/重点复核/)).toBeDefined();
  expect(document.body.textContent).toContain("93.25 → 91.75");
  fireEvent.click(screen.getByText(/^退步 \d/));
  expect(document.querySelectorAll("tbody tr").length).toBeLessThan(10);
  fireEvent.mouseDown(screen.getByRole("combobox"));
  fireEvent.click(screen.getByText("完成量", { selector: ".ant-select-item-option-content" }));
  expect(screen.getByText(/没有退步场景/)).toBeDefined();
  expect(screen.getByText(/该条件下没有场景/)).toBeDefined();
  expect(scroll).toHaveBeenCalled();
});
it("displays independent maps and playback, scores and audit in the command center", async () => {
  fixture();
  view("/command/", true);
  await screen.findByText("调整参数测算");
  fireEvent.click(screen.getByText("调整实验条件"));
  fireEvent.click(screen.getByText("收起参数"));
  fireEvent.click(screen.getByText("左侧对照"));
  fireEvent.click(screen.getByText("右侧滚动"));
  fireEvent.click(screen.getByText("定位首次分歧"));
  fireEvent.click(screen.getByText("只看滚动"));
  fireEvent.click(screen.getByText("恢复双屏"));
  fireEvent.click(screen.getByText(/右\s*旋/));
  fireEvent.click(screen.getByText(/放\s*大/));
  fireEvent.click(screen.getByText("班末结果"));
  expect(screen.getByText(/每单减少/)).toBeDefined();
  fireEvent.click(screen.getByText("查看决策与执行"));
  expect((await screen.findAllByText(/回收未开工任务/)).length).toBeGreaterThan(0);
  fireEvent.click(document.querySelector(".ant-drawer-close")!);
  fireEvent.click(screen.getByText("查看指标走势与充电记录"));
  fireEvent.click(screen.getByText("单任务能耗（kWh）"));
  fireEvent.click(screen.getByText("跳至突发事件"));
  fireEvent.click(screen.getByText("下一事件"));
  fireEvent.click(screen.getByText("平面"));
  fireEvent.click(screen.getByText(/重\s*置/));
  const truck = document.querySelector('svg [role="button"]')!;
  fireEvent.click(truck);
  fireEvent.keyDown(truck, { key: "Enter" });
  fireEvent.keyDown(truck, { key: " " });
  fireEvent.keyDown(truck, { key: "a" });
  fireEvent.click(screen.getByText(/播\s*放/));
  await waitFor(() => expect(screen.queryByText("0.0 / 480 分钟")).toBeNull());
  fireEvent.click(screen.getByText(/暂\s*停/));
  fireEvent.click(screen.getByText("切换全屏"));
  expect(screen.getByText(/此环境无法进入全屏/)).toBeDefined();
});
it("keeps prior requests out of a retry, cancels pending work and downloads only this run", async () => {
  const fetch = fixture();
  let release!: (v: Response) => void;
  fetch
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          release = resolve;
        }),
    )
    .mockResolvedValueOnce(new Response("", { status: 409 }));
  view("/compare");
  const generate = () => fireEvent.click(screen.getByText("生成同步对比"));
  generate();
  fireEvent.click(screen.getByText("取消计算"));
  generate();
  await screen.findByText(/分叉前事件或决策不一致/);
  fireEvent.click(screen.getByText(/重\s*试/));
  await screen.findByText("班末结果");
  release(Response.json(source()));
  fireEvent.click(screen.getByText("班末结果"));
  const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  const create = vi.fn(() => "blob:proof");
  Object.defineProperty(URL, "createObjectURL", { value: create, configurable: true });
  Object.defineProperty(URL, "revokeObjectURL", { value: vi.fn(), configurable: true });
  fireEvent.click(screen.getByText("导出 JSON"));
  expect(click).toHaveBeenCalled();
  expect(create).toHaveBeenCalled();
  expect(JSON.parse(localStorage.getItem(historyKey)!)).toEqual([initial]);
  fireEvent.click(screen.getByText("突发重排分析"));
  fireEvent.click(screen.getByText("双算法同场"));
  const inputs = screen.getAllByRole("spinbutton");
  for (const n of inputs) fireEvent.change(n, { target: { value: "4" } });
});
it("allows repeated presets and resets from competition mode", async () => {
  fixture();
  view("/compare?show=1");
  await screen.findByText("班末结果");
  fireEvent.click(screen.getByText("一键看结果"));
  fireEvent.click(screen.getByText("C03 停运"));
  await screen.findByText(/S006-C03 停运/);
  fireEvent.click(screen.getByRole("button", { name: "双算法同场" }));
  await screen.findByText("班末结果");
  expect(screen.queryByText("跳至突发事件")).toBeNull();
  fireEvent.click(screen.getByText("突增 5 项急单"));
  await screen.findByText("班末结果");
  fireEvent.click(screen.getByText("恢复初始状态"));
  expect(screen.queryByText("班末结果")).toBeNull();
});
