import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import Compare from "@/pages/Compare";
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
      <MemoryRouter initialEntries={[path]}>{<Compare command={command} />}</MemoryRouter>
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
