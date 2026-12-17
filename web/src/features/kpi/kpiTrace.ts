import type * as echarts from "echarts/core";

import type { KpiEventRef, KpiSummary, RunKpiResponse } from "@/shared/api/client";

export interface KpiCardItem {
  key: string;
  label: string;
  valueText: string;
  subtitle: string;
  baselineDelta: string | null;
  statusColor: string;
  refCategory: string;
  refs: readonly KpiEventRef[];
}

export const LOAD_REGIME_LABELS: Record<string, string> = {
  normal: "常规负荷 (Normal)",
  peak: "高峰负荷 (Peak)",
  stress: "压力负荷 (Stress)",
};

export const POLICY_LABELS: Record<string, string> = {
  fcfs_baseline: "FCFS 固定基线",
  rolling_heuristic: "20m 滚动启发式",
  joint_rolling: "联合滚动调度",
  cpsat_rolling: "CP-SAT 滚动协同",
  rl_policy: "MAPPO 强化学习",
};

function formatDelta(
  current: number,
  baseline: number | undefined,
  unit: string,
  higherIsBetter: boolean,
  digits = 1,
): string | null {
  if (baseline === undefined) return null;
  const diff = current - baseline;
  if (Math.abs(diff) < 1e-9) {
    return `持平 ${diff.toFixed(digits)}${unit}`;
  }
  const sign = diff > 0 ? "+" : "";
  const good = higherIsBetter ? diff > 0 : diff < 0;
  return `${good ? "优" : "劣"} ${sign}${diff.toFixed(digits)}${unit}`;
}

/** Build clickable KPI card view models linked directly to backend `event_refs`. */
export function buildKpiCards(kpi: RunKpiResponse): KpiCardItem[] {
  const s: KpiSummary = kpi.summary;
  const b = kpi.baseline ?? undefined;
  const refs = kpi.event_refs;

  return [
    {
      key: "on_time",
      label: "准时完成率",
      valueText: `${s.on_time_completion_rate_pct.toFixed(1)}%`,
      subtitle: `${s.on_time_tasks} / ${s.task_count} 项准时`,
      baselineDelta: formatDelta(
        s.on_time_completion_rate_pct,
        b?.on_time_completion_rate_pct,
        " pp",
        true,
        1,
      ),
      statusColor: s.on_time_completion_rate_pct >= 85 ? "#16A34A" : "#D97706",
      refCategory: "on_time_tasks",
      refs: refs.on_time_tasks ?? [],
    },
    {
      key: "completed",
      label: "任务完成数",
      valueText: `${s.completed_tasks} / ${s.task_count}`,
      subtitle: `完成率 ${s.completion_rate_pct.toFixed(1)}% · 未指派 ${s.unassigned_tasks}`,
      baselineDelta: formatDelta(s.completed_tasks, b?.completed_tasks, " 项", true, 0),
      statusColor: s.unassigned_tasks === 0 ? "#2563EB" : "#DC2626",
      refCategory: "completed_tasks",
      refs: refs.completed_tasks ?? [],
    },
    {
      key: "tardiness",
      label: "平均 / P90 逾期",
      valueText: `${s.mean_tardiness_min.toFixed(2)}m`,
      subtitle: `P90 ${s.p90_tardiness_min.toFixed(2)}m`,
      baselineDelta: formatDelta(s.mean_tardiness_min, b?.mean_tardiness_min, "m", false, 2),
      statusColor: s.mean_tardiness_min <= 3 ? "#0D9488" : "#D97706",
      refCategory: "tardiness",
      refs: refs.tardiness ?? [],
    },
    {
      key: "charging",
      label: "充电会话与排队",
      valueText: `${s.charging_sessions} 次`,
      subtitle: `平均等待 ${s.mean_charge_wait_min_per_session.toFixed(2)}m · 峰值 ${s.peak_charge_power_kw.toFixed(0)} kW`,
      baselineDelta: formatDelta(
        s.mean_charge_wait_min_per_session,
        b?.mean_charge_wait_min_per_session,
        "m",
        false,
        2,
      ),
      statusColor: "#0EA5E9",
      refCategory: "charging_sessions",
      refs: refs.charging_sessions ?? [],
    },
    {
      key: "energy",
      label: "单任务能耗与电费",
      valueText: `${s.energy_per_completed_task_kwh.toFixed(2)} kWh`,
      subtitle: `总耗电 ${s.total_energy_used_kwh.toFixed(1)} kWh · 电费 ¥${s.energy_cost.toFixed(1)}`,
      baselineDelta: formatDelta(
        s.energy_per_completed_task_kwh,
        b?.energy_per_completed_task_kwh,
        " kWh",
        false,
        2,
      ),
      statusColor: "#059669",
      refCategory: "energy",
      refs: refs.energy ?? [],
    },
    {
      key: "safety",
      label: "安全余量与质量治理",
      valueText: `${s.reserve_violations} 违规`,
      subtitle: `质量处理 ${s.quality_handling_rate_pct.toFixed(0)}% · 重排 P95 ${s.replan_latency_ms.p95?.toFixed(1) ?? "-"} ms`,
      baselineDelta: null,
      statusColor: s.reserve_violations === 0 ? "#16A34A" : "#DC2626",
      refCategory: s.reserve_violations > 0 ? "reserve_violations" : "quality_handling",
      refs:
        s.reserve_violations > 0
          ? (refs.reserve_violations ?? [])
          : (refs.quality_handling ?? refs.disturbances ?? []),
    },
  ];
}

