import type * as echarts from "echarts/core";

import type { KpiEventRef, KpiSummary, RunKpiResponse } from "@/shared/api/client";
import { LOAD_REGIME_ZH, POLICY_LABEL_MAP } from "@/shared/labels";

export interface KpiCardItem {
  key: string;
  label: string;
  tooltip: string;
  valueText: string;
  subtitle: string;
  baselineDelta: string | null;
  statusColor: string;
  refCategory: string;
  refs: readonly KpiEventRef[];
}

export const LOAD_REGIME_LABELS: Record<string, string> = LOAD_REGIME_ZH;

export const POLICY_LABELS: Record<string, string> = POLICY_LABEL_MAP;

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
      tooltip: "在截止时间前完成的任务占全部任务的比例，越高越好。",
      valueText: `${s.on_time_completion_rate_pct.toFixed(1)}%`,
      subtitle: `${s.on_time_tasks} / ${s.task_count} 项准时`,
      baselineDelta: formatDelta(
        s.on_time_completion_rate_pct,
        b?.on_time_completion_rate_pct,
        " 个百分点",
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
      tooltip: "已完成任务数占本班次总任务数的比例；未分配表示当前暂无满足电量或时间条件的车辆。",
      valueText: `${s.completed_tasks} / ${s.task_count}`,
      subtitle: `完成率 ${s.completion_rate_pct.toFixed(1)}% · 未分配 ${s.unassigned_tasks} 项`,
      baselineDelta: formatDelta(s.completed_tasks, b?.completed_tasks, " 项", true, 0),
      statusColor: s.unassigned_tasks === 0 ? "#2563EB" : "#DC2626",
      refCategory: "completed_tasks",
      refs: refs.completed_tasks ?? [],
    },
    {
      key: "tardiness",
      label: "平均 / 高分位逾期",
      tooltip:
        "任务超出截止时间的平均延迟时长；高分位逾期（P90）表示 90% 的任务逾期不超过该值，越低越好。",
      valueText: `${s.mean_tardiness_min.toFixed(2)} 分钟`,
      subtitle: `高分位逾期（P90）${s.p90_tardiness_min.toFixed(2)} 分钟`,
      baselineDelta: formatDelta(s.mean_tardiness_min, b?.mean_tardiness_min, " 分钟", false, 2),
      statusColor: s.mean_tardiness_min <= 3 ? "#0D9488" : "#D97706",
      refCategory: "tardiness",
      refs: refs.tardiness ?? [],
    },
    {
      key: "charging",
      label: "充电次数与排队",
      tooltip: "本班次累计充电次数、每次充电平均排队等待时间，以及站点同时充电的最高功率（kW）。",
      valueText: `${s.charging_sessions} 次`,
      subtitle: `平均等待 ${s.mean_charge_wait_min_per_session.toFixed(2)} 分钟 · 最高功率 ${s.peak_charge_power_kw.toFixed(0)} kW`,
      baselineDelta: formatDelta(
        s.mean_charge_wait_min_per_session,
        b?.mean_charge_wait_min_per_session,
        " 分钟",
        false,
        2,
      ),
      statusColor: "#0EA5E9",
      refCategory: "charging_sessions",
      refs: refs.charging_sessions ?? [],
    },
    {
      key: "energy",
      label: "单任务耗电与电费",
      tooltip: "平均完成一项运输任务消耗的电量（kWh，即度），以及按分时电价计算的总充电费用。",
      valueText: `${s.energy_per_completed_task_kwh.toFixed(2)} kWh`,
      subtitle: `总耗电 ${s.total_energy_used_kwh.toFixed(1)} kWh（度）· 电费 ¥${s.energy_cost.toFixed(1)}`,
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
      label: "安全余量与数据质量",
      tooltip:
        "监测车辆电量是否低于最低安全余量红线，以及缺失、跳变、过时等异常数据的正确处理比例。",
      valueText: `${s.reserve_violations} 次违规`,
      subtitle: `异常处理率 ${s.quality_handling_rate_pct.toFixed(0)}% · 调度响应 P95 ${s.replan_latency_ms.p95?.toFixed(1) ?? "-"} ms`,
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
    deltaUnit: "个百分点",
    directionNote: "越高越好",
    higherIsBetter: true,
    current: (s) => s.on_time_completion_rate_pct,
    baseline: (s) => s.on_time_completion_rate_pct,
    denominator: (s) => `${s.task_count} 项任务（准时 ${s.on_time_tasks} 项）`,
  },
  任务完成率: {
    axisUnit: "%",
    deltaUnit: "个百分点",
    directionNote: "越高越好",
    higherIsBetter: true,
    current: (s) => s.completion_rate_pct,
    baseline: (s) => s.completion_rate_pct,
    denominator: (s) => `${s.task_count} 项任务（完成 ${s.completed_tasks} 项）`,
  },
  平均逾期: {
    axisUnit: "分钟",
    deltaUnit: "分钟",
    directionNote: "越低越好",
    higherIsBetter: false,
    current: (s) => s.mean_tardiness_min,
    baseline: (s) => s.mean_tardiness_min,
    denominator: (s) => `${s.task_count} 项任务`,
  },
  单次充电排队: {
    axisUnit: "分钟",
    deltaUnit: "分钟",
    directionNote: "越低越好",
    higherIsBetter: false,
    current: (s) => s.mean_charge_wait_min_per_session,
    baseline: (s) => s.mean_charge_wait_min_per_session,
    denominator: (s) => `${s.charging_sessions} 次充电`,
  },
  单任务耗电量: {
    axisUnit: "kWh",
    deltaUnit: "kWh",
    directionNote: "越低越好",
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
  if (baseline === undefined) return "无基础方案对比";
  const diff = current - baseline;
  if (Math.abs(diff) < 1e-9) return `持平 (0 ${unit})`;
  const good = higherIsBetter ? diff > 0 : diff < 0;
  const sign = diff > 0 ? "+" : "";
  return `${good ? "优于基础方案" : "劣于基础方案"} (${sign}${diff.toFixed(digits)} ${unit})`;
}

