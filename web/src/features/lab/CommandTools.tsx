import { Button, Space, Select } from "antd";
import { useMemo, useState } from "react";
import { terms, type Option } from "@/features/dispatch/scores";
import type { Run, Side } from "./model";
import { firstDifference } from "./replay";

export function CommandTools({
  run,
  t,
  jump,
  focus,
  choose,
  rotate,
  zoom,
  toggle,
  split,
}: {
  run: Run;
  t: number;
  jump: (v: number) => void;
  focus: string;
  choose: (v: string) => void;
  rotate: (v: number) => void;
  zoom: (v: number) => void;
  toggle: () => void;
  split: boolean;
}) {
  const first = useMemo(() => firstDifference(run), [run]);
  const vehicles = run.left.events.filter((e) => e.k === "vehicle.idle" && e.t === 0);
  return (
    <section className="command-tools">
      <Space wrap>
        <Button
          type="primary"
          disabled={!first}
          onClick={() => {
            if (first) {
              jump(first.t);
              choose((first.b ?? first.a)!.p.vehicle_id);
            }
          }}
        >
          定位首次分歧
        </Button>
        <Button onClick={toggle}>{split ? "只看滚动" : "恢复双屏"}</Button>
        <Button onClick={() => rotate(-15)}>左旋</Button>
        <Button onClick={() => rotate(15)}>右旋</Button>
        <Button onClick={() => zoom(0.2)}>放大</Button>
        <Button onClick={() => zoom(-0.2)}>缩小</Button>
        <Select
          aria-label="跟车"
          style={{ width: 150 }}
          value={focus}
          onChange={choose}
          options={[
            { value: "", label: "全港视图" },
            ...vehicles.map((v) => ({ value: v.id, label: "跟车 " + v.id })),
          ]}
        />
      </Space>
      <p>
        {!first ? (
          "本次没有派单分歧"
        ) : t < first.t ? (
          "当前进度尚无分歧"
        ) : (
          <>
            首次分歧 · {first.t.toFixed(2)} 分 · {first.id} · 左 {first.a?.p.vehicle_id ?? "未派"} /
            右 {first.b?.p.vehicle_id ?? "未派"}
          </>
        )}
        。虚线表示已记录轨迹，跟车位置按行程时间插值。
      </p>
    </section>
  );
}

export function AuditLog({ side, t, label }: { side: Side; t: number; label: string }) {
  const events = side.events.filter((e) => e.t <= t);
  const active = side.replans.filter((a) => a.t <= t);
  return (
    <div>
      <h4>{label} · 重排审计</h4>
      {active.map((a) => (
        <details key={a.seq}>
          <summary>
            #{a.seq} · {a.t} 分 · {a.phase === "disturbance.applied" ? "生效" : "恢复"} · 回收{" "}
            {a.released.length} 项 · 取消 {a.cancellations.length} 次预约
          </summary>
          <p>
            执行锁定 {a.locked.join("、") || "无"} · 保留 {a.retained.join("、") || "无"}
          </p>
          <p>
            直接失效 {a.direct.join("、") || "无"} · 主动回收 {a.reopened.join("、") || "无"} ·
            通行耗时 × {a.road_factor}
          </p>
          <p>
            取消预约序号 {a.cancellations.join("、") || "无"} · 关联派单{" "}
            {a.assignments
              .filter((seq) => seq <= events.length)
              .map((seq) => "#" + seq + " " + events[seq - 1]!.id)
              .join("、") || "暂无"}
          </p>
        </details>
      ))}
      <details>
        <summary>全量派单 · 当前进度</summary>
        <div className="assignment-log">
          {events
            .filter((e) => e.k === "task.assigned")
            .map((e) => (
              <p key={e.seq}>
                #{e.seq} · {e.t.toFixed(2)} 分 · {e.id} → {e.p.vehicle_id} · 预计{" "}
                {e.p.planned_finish_min.toFixed(2)} 分完工
              </p>
            ))}
        </div>
      </details>
    </div>
  );
}

export function ScoreExercise({ option }: { option: Option }) {
  const [priority, set] = useState(option.priority);
  const parts = terms({ ...option, priority });
  return (
    <details>
      <summary>评分演算 · 教学示例</summary>
      <p>沿用本行数据，只调整优先级，不影响派单。</p>
      <label>
        示例优先级{" "}
        <select value={priority} onChange={(e) => set(Number(e.target.value))}>
          {[1, 2, 3].map((v) => (
            <option key={v} value={v}>
              P{v}
            </option>
          ))}
        </select>
      </label>
      <p>
        {parts.map((n) => n.toFixed(3)).join(" + ")} ≈ {parts.reduce((x, y) => x + y, 0).toFixed(3)}{" "}
        分
      </p>
    </details>
  );
}
