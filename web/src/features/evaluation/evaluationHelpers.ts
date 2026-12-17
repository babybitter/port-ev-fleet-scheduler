import type { ScenarioSummary } from "@/shared/api/client";

export interface PolicyOptionMeta {
  id: string;
  label: string;
  summary: string;
}

export const EVALUATION_POLICIES: readonly PolicyOptionMeta[] = [
  { id: "fcfs_baseline", label: "固定基线 (fcfs_baseline)", summary: "按释放顺序贪心排班" },
  {
    id: "rolling_heuristic",
    label: "滚动启发式 (rolling_heuristic)",
    summary: "20 分钟前瞻滚动派单",
  },
  { id: "joint_rolling", label: "联合滚动 (joint_rolling)", summary: "结合充电插件回退链协同" },
  { id: "cpsat_rolling", label: "CP-SAT 联合 (cpsat_rolling)", summary: "约束规划与超时自动回退" },
  { id: "rl_policy", label: "强化学习 (rl_policy)", summary: "MAPPO 策略推理 (<20ms)" },
];

export interface PairedDeltaRow {
  pair: string;
  group: string;
  metric: string;
  label: string;
  unit: string;
  mean: number;
  p90: number;
  min: number;
  max: number;
  n: number;
  unfavorable: boolean;
}

const CORE_PAIRED_METRICS: Array<{ key: string; label: string; unit: string }> = [
  { key: "on_time_completion_rate_pct", label: "准时完成率", unit: "%" },
  { key: "mean_tardiness_min", label: "平均逾期", unit: "分钟" },
  { key: "p90_tardiness_min", label: "高分位逾期 (P90)", unit: "分钟" },
  { key: "energy_per_completed_task_kwh", label: "单任务耗电量", unit: "kWh" },
  { key: "mean_charge_wait_min_per_session", label: "单次充电排队", unit: "分钟" },
];

const POLICY_SHORT_LEGEND: Record<string, string> = {
  fcfs_baseline: "先到先服务（基础对照）",
  rolling_heuristic: "20 分钟滚动启发式",
  joint_rolling: "联合滚动调度",
  cpsat_rolling: "CP-SAT 联合优化",
  rl_policy: "强化学习调度（MAPPO）",
};

const HIGHER_IS_BETTER_METRICS = new Set([
  "on_time_completion_rate_pct",
  "completion_rate_pct",
  "vehicle_utilization_pct",
  "quality_handling_rate_pct",
]);

export function isHigherBetterMetric(metricKey: string): boolean {
  return HIGHER_IS_BETTER_METRICS.has(metricKey);
}

export function regimeLabelZh(group: string): string {
  if (group === "all") return "全部";
  if (group === "normal") return "常规负荷";
  if (group === "peak") return "高峰负荷";
  if (group === "stress") return "压力负荷";
  return group;
}

/** Filter scenario IDs belonging to a load regime (`all` returns every scenario ID). */
export function scenariosForRegime(
  scenarios: readonly ScenarioSummary[],
  regime: "all" | "normal" | "peak" | "stress",
): string[] {
  if (regime === "all") {
    return scenarios.map((s) => s.scenario_id);
  }
  return scenarios.filter((s) => s.load_regime === regime).map((s) => s.scenario_id);
}

/** Flatten paired_delta report entries into table rows across all groups. */
export function extractPairedDeltaRows(
  pairedDelta: Record<string, unknown> | undefined,
): PairedDeltaRow[] {
  if (!pairedDelta) return [];
  const rows: PairedDeltaRow[] = [];
  for (const [pair, rawPayload] of Object.entries(pairedDelta)) {
    const payload = rawPayload as Record<string, unknown>;
    const appendBlock = (group: string, block: Record<string, unknown>) => {
      for (const meta of CORE_PAIRED_METRICS) {
        const entry = block[meta.key] as
          { mean: number; p90: number; min: number; max: number; n: number } | undefined;
        if (!entry) continue;
        rows.push({
          pair,
          group,
          metric: meta.key,
          label: meta.label,
          unit: meta.unit,
          mean: entry.mean,
          p90: entry.p90,
          min: entry.min,
          max: entry.max,
          n: entry.n,
          unfavorable: HIGHER_IS_BETTER_METRICS.has(meta.key) ? entry.mean < 0 : entry.mean > 0,
        });
      }
    };
    appendBlock("all", payload);
    const byGroup = (payload.by_group ?? {}) as Record<string, Record<string, unknown>>;
    for (const [grp, block] of Object.entries(byGroup)) {
      appendBlock(grp, block);
    }
  }
  return rows;
}

/** Build ECharts grouped bar option comparing policies across load regimes for one KPI metric.
 * Missing or unparticipated regime-policy cells stay `null` (never filled with fake 0) while genuine 0 is preserved.
 */
export function buildRegimeComparisonOption(
  groups: Record<string, { scenarios: number; metrics: Record<string, Record<string, number>> }>,
  policies: readonly string[],
  metricKey: string,
  metricLabel: string,
) {
  const regimes = ["normal", "peak", "stress", "all"];
  const labels = regimes.map((r) => {
    const count = groups[r]?.scenarios;
    const suffix = count !== undefined ? ` (n=${count})` : "";
    return `${regimeLabelZh(r)}${suffix}`;
  });
  return {
    tooltip: { trigger: "axis" as const },
    legend: { top: 4 },
    grid: { left: 48, right: 20, top: 34, bottom: 28 },
    xAxis: { type: "category" as const, data: labels },
    yAxis: { type: "value" as const, name: metricLabel },
    series: policies.map((pol) => ({
      name: POLICY_SHORT_LEGEND[pol] ?? pol,
      type: "bar" as const,
      data: regimes.map((r) => {
        const val = groups[r]?.metrics?.[pol]?.[metricKey];
        return val !== undefined && val !== null && Number.isFinite(val)
          ? Number(val.toFixed(2))
          : null;
      }),
    })),
  };
}
