import { useState } from "react";
import { Button, Drawer, Select, Timeline } from "antd";
import { ScoreTable } from "@/features/dispatch/ScoreTable";
import { type Option, verifiedOptions } from "@/features/dispatch/scores";
import { decisionText } from "@/features/dispatch/decisionText";
import type { DispatchDecisionPage } from "@/shared/api/client";
import "./exhibit.css";
type RecordEvent = {
  seq: number;
  t: number;
  type: string;
  entity: string;
  payload: unknown;
};
const labels: Record<string, string> = {
  "task.released": "任务释放",
  "task.recalled": "回收未开工任务",
  "task.assigned": "派单",
  "task.unassigned": "解除派单",
  "task.started": "开始执行",
  "vehicle.arrived": "车辆到达",
  "task.completed": "任务完成",
  "charge.cancelled": "取消充电",
  "charge.started": "开始充电",
  "charge.ended": "充电结束",
};
export default function Trace({
  events,
  scores,
  decisions,
  rolling,
}: {
  events: readonly RecordEvent[];
  scores?: { seq: number; t: number; options: Option[] }[];
  decisions?: DispatchDecisionPage | null;
  rolling?: boolean;
}) {
  const [task, set] = useState(""),
    [open, show] = useState(false);
  const rows = events
    .map((e) => ({ ...e, p: e.payload as Record<string, string | number> }))
    .filter((e) => labels[e.type] && e.p.task_id);
  const tasks = Array.from(new Set(rows.map((e) => String(e.p.task_id)))).sort();
  const id = tasks.includes(task) ? task : tasks[0];
  const entries = rows.filter((e) => e.p.task_id === id);
  const history = decisions?.items
    .filter(
      (x) =>
        x.task_id === id &&
        entries.some(
          (e) =>
            e.t === x.sim_time_min &&
            (!x.plan_id || !e.p.plan_id || x.plan_id === e.p.plan_id) &&
            e.p.vehicle_id === x.vehicle_id &&
            (e.type === "task.assigned" || e.type === "task.unassigned"),
        ),
    )
    .sort((a, b) => a.decision_seq - b.decision_seq);
  const current = entries.findLast(
    (e) => e.type === "task.assigned" || e.type === "task.unassigned" || e.type === "task.recalled",
  );
  const scored = scores?.filter(
    (s) =>
      s.options[0]?.task === id &&
      entries.some((e) => e.seq === s.seq && e.type === "task.assigned"),
  );
  return (
    <div className="exBox">
      <div className="exLine">
        <b>任务全生命周期追踪</b>
        <Select
          showSearch
          style={{ width: 225 }}
          value={id}
          placeholder="等待派单"
          onChange={set}
          options={tasks.map((value) => ({ value }))}
        />
        <Button type="primary" disabled={!id} onClick={() => show(true)}>
          查看决策与执行
        </Button>
        <small>按当前进度 · 已记录 {tasks.length} 项任务</small>
      </div>
      <Drawer title={"任务追踪 · " + id} open={open} onClose={() => show(false)} size={760}>
        <p>仅显示已记录的事件。预排班可早于任务释放，预计完工与实际完工分别记录。</p>
        <p>
          当前有效派单 · {current?.type === "task.assigned" ? current.p.vehicle_id : "暂无"}
          。仅列当前已载入的决策与事件。
        </p>
        <Timeline
          items={entries.map(({ seq, t, type, p }) => ({
            color: type === "task.completed" ? "green" : "blue",
            content: (
              <div>
                <strong>
                  #{seq} · 第 {t.toFixed(2)} 分钟 {labels[type]}
                </strong>
                <div>
                  {p.vehicle_id} {p.node_id}{" "}
                  {p.origin_node &&
                    p.origin_node + " → " + p.destination_node + " · P" + p.priority}{" "}
                  {p.deadline_min != null && " 截止 " + Number(p.deadline_min).toFixed(2) + " 分"}
                  {p.planned_finish_min != null &&
                    " 预计完工 " + Number(p.planned_finish_min).toFixed(2) + " 分"}
                  {p.tardiness_min != null &&
                    " 延误 " +
                      Number(p.tardiness_min).toFixed(2) +
                      " 分 · 记录耗电 " +
                      Number(p.with_travel_kwh ?? p.energy_kwh).toFixed(2) +
                      " kWh"}
                </div>
              </div>
            ),
          }))}
        />
        {history?.map((d) => (
          <section key={d.decision_seq}>
            第 {d.sim_time_min} 分钟 · 决策 #{d.decision_seq}
            <p>{decisionText(d.rationale)}</p>
            {rolling && <ScoreTable chosen={false} options={verifiedOptions(d.candidates)} />}
          </section>
        ))}
        {scored?.map((s, i) => (
          <div key={i}>
            <h3>
              #{s.seq} · 第 {s.t} 分钟 · {s.options[0]?.vehicle} · {s.options[0]?.charger || "直达"}
            </h3>
            <ScoreTable options={s.options} />
          </div>
        ))}
        {!history?.length && !scored?.length && <p>当前加载范围内暂无该任务的决策明细。</p>}
      </Drawer>
    </div>
  );
}
