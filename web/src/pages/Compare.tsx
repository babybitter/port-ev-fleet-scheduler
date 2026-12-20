import Trace from "./Trace";
import { Link, useLocation } from "react-router";
import { usePageTitle } from "@/shared/usePageTitle";
import { useState, useEffect } from "react";
import { Button, Card, InputNumber, Select, Slider, Space, Tag, Alert, Segmented } from "antd";
import { ScoreTable } from "@/features/dispatch/ScoreTable";
import "./compare.css";
import { initial, type Run, type E } from "@/features/lab/model";
import {
  configFor,
  readHistory,
  remember,
  activeAssignments,
  traceEvents,
  costInputs,
  type Config,
} from "@/features/lab/replay";
import { requestComparison } from "@/shared/api/comparison";
import { Savings } from "@/features/lab/Savings";
import { experiment } from "@/features/lab/economics";
import { CommandTools, AuditLog, ScoreExercise } from "@/features/lab/CommandTools";
const labels = ["充电桩停运", "紧急任务集中到达", "道路通行变慢", "车辆临时延误"];
const fmt = (n: number) => n.toFixed(2);
function metrics(events: E[]) {
  const done = events.filter((e) => e.k === "task.completed"),
    charges = events.filter((e) => e.k === "charge.started");
  const mean = (es: E[], get: (e: E) => number) =>
    es.length ? es.reduce((s, e) => s + get(e), 0) / es.length : null;
  return [
    mean(done, (e) => e.p.tardiness_min),
    mean(charges, (e) => e.p.wait_min),
    done.length,
    mean(done, (e) => e.p.with_travel_kwh),
  ];
}
function Indicators({ a, b, final }: { a: E[]; b: E[]; final: boolean }) {
  const m = metrics(a),
    n = metrics(b);
  return (
    <div className="tiles">
      {["平均延误 · 分钟", "平均充电等待 · 分钟", "完成任务 · 项", "单任务耗电 · kWh"].map(
        (name, i) => {
          const x = m[i],
            y = n[i],
            d =
              x == null || y == null ? null : Math.abs(x - y) < 1e-7 ? 0 : i === 2 ? y - x : x - y;
          const pct = d != null && x ? (100 * d) / x : null;
          const target = [15, 25, 0][i];
          return (
            <section key={name}>
              {name}
              <strong>
                <span>{x == null ? "—" : i === 2 ? x : fmt(x)}</span> →{" "}
                <em>{y == null ? "—" : i === 2 ? y : fmt(y)}</em>
              </strong>
              <b
                style={{
                  color: d == null || !d ? "#64748b" : d > 0 ? "#087f74" : "#bd491b",
                }}
              >
                {d == null
                  ? "等待样本"
                  : !d
                    ? "持平"
                    : (d > 0 ? "改善 " : "退步 ") +
                      (i === 2
                        ? Math.abs(d) + " 项"
                        : pct == null
                          ? fmt(Math.abs(d))
                          : fmt(Math.abs(pct)) + "%")}
              </b>
              {final && target != null && (
                <small>
                  {" "}
                  · {i === 2 ? "完成量不降" : "降幅 ≥ " + target + "%"}{" "}
                  {d == null || (i !== 2 && pct == null)
                    ? "待核验"
                    : (i === 2 ? d : pct!) >= target
                      ? "✓ 达标"
                      : "未达标"}
                </small>
              )}
            </section>
          );
        },
      )}
    </div>
  );
}
function MapView({
  data,
  events,
  t,
  title,
  color,
  tilt,
  focus,
  choose,
  angle,
  zoom,
  command,
}: {
  angle: number;
  zoom: number;
  command: boolean;
  data: Run;
  events: E[];
  t: number;
  title: string;
  color: string;
  tilt: boolean;
  focus: string;
  choose: (v: string) => void;
}) {
  const points = new Map(
    data.nodes.map((n) => [
      n.node_id,
      tilt
        ? [137 + 94 * +n.grid_col - 52 * +n.grid_row, 28 + 22 * +n.grid_col + 53 * +n.grid_row]
        : [43 + 130 * +n.grid_col, 35 + 80 * +n.grid_row],
    ]),
  );
  const positions = new Map<string, number[]>(),
    states = new Map<string, string>();
  for (const { p, k, t: start } of events) {
    const v = p.vehicle_id;
    if (!v) continue;
    if (p.node_id && points.has(p.node_id)) positions.set(v, points.get(p.node_id)!);
    if (k === "vehicle.departed" && p.path.length > 1) {
      const f =
        Math.max(0, Math.min(1, (t - start) / Math.max(0.001, p.arrive_min - start))) *
        (p.path.length - 1);
      const j = Math.min(Math.floor(f), p.path.length - 2),
        a = points.get(p.path[j]!)!,
        b = points.get(p.path[j + 1]!)!;
      positions.set(
        v,
        a.map((x, i) => x + (b[i]! - x) * (f - j)),
      );
    }
    const status = (
      {
        "vehicle.idle": "待命",
        "vehicle.departed": "行驶",
        "vehicle.arrived": "到达",
        "charge.queued": "排队",
        "charge.started": "充电",
        "charge.ended": "充电结束",
        "charge.cancelled": "预约取消",
        "task.started": "作业",
        "task.completed": "完工",
      } as Record<string, string>
    )[k];
    if (status) states.set(v, status);
  }
  const center = positions.get(focus);
  const scale = zoom * (focus && command ? 1.6 : 1);
  const trail = events
    .filter((e) => e.k === "vehicle.departed" && e.id === focus)
    .flatMap((e) => {
      const path = e.p.path;
      const n = Math.floor(
        Math.min(1, (t - e.t) / Math.max(e.p.arrive_min - e.t, 0.001)) * (path.length - 1),
      );
      return path.slice(0, n + 1).map((id) => points.get(id)!.join(","));
    });
  if (center) trail.push(center.join(","));
  const stacked = new Map<string, number>();
  return (
    <section>
      <b style={{ color }}>{title}</b> · {events.filter((e) => e.k === "task.completed").length}{" "}
      项完成 · {[...states.values()].filter((s) => s === "排队").length} 辆排队
      <svg
        viewBox="0 0 480 232"
        style={{
          display: "block",
          maxHeight: 245,
          width: "100%",
          marginBlock: 6,
          background: command ? "linear-gradient(165deg,#09233d,#0d4557)" : "#f2f6fa",
          borderRadius: 8,
        }}
      >
        <g
          transform={`translate(240 116) rotate(${angle}) scale(${scale}) translate(${-(command ? (center?.[0] ?? 240) : 240)} ${-(command ? (center?.[1] ?? 116) : 116)})`}
        >
          {command && (
            <g aria-hidden="true">
              {Array.from({ length: 6 }, (_, i) => {
                const col = i % 3,
                  row = Math.floor(i / 3);
                const transform = tilt
                  ? `matrix(.94 .22 -.52 .53 ${137 + 94 * col - 52 * row} ${28 + 22 * col + 53 * row})`
                  : `matrix(1.3 0 0 .8 ${43 + 130 * col} ${35 + 80 * row})`;
                return (
                  <g key={i} transform={transform}>
                    <rect
                      x="6"
                      y="6"
                      width="88"
                      height="88"
                      rx="4"
                      fill="#183b50"
                      stroke="#416579"
                    />
                    {[0, 1, 2].map((k) => (
                      <g key={k} transform={`translate(20 ${20 + 21 * k})`}>
                        <rect y="4" width="57" height="13" rx="1" fill="#031d32" />
                        <rect
                          width="57"
                          height="13"
                          rx="1"
                          fill={["#307f92", "#a36c45", "#285b80"][(i + k) % 3]}
                        />
                        <path
                          d="M4 2 H54 M28 1 V12"
                          stroke="#ffffff66"
                          fill="none"
                          strokeWidth="1.4"
                        />
                      </g>
                    ))}
                  </g>
                );
              })}
            </g>
          )}
          {data.edges.map((e) => {
            const [x, y] = points.get(e.from_node)!,
              [u, v] = points.get(e.to_node)!;
            return (
              <line
                key={e.from_node + e.to_node}
                x1={x}
                y1={y}
                x2={u}
                y2={v}
                stroke={command ? "#51778a" : "#c3d2e0"}
                strokeWidth={9}
                strokeLinecap="round"
              />
            );
          })}
          {Array.from(points, ([id, [x, y]]) => {
            const c = data.chargers.find((n) => n.node_id === id),
              event = data.event,
              off =
                c &&
                event &&
                event.target_id === c.charger_id &&
                t >= event.start_min &&
                t < event.start_min + event.duration_min;
            return (
              <g key={id} transform={"translate(" + x + " " + y + ")"}>
                <circle r={6} fill={off ? "#ce4926" : c ? "#079c88" : "#94a8bb"} />
                <text
                  y={-12}
                  textAnchor="middle"
                  fill={command ? "#dbf3ff" : "#34516c"}
                  fontSize="11"
                >
                  {c ? c.charger_id.slice(-3) + (off ? " 停运" : " ⚡") : id}
                </text>
              </g>
            );
          })}
          {command && focus && (
            <polyline
              points={trail.join(" ")}
              stroke="#ffda80"
              strokeWidth={2.5}
              strokeDasharray="5 4"
              fill="none"
            />
          )}
          {Array.from(positions, ([v, [x, y]]) => {
            const k = x + "," + y,
              j = stacked.get(k) || 0;
            stacked.set(k, j + 1);
            return (
              <g
                key={v}
                role="button"
                tabIndex={0}
                aria-label={title + " " + v}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    choose(v);
                  }
                }}
                onClick={() => choose(v)}
                style={{ cursor: "pointer" }}
                transform={
                  "translate(" +
                  (x! + (j % 3) * 31 - 12) +
                  " " +
                  (y! + Math.floor(j / 3) * 17) +
                  ")"
                }
              >
                <title>
                  {v} · {states.get(v)}
                </title>
                {command && (
                  <>
                    <rect y={3} x={-2} width={34} height={16} rx={4} fill="#03182b" />
                    <rect x={29} y={3} width={6} height={10} rx={2} fill="#cfebf0" />
                  </>
                )}
                <rect
                  width={30}
                  height={16}
                  rx={4}
                  fill={focus === v ? "#152433" : states.get(v) === "排队" ? "#d97706" : color}
                  stroke="white"
                />
                <text x={15} y={12} textAnchor="middle" fill="white" fontSize={10}>
                  {v.slice(-3)}
                </text>
              </g>
            );
          })}
        </g>
      </svg>
      点击车辆联动查看 ·{" "}
      <b>
        {focus || "未选择"} {states.get(focus)}
      </b>
    </section>
  );
}
function Trends({ a, b, t, at }: { a: E[]; b: E[]; t: number; at?: number }) {
  const [metric, setMetric] = useState(0);
  const times = Array.from({ length: Math.floor(t / 5) + 1 }, (_, i) => i * 5);
  if (times.at(-1) !== t) times.push(t);
  const series = [a, b].map((events) =>
    times.flatMap((time) => {
      const val = metrics(events.filter((e) => e.t <= time))[metric];
      return val == null ? [] : [{ time, val }];
    }),
  );
  const high = Math.max(1, ...series.flat().map((v) => v.val));
  return (
    <details>
      <summary style={{ cursor: "pointer", color: "#00776f" }}>查看指标走势与充电记录</summary>
      <section>
        <Segmented
          value={metric}
          onChange={setMetric}
          options={[
            "平均延误（分钟）",
            "充电等待（分钟）",
            "完成量（项）",
            "单任务能耗（kWh）",
          ].map((label, value) => ({ value, label }))}
        />
        <svg viewBox="0 0 980 165" style={{ width: "100%", maxHeight: 220 }}>
          {[0, 0.5, 1].map((f) => (
            <g key={f}>
              <line x1="60" x2="924" y1={135 - f * 115} y2={135 - f * 115} stroke="#dae6ee" />
              <text x="8" y={140 - f * 115} fontSize="13">
                {fmt(high * f)}
              </text>
            </g>
          ))}
          {[0, 120, 240, 360, 480].map((v) => (
            <text key={v} x={60 + v * 1.8} y="158" textAnchor="middle" fontSize="13">
              {v} 分
            </text>
          ))}
          {at != null && (
            <line
              x1={60 + at * 1.8}
              x2={60 + at * 1.8}
              y1="10"
              y2="135"
              stroke="#d97706"
              strokeDasharray="4 4"
            />
          )}
          {series.map((s, i) => (
            <polyline
              key={i}
              fill="none"
              stroke={i ? "#048575" : "#386ab1"}
              strokeDasharray={i ? "6 3" : undefined}
              strokeWidth="3"
              points={s
                .map((v) => 60 + v.time * 1.8 + "," + (135 - (115 * v.val) / high))
                .join(" ")}
            />
          ))}
        </svg>
        <small>每 5 分钟采样并补充当前时刻。橙线为事件生效点，无样本时留空。</small>
        <div className="maps">
          {[a, b].map((es, i) => (
            <div key={i} className="changes">
              <b>{i ? "右侧" : "左侧"} · 充电记录</b>
              <table>
                <thead>
                  <tr>
                    <th>分钟</th>
                    <th>车辆</th>
                    <th>桩位</th>
                    <th>等候或取消</th>
                  </tr>
                </thead>
                <tbody>
                  {es
                    .filter((e) => ["charge.cancelled", "charge.started"].includes(e.k))
                    .map((e, j) => (
                      <tr key={j}>
                        <td>{fmt(e.t)}</td>
                        <td>{e.p.vehicle_id}</td>
                        <td>{e.p.charger_id}</td>
                        <td>
                          {e.k === "charge.cancelled" ? "取消预约" : fmt(e.p.wait_min) + " 分钟"}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          ))}
        </div>
      </section>
    </details>
  );
}
function changes(data: Run, t: number) {
  const left = activeAssignments(data.left, t);
  const right = activeAssignments(data.right, t);
  const before = activeAssignments(data.right, t, data.right.replans[0]!.seq);
  const tasks = [
    ...new Set(
      [data.left, data.right].flatMap((side) =>
        side.replans.filter((a) => a.t <= t).flatMap((a) => [...a.released, ...a.introduced]),
      ),
    ),
  ];
  const show = (list: Map<string, E>, id: string) => {
    const row = list.get(id);
    return row ? row.p.vehicle_id + " · " + fmt(row.p.planned_finish_min) + " 分" : "—";
  };
  return (
    <div className="changes">
      <b>本次回收或新增涉及 {tasks.length} 项任务</b> 车辆与预计完成时刻
      {tasks.length ? (
        <table>
          <thead>
            <tr>
              <th>任务</th>
              <th>右侧事件前</th>
              <th>左侧处理后</th>
              <th>右侧处理后</th>
            </tr>
          </thead>
          <tbody>
            {tasks.map((id) => (
              <tr key={id}>
                <td>{id}</td>
                <td>{show(before, id)}</td>
                <td>{show(left, id)}</td>
                <td>{show(right, id)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p>当前时刻没有新增派单记录。可继续推进，观察等待和延误变化。</p>
      )}
    </div>
  );
}
function Urgent({
  a,
  b,
  total,
  eventId,
  branch,
}: {
  a: E[];
  b: E[];
  total: number;
  eventId: string;
  branch: boolean;
}) {
  const stats = [a, b].map((es) => {
    const done = es.filter((e) => e.k === "task.completed" && e.id.startsWith(eventId + "-T"));
    return {
      count: done.length,
      late: done.length ? done.reduce((n, e) => n + e.p.tardiness_min, 0) / done.length : null,
      on: done.filter((e) => !e.p.tardiness_min).length,
    };
  });
  const x = stats[0]!,
    y = stats[1]!;
  const comparable = x.count === total && y.count === total;
  return (
    <div className="exUrgent">
      <b>急单专项 · {total} 项</b>
      <span>
        {branch ? "常规补派" : "先到先服务"} 完成 {x.count} · 准时 {x.on} · 平均延误{" "}
        {x.late == null ? "—" : fmt(x.late) + " 分"}
      </span>
      <span>
        滚动优化 完成 {y.count} · 准时 {y.on} · 平均延误{" "}
        {y.late == null ? "—" : fmt(y.late) + " 分"}
      </span>
      <strong>
        {comparable && x.late != null && y.late != null
          ? x.late === y.late
            ? "延误持平"
            : "每单" +
              (x.late > y.late ? "减少 " : "增加 ") +
              fmt(Math.abs(x.late - y.late)) +
              " 分钟" +
              (x.late > 0 ? " · " + fmt(100 * Math.abs(1 - y.late / x.late)) + "%" : "")
          : "两侧全部完工后计算改善"}
      </strong>
    </div>
  );
}
export default function Compare({ command = false }: { command?: boolean }) {
  const { search } = useLocation();
  usePageTitle(command ? "指挥中心" : "双算法对比");
  return <Playback key={search} search={search} command={command} />;
}
function Playback({ search, command }: { search: string; command: boolean }) {
  const stage = new URLSearchParams(search).get("show") === "1" && !command;
  const first = configFor(search, command);
  const [cfg, set] = useState(first ?? initial),
    [request, submit] = useState<Config | null>(first),
    [data, show] = useState<Run>(),
    [busy, loading] = useState(!!first),
    [error, fail] = useState(""),
    [t, seek] = useState(0),
    [playing, play] = useState(false),
    [speed, rate] = useState(stage ? 10 : 5),
    [focus, choose] = useState(""),
    [tilt, view] = useState(command),
    [index, pick] = useState(-1);
  const [angle, rotate] = useState(0),
    [zoom, magnify] = useState(1),
    [split, toggle] = useState(true);
  const [history, save] = useState(readHistory);
  const [configure, setConfigure] = useState(!command);
  const [traceLeft, traceSide] = useState(false);

  function run(c: Config) {
    play(false);
    if (command) setConfigure(false);
    loading(true);
    fail("");
    show(undefined);
    submit({ ...c });
  }
  useEffect(() => {
    if (!request) return;
    const controller = new AbortController();
    const { signal } = controller;
    requestComparison(request, signal)
      .then((result) => {
        if (signal.aborted) return;
        show(result);
        seek(request.mode === "branch" ? request.at : 0);
        pick(-1);
        choose("");
        save(remember(request));
      })
      .catch((error: Error) => {
        if (!signal.aborted) fail(error.message);
      })
      .finally(() => {
        if (!signal.aborted) loading(false);
      });
    return () => controller.abort();
  }, [request]);
  useEffect(() => {
    if (!playing || t >= 480) return;
    const id = setTimeout(() => seek((v) => Math.min(480, v + speed / 10)), 100);
    return () => clearTimeout(id);
  }, [playing, speed, t]);
  function preset(mode: string, kind: number) {
    const c = { ...initial, mode, kind };
    set(c);
    run(c);
  }
  function jump(v: number) {
    play(false);
    seek(v);
    pick(-1);
  }
  const a = data?.left.events.filter((e) => e.t <= t) ?? [],
    b = data?.right.events.filter((e) => e.t <= t) ?? [];
  const scores = data?.right.scores.filter((s) => s.t <= t) ?? [];
  const selected = scores[index] ?? scores.at(-1);
  const event = data?.event;
  const branch = data?.mode === "branch";
  const left = branch
    ? t < event!.start_min
      ? "共同滚动计划"
      : "锁定执行中任务 · FCFS 重派"
    : "先到先服务";
  function download() {
    const url = URL.createObjectURL(
      new Blob(
        [
          JSON.stringify({
            minute: t,
            experiment,
            request,
            leftKpi: metrics(a),
            rightKpi: metrics(b),
            units: ["平均延误分钟", "平均等待分钟", "完成项数", "单任务千瓦时"],
            ...data,
          }),
        ],
        { type: "application/json" },
      ),
    );
    const el = document.createElement("a");
    el.href = url;
    el.download = data!.sid + "-双算法对比.json";
    el.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return (
    <div className={stage ? "duel showStage" : command ? "duel command" : "duel"}>
      {command && (
        <div className="exHero">
          <div>
            <div className="exEyebrow">港区运行 · 双轨回放</div>
            <h2>指挥中心</h2>
          </div>
          <Space wrap>
            <Button aria-expanded={configure} onClick={() => setConfigure(!configure)}>
              {configure ? "收起参数" : "调整实验条件"}
            </Button>
            <Button
              onClick={() => {
                if (document.fullscreenElement) void document.exitFullscreen();
                else if (!document.documentElement.requestFullscreen) fail("此环境无法进入全屏");
                else
                  void document.documentElement
                    .requestFullscreen()
                    ?.catch(() => fail("此环境无法进入全屏"));
              }}
            >
              切换全屏
            </Button>
            <Link to="/compare?show=1">比赛演示</Link>
          </Space>
        </div>
      )}
      {stage && (
        <div className="exLine exStage">
          <b>S006 · 比赛演示</b>
          <Button disabled={busy} onClick={() => preset("dual", -1)}>
            双算法同场
          </Button>
          <Button disabled={busy} onClick={() => preset("branch", 1)}>
            突增 5 项急单
          </Button>
          <Button disabled={busy} onClick={() => preset("branch", 0)}>
            C03 停运
          </Button>
          <Button disabled={!data || busy} onClick={() => jump(480)}>
            一键看结果
          </Button>
          <Button
            disabled={busy}
            onClick={() => {
              jump(0);
              show(undefined);
              set(initial);
              choose("");
              fail("");
            }}
          >
            恢复初始状态
          </Button>
          <Link to="/overview">工程总览</Link>
          <Link to="/compare">退出演示</Link>
        </div>
      )}
      <header hidden={stage || !configure}>
        {!command && (
          <>
            <h2>双算法对比</h2>
            <Link to="/command/">指挥中心</Link>
          </>
        )}
        <Tag color="cyan">独立仿真 · 不写入调度历史</Tag>
        <Select
          placeholder="最近实验 · 重新计算"
          style={{ width: 235 }}
          value={null}
          disabled={busy}
          options={history.map((h, i) => ({
            value: i,
            label:
              h.sid +
              " · " +
              (h.mode === "dual" ? "双算法" : "重排") +
              " · " +
              (labels[h.kind] || "无扰动") +
              " " +
              h.at,
          }))}
          onChange={(i) => {
            const c = history[Number(i)]!;
            set(c);
            void run(c);
          }}
        />
      </header>
      <section hidden={stage || !configure}>
        <Space wrap>
          <Segmented
            disabled={busy}
            options={[
              { label: "双算法同场", value: "dual" },
              { label: "突发重排分析", value: "branch" },
            ]}
            value={cfg.mode}
            onChange={(mode) =>
              set({
                ...cfg,
                mode,
                kind: mode === "branch" && cfg.kind < 0 ? 1 : cfg.kind,
              })
            }
          />
          <Select
            aria-label="场景"
            value={cfg.sid}
            onChange={(sid) => set({ ...cfg, sid })}
            options={Array.from({ length: 30 }, (_, i) => ({
              value: "S" + String(i + 1).padStart(3, "0"),
            }))}
          />
          种子{" "}
          <InputNumber
            min={0}
            max={2147483647}
            precision={0}
            value={cfg.seed}
            onChange={(v) => set({ ...cfg, seed: v ?? 42 })}
          />
          <Select
            aria-label="事件"
            value={cfg.kind}
            style={{ width: 178 }}
            onChange={(kind) => set({ ...cfg, kind })}
            options={["无扰动", ...labels]
              .map((label, i) => ({ label, value: i - 1 }))
              .filter((o) => cfg.mode === "dual" || o.value >= 0)}
          />
          {cfg.kind >= 0 && (
            <>
              第{" "}
              <InputNumber
                min={1}
                max={450}
                precision={0}
                value={cfg.at}
                onChange={(v) => set({ ...cfg, at: v ?? 130 })}
              />{" "}
              分钟
            </>
          )}
          {cfg.kind === 1 && (
            <>
              新增{" "}
              <InputNumber
                min={1}
                max={12}
                precision={0}
                value={cfg.count}
                onChange={(v) => set({ ...cfg, count: v ?? 5 })}
              />{" "}
              项
            </>
          )}
          {cfg.kind === 0 && (
            <Select
              value={cfg.charger}
              options={[1, 2, 3].map((value) => ({
                value,
                label: "C0" + value,
              }))}
              onChange={(charger) => set({ ...cfg, charger })}
            />
          )}
          <Button type="primary" loading={busy} onClick={() => void run(cfg)}>
            生成同步对比
          </Button>
        </Space>
        <p>
          {cfg.mode === "dual"
            ? "从开班起采用不同算法，共用场景、种子和突发事件。"
            : "双方先执行同一滚动计划并校验事件前轨迹。可见范围为当前时刻后 20 分钟。事件生效及资源恢复时锁定执行中与在途任务，回收未开工计划，左侧先到先服务，右侧滚动择优。"}{" "}
          修改参数后点击生成。先计算完整班次，再同步回放。
        </p>
      </section>
      {error && (
        <Alert type="error" title={error} action={<Button onClick={() => run(cfg)}>重试</Button>} />
      )}
      {busy && (
        <section role="status">
          正在计算独立班次…{" "}
          <Button
            onClick={() => {
              submit(null);
              loading(false);
            }}
          >
            取消计算
          </Button>
        </section>
      )}
      {!data ? (
        !busy && (
          <section>
            <h3>推荐演练 · S006 船舶集中到港</h3>
            {stage ? (
              "点击上方按钮进入演练，选择「突增 5 项急单」查看派单变化。"
            ) : (
              <>
                点击「生成同步对比」，跳到第 130 分钟观察 5 项急单的分配，再查看班末指标和评分依据。
              </>
            )}
          </section>
        )
      ) : (
        <>
          <section>
            <Space wrap>
              <b>
                当前引擎重算 · v{data.version} · {data.sid} · 种子 {data.seed} ·{" "}
                {branch ? "突发重排" : "双算法同场"}
              </b>
              <Button
                type="primary"
                onClick={() => {
                  if (t >= 480) seek(0);
                  play(t >= 480 || !playing);
                }}
              >
                {playing && t < 480 ? "暂停" : "播放"}
              </Button>
              <Select
                value={speed}
                options={[1, 5, 10, 30].map((value) => ({
                  value,
                  label: value + " 分钟/秒",
                }))}
                onChange={rate}
              />
              <Button onClick={() => jump(0)}>重置</Button>
              <Button
                onClick={() =>
                  jump(
                    Math.min(
                      480,
                      ...[...data.left.events, ...data.right.events]
                        .filter((e) => e.t > t)
                        .map((e) => e.t),
                    ),
                  )
                }
              >
                下一事件
              </Button>
              {event && <Button onClick={() => jump(event.start_min)}>跳至突发事件</Button>}
              <Button onClick={() => jump(480)}>班末结果</Button>
              <Button onClick={download}>导出 JSON</Button>
              <Segmented
                options={["平面", "轴测"]}
                value={tilt ? "轴测" : "平面"}
                onChange={(v) => view(v === "轴测")}
              />
            </Space>
            <div style={{ display: "flex", alignItems: "center", gap: 24 }}>
              <b>{t.toFixed(1)} / 480 分钟</b>
              <Slider
                style={{ flex: 1 }}
                max={480}
                step={0.1}
                value={t}
                onChange={jump}
                marks={event ? { [event.start_min]: "▼" } : {}}
              />
            </div>
            {event && (
              <Tag color="orange">
                {t < event.start_min
                  ? "待生效"
                  : t < event.start_min + event.duration_min
                    ? "生效中"
                    : "已结束"}{" "}
                · 第 {event.start_min} 分钟 ·{" "}
                {event.event_type === "urgent_task_surge"
                  ? "新增 " + event.magnitude + " 项急单"
                  : event.event_type === "travel_time_surge"
                    ? "路程耗时 × " + event.magnitude
                    : event.target_id +
                      (event.event_type === "charger_outage" ? " 停运" : " 延误")}{" "}
                · 持续 {fmt(event.duration_min)} 分钟
              </Tag>
            )}
          </section>
          {event?.event_type === "urgent_task_surge" && t >= event.start_min && (
            <Urgent eventId={event.event_id} a={a} b={b} total={event.magnitude} branch={branch} />
          )}
          {command && (
            <CommandTools
              run={data}
              t={t}
              jump={jump}
              focus={focus}
              choose={choose}
              split={split}
              toggle={() => toggle(!split)}
              rotate={(d) => rotate((v) => v + d)}
              zoom={(d) => magnify((v) => Math.max(0.6, Math.min(2.4, v + d)))}
            />
          )}
          <div
            className="maps yard-maps"
            style={split ? undefined : { gridTemplateColumns: "1fr" }}
          >
            {split && (
              <MapView
                {...{ data, t, focus, choose, tilt, angle, zoom, command }}
                events={a}
                title={left}
                color="#386ab1"
              />
            )}
            <MapView
              {...{ data, t, focus, choose, tilt, angle, zoom, command }}
              events={b}
              title="20 分钟滚动启发式"
              color="#048575"
            />
          </div>
          <Indicators a={a} b={b} final={t === 480} />
          {command && (
            <>
              <div className="maps">
                <section>
                  <AuditLog side={data.left} label="左侧" t={t} />
                </section>
                <section>
                  <AuditLog side={data.right} label="右侧" t={t} />
                </section>
              </div>
              <Savings a={costInputs(a)} b={costInputs(b)} minute={t} />
            </>
          )}
          <div className="exLine">
            <b>追踪范围</b>
            <Segmented
              value={traceLeft ? "left" : "right"}
              options={[
                { label: "左侧对照", value: "left" },
                { label: "右侧滚动", value: "right" },
              ]}
              onChange={(value) => traceSide(value === "left")}
            />
          </div>
          <Trace
            key={traceLeft ? "left" : "right"}
            events={traceLeft ? traceEvents(a, data.left) : traceEvents(b, data.right)}
            scores={traceLeft ? data.left.scores.filter((s) => s.t <= t) : scores}
          />
          <Trends a={a} b={b} t={t} at={event?.start_min} />
          <small>
            蓝色为左侧对照，绿色为右侧滚动。延误和耗电按已完成任务平均，耗电包含任务关联空驶，等待按已开始充电次数平均。途中样本可能不同，班末仅判定本次实验。地图按行程时间沿路径插值。
          </small>
          {event && t >= event.start_min && (
            <Card size="small" title="突发事件 · 处理轨迹与派单变更">
              {branch
                ? "已核验事件前轨迹一致。"
                : "两种算法从开班就有差异，单独验证重排效果请选「突发重排分析」。"}
              <p>
                第 {event.start_min} 分钟生效 →
                {[data.left, data.right].map((s, i) => {
                  const timing = s.timings.find((v) => v[0] === event.start_min);
                  return (
                    <Tag key={i}>
                      {i ? "右" : "左"}侧{" "}
                      {timing
                        ? timing[1] + " 条决策 · 仿真步耗时 " + timing[2] + " ms"
                        : "等待记录"}
                    </Tag>
                  );
                })}{" "}
                → 第 {fmt(event.start_min + event.duration_min)} 分钟预计结束
              </p>
              {changes(data, t)}
            </Card>
          )}
          <Card size="small" title="滚动启发式 · 实际决策评分分解">
            <Select
              showSearch
              style={{ width: "100%", maxWidth: 540, marginBottom: 12 }}
              value={selected ? scores.indexOf(selected) : undefined}
              options={scores.map((s, i) => ({
                value: i,
                label:
                  "第 " + s.t + " 分钟 · " + s.options[0]!.task + " → " + s.options[0]!.vehicle,
              }))}
              onChange={pick}
            />
            {selected && (
              <>
                <ScoreTable options={selected.options} />
                {command && <ScoreExercise key={selected.seq} option={selected.options[0]!} />}
              </>
            )}
          </Card>
        </>
      )}
    </div>
  );
}