interface BaselineMetricMeta {
  axisUnit: string;
  deltaUnit: string;
  directionNote: string;
  higherIsBetter: boolean;
  current: (s: KpiSummary) => number;
  baseline: (s: KpiSummary) => number;
  denominator: (s: KpiSummary) => string;
}

/** Per-metric scale, improvement direction, delta unit, and denominator for the baseline chart tooltip. */
const BASELINE_TOOLTIP_META: Record<string, BaselineMetricMeta> = {
  准时完成率: {
    axisUnit: "%",
    deltaUnit: "pp",
    directionNote: "越高越优",
    higherIsBetter: true,
    current: (s) => s.on_time_completion_rate_pct,
    baseline: (s) => s.on_time_completion_rate_pct,
    denominator: (s) => `${s.task_count} 项任务（准时 ${s.on_time_tasks}）`,
  },
  完成率: {
    axisUnit: "%",
    deltaUnit: "pp",
    directionNote: "越高越优",
    higherIsBetter: true,
    current: (s) => s.completion_rate_pct,
    baseline: (s) => s.completion_rate_pct,
    denominator: (s) => `${s.task_count} 项任务（完成 ${s.completed_tasks}）`,
  },
  平均逾期: {
    axisUnit: "min",
    deltaUnit: "min",
    directionNote: "越低越优",
    higherIsBetter: false,
    current: (s) => s.mean_tardiness_min,
    baseline: (s) => s.mean_tardiness_min,
    denominator: (s) => `${s.task_count} 项任务`,
  },
  单次充电排队: {
    axisUnit: "min",
    deltaUnit: "min",
    directionNote: "越低越优",
    higherIsBetter: false,
    current: (s) => s.mean_charge_wait_min_per_session,
    baseline: (s) => s.mean_charge_wait_min_per_session,
    denominator: (s) => `${s.charging_sessions} 次充电会话`,
  },
  单任务能耗: {
    axisUnit: "kWh",
    deltaUnit: "kWh",
    directionNote: "越低越优",
    higherIsBetter: false,
    current: (s) => s.energy_per_completed_task_kwh,
    baseline: (s) => s.energy_per_completed_task_kwh,
    denominator: (s) => `${s.completed_tasks} 项已完成任务`,
  },
};

function deltaDirectionLabel(
  current: number,
  baseline: number | undefined,
  unit: string,
  higherIsBetter: boolean,
  digits = 2,
): string {
  if (baseline === undefined) return "无基线对比";
  const diff = current - baseline;
  if (Math.abs(diff) < 1e-9) return `持平 (0 ${unit})`;
  const good = higherIsBetter ? diff > 0 : diff < 0;
  const sign = diff > 0 ? "+" : "";
  return `${good ? "优" : "劣"} (${sign}${diff.toFixed(digits)} ${unit})`;
}