/** Build ECharts baseline comparison separated by unit scale (%, min, kWh) to prevent cross-unit distortion. */
export function buildBaselineChartOption(
  summary: KpiSummary,
  baseline: KpiSummary | null,
): echarts.EChartsCoreOption {
  const pctCategories = ["准时完成率", "任务完成率"];
  const timeCategories = ["平均逾期", "单次充电排队"];
  const energyCategories = ["单任务耗电量"];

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
      `<b>${name} (${meta.axisUnit})</b> · ${meta.directionNote} · 统计范围：${meta.denominator(summary)}`,
      `当前方案：${curVal.toFixed(2)} ${meta.axisUnit}${baseline ? ` · 基础方案：${baseVal!.toFixed(2)} ${meta.axisUnit} · ${delta}` : ""}`,
    ].join("<br/>");
  };

  const currentStyle = { color: "#0EA5E9", borderRadius: [4, 4, 0, 0] };
  const baselineStyle = { color: "#94A3B8", borderRadius: [4, 4, 0, 0] };

  return {
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" }, formatter: tooltipFormatter },
    legend: {
      top: 0,
      itemGap: 16,
      data: baseline ? ["当前方案", "基础对照方案（先到先服务）"] : ["当前方案"],
    },
    grid: [
      { left: "6%", width: "27%", top: 62, bottom: 28 },
      { left: "43%", width: "28%", top: 62, bottom: 28 },
      { left: "80%", width: "15%", top: 62, bottom: 28 },
    ],
    xAxis: [
      { type: "category", gridIndex: 0, data: pctCategories, axisLabel: { fontSize: 11 } },
      { type: "category", gridIndex: 1, data: timeCategories, axisLabel: { fontSize: 11 } },
      { type: "category", gridIndex: 2, data: energyCategories, axisLabel: { fontSize: 11 } },
    ],
    yAxis: [
      {
        type: "value",
        gridIndex: 0,
        name: "比例 (%)",
        nameTextStyle: { align: "left", fontSize: 11 },
        min: 0,
        max: 100,
      },
      {
        type: "value",
        gridIndex: 1,
        name: "时长 (分钟)",
        nameTextStyle: { align: "left", fontSize: 11 },
        min: 0,
      },
      {
        type: "value",
        gridIndex: 2,
        name: "耗电量 (kWh)",
        nameTextStyle: { align: "left", fontSize: 11 },
        min: 0,
      },
    ],
    series: [
      {
        name: "当前方案",
        type: "bar",
        xAxisIndex: 0,
        yAxisIndex: 0,
        barMaxWidth: 24,
        itemStyle: currentStyle,
        data: curPct,
      },
      {
        name: "当前方案",
        type: "bar",
        xAxisIndex: 1,
        yAxisIndex: 1,
        barMaxWidth: 24,
        itemStyle: currentStyle,
        data: curTime,
      },
      {
        name: "当前方案",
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
              name: "基础对照方案（先到先服务）",
              type: "bar",
              xAxisIndex: 0,
              yAxisIndex: 0,
              barMaxWidth: 24,
              itemStyle: baselineStyle,
              data: basePct,
            },
            {
              name: "基础对照方案（先到先服务）",
              type: "bar",
              xAxisIndex: 1,
              yAxisIndex: 1,
              barMaxWidth: 24,
              itemStyle: baselineStyle,
              data: baseTime,
            },
            {
              name: "基础对照方案（先到先服务）",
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
