import { useState, useEffect } from "react";
import { Link } from "react-router";
import { Button, Select, Segmented, Tag } from "antd";
import { usePageTitle } from "@/shared/usePageTitle";
import { pairs, archiveUrl } from "@/features/lab/archive";
import "./exhibit.css";
const names = ["平均延误", "充电等待", "单任务耗电", "准时完成率", "完成量"];
const units = ["分钟/单", "分钟/次", "kWh/单", "%", "项"];
const fmt = (x: number) => Number(x.toFixed(2)).toString();
const load: Record<string, string> = {
  normal: "常规",
  peak: "高峰",
  stress: "压力",
};
export default function Overview() {
  usePageTitle("工程总览");
  const [group, setGroup] = useState("all"),
    [metric, setMetric] = useState(0),
    [filter, select] = useState("全部");
  useEffect(() => {
    if (location.hash) document.getElementById("analysis")?.scrollIntoView();
  }, []);
  const rows = pairs.filter((x) => group === "all" || x.group === group);
  const m = (i: number, k: "a" | "b") =>
    rows.reduce((s, r) => s + r[k][i]!, 0) / (i === 4 ? 1 : rows.length);
  const delta = (x: (typeof pairs)[number]) =>
    (x.a[metric]! - x.b[metric]!) * (metric < 3 ? 1 : -1);
  const verdict = (d: number) => (Math.abs(d) < 1e-6 ? "持平" : d > 0 ? "改善" : "退步");
  const sorted = [...rows].sort((a, b) => delta(a) - delta(b));
  const view = sorted.filter((x) => filter === "全部" || verdict(delta(x)) === filter);
  const gain = (i: number) => (100 * (m(i, "a") - m(i, "b"))) / m(i, "a");
  const worst = sorted[0]!;
  return (
    <div className="expo">
      <div className="exHero">
        <div>
          <div className="exEyebrow">工程总览 / 运筹优化 × 港区电动集卡</div>
          <h2>工程总览</h2>
          <p>在任务时窗、车辆电量和有限桩位的约束下，帮助调度员减少迟交和等桩。</p>
          <Link to="/compare?show=1">
            <Button size="large" type="primary">
              进入比赛演示 →
            </Button>
          </Link>

          <Link to="/">
            <Button size="large">打开调度台</Button>
          </Link>
        </div>
        <div className="exProof">
          标准场景 · 存档实验
          <div className="pair-count">
            {rows.length} <small>组配对</small>
          </div>
          先到先服务 → 滚动启发式
          <br />
          两侧完成 {m(4, "a")} / {m(4, "b")} 项
        </div>
      </div>
      <div className="exLine">
        <b>工程目标验收</b>
        <Segmented
          value={group}
          onChange={setGroup}
          options={[
            { label: "全部负荷", value: "all" },
            ...Object.entries(load).map(([value, label]) => ({ value, label })),
          ]}
        />
        <Tag color={m(4, "b") >= m(4, "a") ? "green" : "orange"}>
          完成量不降 · {m(4, "b") >= m(4, "a") ? "通过" : "未通过"}
        </Tag>
      </div>
      <div className="exGrid">
        {names.slice(0, 4).map((n, i) => (
          <button
            key={n}
            onClick={() => {
              setMetric(i);
              select("全部");
              document.getElementById("analysis")?.scrollIntoView();
            }}
          >
            {n} · {units[i]}
            <strong>
              {i === 3
                ? fmt(m(i, "b")) + "%"
                : m(i, "a") === 0
                  ? "—"
                  : (gain(i) >= 0 ? "↓ " : "↑ ") + fmt(Math.abs(gain(i))) + "%"}
            </strong>
            {fmt(m(i, "a"))} → {fmt(m(i, "b"))}
            <div className="exBar">
              <i
                style={{
                  width: (100 * m(i, "b")) / Math.max(m(i, "b"), m(i, "a"), 0.001) + "%",
                }}
              />
            </div>
            {i < 2
              ? "降幅 ≥ " +
                [15, 25][i] +
                "% · " +
                (!m(i, "a") ? "待核验" : gain(i) >= [15, 25][i]! ? "通过" : "未通过")
              : i === 2
                ? "按耗电量统计，未折算电费"
                : "按各场景准时率取平均"}
          </button>
        ))}
      </div>
      <div className="exBox" id="analysis">
        <div className="exLine">
          <h3>策略适用性与反例分析</h3>
          <Select
            value={metric}
            onChange={setMetric}
            options={names.map((label, value) => ({ label, value }))}
            style={{ width: 148 }}
          />
          <Segmented
            value={filter}
            onChange={select}
            options={["全部", "改善", "持平", "退步"].map((value) => ({
              value,
              label:
                value +
                " " +
                rows.filter((x) => value === "全部" || verdict(delta(x)) === value).length,
            }))}
          />
          <a href={archiveUrl} download>
            下载原始明细
          </a>
        </div>
        <p>
          {delta(worst) < -1e-6 ? (
            <>
              重点复核 <b>{worst.id}</b> · {names[metric]}从 {fmt(worst.a[metric]!)} 变为{" "}
              {fmt(worst.b[metric]!)} {units[metric]}
              。建议对照其他指标评估取舍，单项均值改善不代表每个班次都更好。
            </>
          ) : (
            "当前分组该指标没有退步场景。"
          )}{" "}
        </p>
        <div style={{ maxHeight: 355, overflow: "auto" }}>
          <table>
            <thead>
              <tr>
                {[
                  "场景",
                  "负荷",
                  "种子",
                  "先到先服务",
                  "滚动启发式",
                  "改善量 · " + (metric === 3 ? "百分点" : units[metric]),
                  "判定",
                  "",
                ].map((x) => (
                  <th key={x}>{x}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {view.map((x) => (
                <tr key={x.id}>
                  <td>
                    <b>{x.id}</b>
                  </td>
                  <td>{load[x.group]}</td>
                  <td>{x.seed}</td>
                  <td>{fmt(x.a[metric]!)}</td>
                  <td>{fmt(x.b[metric]!)}</td>
                  <td>{fmt(delta(x))}</td>
                  <td>
                    <Tag
                      color={delta(x) < -1e-6 ? "volcano" : delta(x) > 1e-6 ? "green" : "default"}
                    >
                      {verdict(delta(x))}
                    </Tag>
                  </td>
                  <td>
                    <Link to={"/compare?case=" + x.id + "&seed=" + x.seed}>当前引擎重算 →</Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {!view.length && <p>该条件下没有场景。</p>}
        </div>
        <p>
          数据来自 base-30
          存档，每组共用场景与种子。除完成量求和外，其余取场景均值。改善量为正表示更好，准时率差值按百分点计。重算采用当前引擎，独立于历史报告。
        </p>
      </div>
    </div>
  );
}