/** Build ECharts baseline comparison separated by unit scale (%, min, kWh) to prevent cross-unit distortion. */
export function buildBaselineChartOption(
  summary: KpiSummary,
  baseline: KpiSummary | null,
): echarts.EChartsCoreOption {
  const pctCategories = ["准时完成率", "完成率"];
  const timeCategories = ["平均逾期", "单次充电排队"];
  const energyCategories = ["单任务能耗"];

  const curPct = [
    Number(summary.on_time_completion_rate_pct.toFixed(2)),
    Number(summary.completion_rate_pct.toFixed(2)),
  ];
  const basePct = baseline
    ? [
        Number(baseline.on_time_completion_rate_pct.toFixed(2)),
        Number(baseline.completion_rate_pct.toFixed(2)),
      ]
    : [];

  const curTime = [
    Number(summary.mean_tardiness_min.toFixed(2)),
    Number(summary.mean_charge_wait_min_per_session.toFixed(2)),
  ];
  const baseTime = baseline
    ? [
        Number(baseline.mean_tardiness_min.toFixed(2)),
        Number(baseline.mean_charge_wait_min_per_session.toFixed(2)),
      ]
    : [];

  const curEnergy = [Number(summary.energy_per_completed_task_kwh.toFixed(2))];
  const baseEnergy = baseline ? [Number(baseline.energy_per_completed_task_kwh.toFixed(2))] : [];

  const tooltipFormatter = (params: unknown) => {
    const list = Array.isArray(params) ? params : [params];
    const first = list[0] as { name?: string } | undefined;
    const name = first?.name ?? "";
    const meta = BASELINE_TOOLTIP_META[name];
    if (!meta) {
      return list
        .map((item) => {
          const p = item as { seriesName?: string; value?: number };
          return `${p.seriesName ?? ""}: ${p.value ?? "-"}`;
        })
        .join("<br/>");
    }
    const curVal = meta.current(summary);
    const baseVal = baseline ? meta.baseline(baseline) : undefined;
    const delta = deltaDirectionLabel(curVal, baseVal, meta.deltaUnit, meta.higherIsBetter, 2);
    return [
      `<b>${name} (${meta.axisUnit})</b> · ${meta.directionNote} · 分母 ${meta.denominator(summary)}`,
      `当前运行：${curVal.toFixed(2)} ${meta.axisUnit}${baseline ? ` · 基线：${baseVal!.toFixed(2)} ${meta.axisUnit} · ${delta}` : ""}`,
    ].join("<br/>");
  };

  const currentStyle = { color: "#0EA5E9", borderRadius: [4, 4, 0, 0] };
  const baselineStyle = { color: "#94A3B8", borderRadius: [4, 4, 0, 0] };

  return {
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, formatter: tooltipFormatter },
    legend: {
      top: 2,
      data: baseline ? ["当前运行", "FCFS 固定基线"] : ["当前运行"],
    },
    grid: [
      { left: "5%", width: "30%", top: 44, bottom: 28 },
      { left: "44%", width: "31%", top: 44, bottom: 28 },
      { left: "82%", width: "16%", top: 44, bottom: 28 },
    ],
    xAxis: [
      { type: "category", gridIndex: 0, data: pctCategories, axisLabel: { fontSize: 11 } },
      { type: "category", gridIndex: 1, data: timeCategories, axisLabel: { fontSize: 11 } },
      { type: "category", gridIndex: 2, data: energyCategories, axisLabel: { fontSize: 11 } },
    ],
    yAxis: [
      { type: "value", gridIndex: 0, name: "百分率 (%)", min: 0, max: 100 },
      { type: "value", gridIndex: 1, name: "时长 (min)", min: 0 },
      { type: "value", gridIndex: 2, name: "能耗 (kWh)", min: 0 },
    ],
    series: [
      {
        name: "当前运行",
        type: "bar",
        xAxisIndex: 0,
        yAxisIndex: 0,
        barMaxWidth: 24,
        itemStyle: currentStyle,
        data: curPct,
      },
      {
        name: "当前运行",
        type: "bar",
        xAxisIndex: 1,
        yAxisIndex: 1,
        barMaxWidth: 24,
        itemStyle: currentStyle,
        data: curTime,
      },
      {
        name: "当前运行",
        type: "bar",
        xAxisIndex: 2,
        yAxisIndex: 2,
        barMaxWidth: 24,
        itemStyle: currentStyle,
        data: curEnergy,
      },
      ...(baseline
        ? [
            {
              name: "FCFS 固定基线",
              type: "bar",
              xAxisIndex: 0,
              yAxisIndex: 0,
              barMaxWidth: 24,
              itemStyle: baselineStyle,
              data: basePct,
            },
            {
              name: "FCFS 固定基线",
              type: "bar",
              xAxisIndex: 1,
              yAxisIndex: 1,
              barMaxWidth: 24,
              itemStyle: baselineStyle,
              data: baseTime,
            },
            {
              name: "FCFS 固定基线",
              type: "bar",
              xAxisIndex: 2,
              yAxisIndex: 2,
              barMaxWidth: 24,
              itemStyle: baselineStyle,
              data: baseEnergy,
            },
          ]
        : []),
    ],
  };
}
