import { afterEach, describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { initial, type Run, type Side, type E } from "./model";
import {
  configFor,
  remember,
  readHistory,
  historyKey,
  firstDifference,
  costInputs,
  activeAssignments,
  traceEvents,
} from "./replay";
import { requestComparison } from "@/shared/api/comparison";
import { terms, verifiedOptions } from "@/features/dispatch/scores";
import { ScoreTable } from "@/features/dispatch/ScoreTable";
import { decisionText, candidateText } from "@/features/dispatch/decisionText";

afterEach(() => {
  localStorage.clear();
  vi.unstubAllGlobals();
});
const e = (seq: number, t: number, k: string, id = "A", v = "V1") =>
  ({
    seq,
    t,
    k,
    id,
    p: {
      task_id: id,
      vehicle_id: v,
      planned_finish_min: 88,
      energy_kwh: 6,
      with_travel_kwh: 9,
      wait_min: 30,
      tardiness_min: 1,
    },
  }) as E;
const audit = {
  t: 30,
  seq: 3,
  phase: "disturbance.applied",
  direct: ["A"],
  released: ["A"],
  reopened: [],
  introduced: [],
  retained: ["B"],
  locked: ["B"],
  releases: [4],
  assignments: [5],
  cancellations: [3],
  road_factor: 1,
};
const side: Side = {
  replans: [audit],
  timings: [],
  scores: [],
  events: [
    e(1, 0, "vehicle.idle", "V1"),
    e(2, 5, "task.assigned"),
    e(3, 30, "charge.cancelled", "V1"),
    e(4, 30, "task.released"),
    e(5, 31, "task.assigned", "A", "V2"),
    e(6, 40, "charge.started", "V2"),
    e(7, 88, "task.completed"),
    e(8, 480, "run.finished"),
  ],
};
const run = {
  version: "1.0",
  ...initial,
  left: side,
  right: { ...side, events: side.events.map((x) => (x.seq === 5 ? e(5, 31, "task.assigned") : x)) },
  event: { start_min: 30 },
} as unknown as Run;
describe("versioned playback", () => {
  it("links only effective assignments and never reveals future decisions", () => {
    expect(activeAssignments(side, 29).get("A")?.seq).toBe(2);
    expect(activeAssignments(side, 30).has("A")).toBe(false);
    expect(activeAssignments(side, 60, 4).get("A")?.seq).toBe(2);
    expect(activeAssignments(side, 60).get("A")?.seq).toBe(5);
    expect(traceEvents(side.events, side)[3]!.type).toBe("task.recalled");
    expect(firstDifference(run)).toMatchObject({ t: 31, id: "A" });
    expect(firstDifference({ ...run, mode: "branch", right: side })).toBeNull();
    expect(costInputs(side.events)).toEqual({ ids: "A", hours: 0.5, delay: 1, energy: 9 });
  });
  it("remembers only the last ten distinct inputs and handles storage failure", () => {
    localStorage.setItem(historyKey, "bad");
    expect(readHistory()).toEqual([]);
    localStorage.setItem(historyKey, "{}");
    expect(readHistory()).toEqual([]);
    localStorage.setItem(historyKey, '[null,{},{"sid":"S002","mode":"dual"}]');
    expect(readHistory()).toEqual([]);
    for (let seed = 0; seed < 11; seed++) remember({ ...initial, seed });
    expect(remember({ ...initial, seed: 6 }).map((r) => r.seed)).toEqual([
      6, 10, 9, 8, 7, 5, 4, 3, 2, 1,
    ]);
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw Error("full");
    });
    expect(remember(initial)[0]).toEqual(initial);
    expect(configFor("?show=1", false)?.mode).toBe("branch");
    expect(configFor("", true)?.mode).toBe("branch");
    expect(configFor("?case=S003", false)?.seed).toBe(42);
    expect(configFor("?case=S030&seed=0", false)?.seed).toBe(0);
    expect(configFor("?case=S031", false)).toBeNull();
  });
  it("checks MIME, echoed input, completed runs, energy definition and error responses", async () => {
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    const call = () => requestComparison(initial, new AbortController().signal);
    for (const status of [409, 404, 422, 429, 503, 504]) {
      fetch.mockResolvedValueOnce(new Response("", { status }));
      await expect(call()).rejects.toThrow();
    }
    fetch.mockResolvedValueOnce(new Response("html"));
    await expect(call()).rejects.toThrow(/代理/);
    for (const malformed of [
      { version: "0" },
      { sid: "S002" },
      { seed: 0 },
      { mode: "branch" },
      { left: {} },
      { left: { ...side, events: [] } },
      { left: { ...side, events: [{ k: "task.completed", p: {} }, e(2, 480, "run.finished")] } },
    ]) {
      fetch.mockResolvedValueOnce(Response.json({ ...run, ...malformed }));
      await expect(call()).rejects.toThrow(/版本/);
    }
    fetch.mockResolvedValueOnce(Response.json(run));
    expect((await call()).sid).toBe("S006");
  });
});
describe("decision evidence", () => {
  it("reconstructs only uniquely verifiable raw scores and labels teaching data", () => {
    const o = {
      vehicle_id: "V1",
      task_id: "A",
      finish_min: 100,
      tardiness_min: 2,
      energy_kwh: 10,
      soc_after_pct: 74,
    };
    const opts = verifiedOptions([
      {},
      { outcome: {} },
      { score: 0, outcome: o },
      { score: 6.9, outcome: o },
      { score: 3.9, outcome: o },
      { score: 4, outcome: { ...o, charge: { wait_min: 2, charger_id: "C1" } } },
      { score: 2.9, outcome: { ...o, energy_kwh: undefined } },
    ]);
    expect(opts.map((x) => x.priority)).toEqual([2, 3, 1]);
    expect(terms(opts[0]!)).toEqual([4, 0, 0.4, 0.5, -1]);
    const { rerender } = render(<ScoreTable options={opts} chosen={false} />);
    expect(screen.queryByText(/已选/)).toBeNull();
    rerender(<ScoreTable options={[opts[2]!, opts[0]!]} />);
    expect(screen.getByText(/已选/)).toBeDefined();
    rerender(<ScoreTable options={[]} />);
  });
  it("preserves identifiers and translates FCFS, rolling, guarded solvers and refusals", () => {
    expect(decisionText("")).toBe("暂无说明");
    for (const [raw, word] of [
      ["V has the earliest finish of the 2 ways that can do T: 45 minutes, straight", "最早"],
      [
        "V takes T by way of charger C: score 1.234, the lowest of the 3 ways that can be done over the 2 tasks within twenty minutes; it finishes at 10 minutes, on time",
        "评分最低",
      ],
      [
        "[cpsat_preview_guard] V takes T direct [cpsat:feasible]: joint batch 2/3 tasks",
        "联合调度",
      ],
      [
        "[cpsat_unknown] V takes T via charger C (fast safe) [unknown]: finish 4 min (late by 2 min), joint score 4",
        "安全快充",
      ],
      ["V takes T straight [rl_policy]: logit 1, finish 5 min, infer 6 ms", "推理"],
      [
        "vehicle V would reach charger C with 1 in its battery, below its reserve of 2",
        "到达充电桩",
      ],
      ["vehicle V would finish task T with 1 in its battery, below its reserve of 3", "完成任务"],
      ["no_feasible_vehicle", "无可用车辆"],
      ["unmapped S006-V07", "S006-V07"],
    ] as const)
      expect(decisionText(raw)).toContain(word);
    expect(
      candidateText({
        action: { vehicle_id: "V", task_id: "T", charger_id: "C", charge_to_kwh: 10 },
        outcome: { finish_min: 9, on_time: true },
      }).description,
    ).toContain("准时");
    expect(
      candidateText({
        kind: "assign",
        outcome: { refused: "no_feasible_vehicle", tardiness_min: 2 },
      }).outcome,
    ).toBe("不可行");
    expect(candidateText({ outcome: "selected" }).outcome).toBe("已选中");
    expect(candidateText({ outcome: null }).outcome).toBe("备选方案");
  });
});
