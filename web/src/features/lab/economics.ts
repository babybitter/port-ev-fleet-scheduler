/** Only matched, approved records belong here. Archive measurements never depend on controls. */
export type CostPair = { baseline: number; candidate: number };
export type SavingsRecord = {
  source: string;
  version: string | null;
  conditions: string | null;
  electricity: CostPair | null;
  total: CostPair | null;
  parameters: readonly number[] | null;
  missing: string[];
};
export const experiment: SavingsRecord = {
  source: "2026-12-20 项目负责人确认指挥中心实际节费实验结论",
  version: null,
  conditions: null,
  electricity: null,
  total: null,
  parameters: null,
  missing: [
    "实验版本、日期及报告或明细编号",
    "对照和候选策略、场景、种子、扰动、任务集合、完成量、班次与样本量",
    "计费电量、分时价格、初末 SOC 处理",
    "等桩与违约计价规则、单位",
    "两侧电费与综合成本原值、差额、比例、精度及覆盖期",
  ],
};
export function savings(pair: CostPair) {
  const amount = pair.baseline - pair.candidate;
  return { amount, rate: pair.baseline === 0 ? null : (amount * 100) / pair.baseline };
}
export function describeCost(pair: CostPair | null) {
  if (!pair) return "金额待同步";
  const { amount, rate } = savings(pair);
  const verb = amount === 0 ? "持平" : amount > 0 ? "节省" : "增加";
  const display = (x: number) =>
    x !== 0 && Math.abs(x) < 0.005 ? "<0.005" : Math.abs(x).toFixed(2);
  return (
    verb +
    " " +
    display(amount) +
    " 元 · " +
    (rate === null ? "基线为零，比例不可计算" : display(rate) + "%")
  );
}
export const fields = [
  ["平均电价（元/kWh）", 0, 100],
  ["等桩成本（元/车时）", 0, 100000],
  ["每日班次", 1, 3],
  ["年运营天数", 1, 366],
  ["排放因子（kg CO₂/kWh）", 0, 10],
  ["延误违约金（元/分钟）", 0, 10000],
] as const;
export function estimate(a: CostInputs, b: CostInputs, values: string[], minute: number) {
  const n = values.map(Number);
  const invalid = fields.findIndex(
    ([, min, max], i) =>
      !values[i]?.trim() ||
      !Number.isFinite(n[i]) ||
      n[i]! < min ||
      n[i]! > max ||
      (min === 1 && !Number.isInteger(n[i])),
  );
  if (invalid >= 0) return { error: fields[invalid]![0] + " 超出范围或格式错误" };
  if (minute < 480) return { error: "班次未结束，请先定位班末。" };
  if (!a.ids || !b.ids || a.ids !== b.ids)
    return { error: "双方完成任务集合不同或为空，暂停测算。" };
  const [price, wait, shifts, days, carbon, penalty] = n as [
    number,
    number,
    number,
    number,
    number,
    number,
  ];
  const bill = (x: CostInputs) => x.energy * price + x.hours * wait + x.delay * penalty;
  const electricity = { baseline: a.energy * price, candidate: b.energy * price };
  const total = { baseline: bill(a), candidate: bill(b) };
  return {
    electricity,
    total,
    annual: savings(total).amount * shifts * days,
    emissions: (a.energy - b.energy) * carbon * shifts * days,
  };
}
export type CostInputs = { ids: string; energy: number; hours: number; delay: number };
