import { policyLabel } from "@/shared/labels";
import { isHigherBetterMetric, regimeLabelZh, type PairedDeltaRow } from "./evaluationHelpers";
import { describeCost, experiment } from "@/features/lab/economics";

const metrics = {
  on_time_completion_rate_pct: "准时率",
  mean_tardiness_min: "延误",
  mean_charge_wait_min_per_session: "等桩",
  energy_per_completed_task_kwh: "单任务耗电",
  completion_rate_pct: "完成率",
  reserve_violations: "安全余量违规",
  energy_cost: "电费",
  unassigned_tasks: "未派单",
};
export function checkTrials(csv: string, baseline: string, candidate: string, expected: number) {
  const [head, ...lines] = csv.trim().split(/\r?\n/);
  const keys = head!.split(",");
  const sample = (policy: string) => {
    const rows = new Map<string, number[]>();
    for (const line of lines) {
      const cells = line.split(",");
      const value = (k: string) => cells[keys.indexOf(k)]?.trim();
      if (value("policy_id") !== policy) continue;
      const id = value("scenario_id") + " / " + value("seed");
      const numbers = Object.keys(metrics).map((k) => Number(value(k) || NaN));
      if (
        !value("scenario_id") ||
        !value("seed") ||
        rows.has(id) ||
        !numbers.every(Number.isFinite)
      )
        throw Error("明细缺少有效指标或存在重复样本");
      rows.set(id, numbers);
    }
    return rows;
  };
  const a = sample(baseline),
    b = sample(candidate);
  if (!a.size || a.size !== expected || a.size !== b.size || [...a.keys()].some((id) => !b.has(id)))
    throw Error("场景、种子或样本量不匹配，暂停导出");
  const issues: string[] = [];
  for (const [id, baselineValues] of a) {
    const values = b.get(id)!;
    const worse = Object.entries(metrics).flatMap(([k, label], i) => {
      const delta = values[i]! - baselineValues[i]!;
      const higher = isHigherBetterMetric(k);
      if ((higher ? -delta : delta) > 1e-8) return [label + (higher ? "下降" : "增加")];
      return (k === "reserve_violations" || k === "unassigned_tasks") && values[i]! > 0
        ? [label]
        : [];
    });
    if (worse.length) issues.push(id + " · " + worse.join("、"));
  }
  return { issues, keys: [...a.keys()] };
}
export type Review = ReturnType<typeof checkTrials>;
export function reportLines(
  job: string,
  suite: string,
  baseline: string,
  candidate: string,
  rows: PairedDeltaRow[],
  review: Review,
  source: string,
) {
  return [
    "班次评估 / " + suite,
    "作业编号 " + job,
    "对照 " + policyLabel(baseline) + "   ·   候选 " + policyLabel(candidate),
    "候选减对照，百分比差值按百分点计。有效配对 " + review.keys.length + " 组。",
    "#分组指标与配对差值",
    ...rows.map(
      (r) =>
        (r.unfavorable ? "!" : "") +
        regimeLabelZh(r.group) +
        "  ·  " +
        r.label +
        "   Δ " +
        r.mean.toFixed(3) +
        " " +
        (r.unit === "%" ? "百分点" : r.unit) +
        "     P90 " +
        r.p90.toFixed(3) +
        "     n=" +
        r.n +
        (r.unfavorable ? "   退步" : ""),
    ),
    "#退化与异常场景",
    ...(review.issues.length
      ? review.issues.map((v) => "!" + v)
      : ["本次配对未发现退化或安全余量异常。"]),
    "#实际节费实验结论（独立资料）",
    experiment.source,
    "电费 " +
      describeCost(experiment.electricity) +
      "   ·   综合成本 " +
      describeCost(experiment.total),
    "本作业按充电会话与时段电价计费，不能代替指挥中心实验明细。",
    "#复现信息",
    source,
    ...review.keys,
  ];
}
