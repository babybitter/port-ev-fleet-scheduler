import type {
  ChargingPlanOutput,
  ChargingPlanSession,
  ConfigVersionResponse,
  ObjectiveWeightsItem,
  RunStateResponse,
  Scenario,
  TariffPeriodItem,
} from "@/shared/api/client";
import type { ChargingProblem } from "@/shared/api/generated/charging-problem.v1";

import type { ChargingConfigDraft } from "./configValidation";

export type TariffPeriodType = TariffPeriodItem["period_type"];

export interface TariffTemplate {
  id: string;
  label: string;
  description: string;
  shiftLengthMin: number;
  periods: TariffPeriodItem[];
}

export const PERIOD_TYPE_META: Record<
  TariffPeriodType,
  { label: string; color: string; defaultPrice: number }
> = {
  valley: { label: "谷段", color: "#52c41a", defaultPrice: 0.42 },
  flat: { label: "平段", color: "#1677ff", defaultPrice: 0.85 },
  peak: { label: "峰段", color: "#fa8c16", defaultPrice: 1.35 },
  sharp: { label: "尖峰", color: "#f5222d", defaultPrice: 1.68 },
};

export const TARIFF_TEMPLATES: readonly TariffTemplate[] = [
  {
    id: "shift_tou",
    label: "8h 班次峰谷平",
    description: "0–3h 谷段 0.42 · 3–6h 平段 0.85 · 6–8h 峰段 1.35 元/kWh",
    shiftLengthMin: 480,
    periods: [
      { seq: 0, start_min: 0, end_min: 180, price_per_kwh: 0.42, period_type: "valley" },
      { seq: 1, start_min: 180, end_min: 360, price_per_kwh: 0.85, period_type: "flat" },
      { seq: 2, start_min: 360, end_min: 480, price_per_kwh: 1.35, period_type: "peak" },
    ],
  },
  {
    id: "daily_24h_tou",
    label: "24h 工业峰谷平",
    description: "00–08 谷 · 08–16 平 · 16–20 峰 · 20–24 平",
    shiftLengthMin: 1440,
    periods: [
      { seq: 0, start_min: 0, end_min: 480, price_per_kwh: 0.38, period_type: "valley" },
      { seq: 1, start_min: 480, end_min: 960, price_per_kwh: 0.82, period_type: "flat" },
      { seq: 2, start_min: 960, end_min: 1200, price_per_kwh: 1.32, period_type: "peak" },
      { seq: 3, start_min: 1200, end_min: 1440, price_per_kwh: 0.82, period_type: "flat" },
    ],
  },
  {
    id: "flat_rate",
    label: "全平价基准",
    description: "全时段统一 0.75 元/kWh",
    shiftLengthMin: 480,
    periods: [{ seq: 0, start_min: 0, end_min: 480, price_per_kwh: 0.75, period_type: "flat" }],
  },
];

export interface WeightPreset {
  id: string;
  label: string;
  description: string;
  weights: Required<ObjectiveWeightsItem>;
}

export const WEIGHT_PRESETS: readonly WeightPreset[] = [
  {
    id: "balanced",
    label: "均衡调度",
    description: "兼顾任务准时、电费削峰与排队等待",
    weights: {
      tardiness: 10,
      queue_wait: 2,
      energy: 1.5,
      unfinished: 50,
      reserve_penalty: 100,
      energy_cost: 1.0,
      peak_power: 0.5,
      plan_deviation: 0.5,
    },
  },
  {
    id: "punctuality",
    label: "准时优先",
    description: "强化逾期与未完成惩罚，优先保障任务按期完成",
    weights: {
      tardiness: 25,
      queue_wait: 1.5,
      energy: 1.0,
      unfinished: 100,
      reserve_penalty: 120,
      energy_cost: 0.4,
      peak_power: 0.2,
      plan_deviation: 0.5,
    },
  },
  {
    id: "cost_peak",
    label: "电费与削峰优先",
    description: "优先避峰就谷并压低站级峰值功率",
    weights: {
      tardiness: 6,
      queue_wait: 1.5,
      energy: 2.0,
      unfinished: 40,
      reserve_penalty: 100,
      energy_cost: 5.0,
      peak_power: 3.0,
      plan_deviation: 0.3,
    },
  },
  {
    id: "low_wait",
    label: "少排队优先",
    description: "优先分散充电时段以减少集卡排队等待",
    weights: {
      tardiness: 10,
      queue_wait: 12,
      energy: 1.5,
      unfinished: 50,
      reserve_penalty: 100,
      energy_cost: 0.8,
      peak_power: 1.2,
      plan_deviation: 1.0,
    },
  },
];

export interface WeightFieldMeta {
  key: keyof Required<ObjectiveWeightsItem>;
  label: string;
  description?: string;
  min: number;
  max: number;
  step: number;
  chargingRelevant: boolean;
}

export const WEIGHT_FIELDS: readonly WeightFieldMeta[] = [
  {
    key: "tardiness",
    label: "任务逾期权重",
    description: "调高后更优先按时完成充电，减少车辆晚点。",
    min: 0,
    max: 50,
    step: 0.5,
    chargingRelevant: false,
  },
  {
    key: "queue_wait",
    label: "充电排队权重",
    description: "调高后优先错峰分散充电，减少车辆排队等待。",
    min: 0,
    max: 30,
    step: 0.5,
    chargingRelevant: true,
  },
  {
    key: "energy",
    label: "单位耗电权重",
    description: "调高后更注重减少车辆行驶与作业总耗电量。",
    min: 0,
    max: 20,
    step: 0.5,
    chargingRelevant: false,
  },
  {
    key: "unfinished",
    label: "未完成任务惩罚",
    description: "调高后更严格避免任务未分配或遗漏。",
    min: 0,
    max: 200,
    step: 5,
    chargingRelevant: false,
  },
  {
    key: "reserve_penalty",
    label: "安全余量惩罚",
    description: "调高后更严格防止车辆电量逼近或低于安全下限。",
    min: 0,
    max: 200,
    step: 5,
    chargingRelevant: false,
  },
  {
    key: "energy_cost",
    label: "分时电费权重",
    description: "调高后优先安排在低谷、低价时段充电以节省电费。",
    min: 0,
    max: 20,
    step: 0.2,
    chargingRelevant: true,
  },
  {
    key: "peak_power",
    label: "峰值功率权重",
    description: "调高后尽量错开多车同时充电，压低站点最高负荷。",
    min: 0,
    max: 15,
    step: 0.1,
    chargingRelevant: true,
  },
  {
    key: "plan_deviation",
    label: "计划偏离权重",
    description: "调高后临时重排时尽量保持原有安排，减少变动幅度。",
    min: 0,
    max: 10,
    step: 0.1,
    chargingRelevant: true,
  },
];

/** Format shift minutes as HH:MM (480 -> 08:00, 1440 -> 24:00). */
export function formatShiftClock(minutes: number): string {
  const clamped = Math.max(0, Math.round(minutes));
  const hh = Math.floor(clamped / 60);
  const mm = clamped % 60;
  return `${String(hh).padStart(2, "0")}:${String(mm).padStart(2, "0")}`;
}

/** Look up the active TOU tariff price at `minute`, falling back to the last period or 0.75. */
export function tariffPriceAtMin(tariff: readonly TariffPeriodItem[], minute: number): number {
  for (const p of tariff) {
    if (minute >= p.start_min && minute < p.end_min) {
      return p.price_per_kwh;
    }
  }
  const last = tariff[tariff.length - 1];
  return last ? last.price_per_kwh : 0.75;
}

export interface HourlyTariffRow {
  hour: number;
  label: string;
  startMin: number;
  endMin: number;
  inShift: boolean;
  pricePerKwh: number;
  periodType: TariffPeriodType;
}

/** Project a tariff schedule onto a 24-hour (00:00–23:00) hourly editing grid. */
export function build24HourTariffGrid(
  tariff: readonly TariffPeriodItem[],
  shiftLengthMin: number,
): HourlyTariffRow[] {
  return Array.from({ length: 24 }, (_, hour) => {
    const startMin = hour * 60;
    const midMin = startMin + 30;
    const matched = tariff.find((p) => midMin >= p.start_min && midMin < p.end_min);
    return {
      hour,
      label: `${String(hour).padStart(2, "0")}:00–${String(hour + 1).padStart(2, "0")}:00`,
      startMin,
      endMin: startMin + 60,
      inShift: startMin < shiftLengthMin,
      pricePerKwh: matched ? matched.price_per_kwh : 0.75,
      periodType: matched ? matched.period_type : "flat",
    };
  });
}

/** Update one tariff period immutably by index. */
export function updateTariffPeriodAt(
  tariff: readonly TariffPeriodItem[],
  idx: number,
  patch: Partial<TariffPeriodItem>,
): TariffPeriodItem[] {
  return tariff.map((item, i) => (i === idx ? { ...item, ...patch } : item));
}

/** Update one hour in the 24-hour grid, extending shift_length_min if the hour lies beyond it. */
export function applyHourlyTariffEdit(
  tariff: readonly TariffPeriodItem[],
  shiftLengthMin: number,
  hour: number,
  patch: { price_per_kwh?: number; period_type?: TariffPeriodType },
): { tariff: TariffPeriodItem[]; shiftLengthMin: number } {
  const nextShift = Math.max(shiftLengthMin, (hour + 1) * 60);
  const grid = build24HourTariffGrid(tariff, nextShift);
  const target = grid[hour];
  if (!target) {
    return { tariff: [...tariff], shiftLengthMin: nextShift };
  }
  const updatedGrid = grid.map((row, idx) =>
    idx === hour
      ? {
          ...row,
          pricePerKwh: patch.price_per_kwh ?? row.pricePerKwh,
          periodType: patch.period_type ?? row.periodType,
        }
      : row,
  );

  // Keep only hours inside the active shift and merge contiguous identical segments.
  const activeHours = updatedGrid.filter((r) => r.startMin < nextShift);
  const merged: TariffPeriodItem[] = [];
  for (const row of activeHours) {
    const endMin = Math.min(row.endMin, nextShift);
    const prev = merged[merged.length - 1];
    if (
      prev &&
      prev.period_type === row.periodType &&
      Math.abs(prev.price_per_kwh - row.pricePerKwh) < 1e-6
    ) {
      prev.end_min = endMin;
    } else {
      merged.push({
        seq: merged.length,
        start_min: row.startMin,
        end_min: endMin,
        price_per_kwh: row.pricePerKwh,
        period_type: row.periodType,
      });
    }
  }
  return { tariff: merged, shiftLengthMin: nextShift };
}

export interface PlaygroundBuildOptions {
  algorithm: "auto" | "heuristic" | "milp_pulp" | "cpsat";
  timeLimitMs: number;
  seed: number;
  slotMin: number;
}

/** Strip config-only fields (like `seq`) to match strict `charging-problem.v1` tariff periods. */
export function toProblemTariff(tariff: readonly TariffPeriodItem[]): ChargingProblem["tariff"] {
  return tariff.map((t) => ({
    start_min: t.start_min,
    end_min: t.end_min,
    price_per_kwh: t.price_per_kwh,
    period_type: t.period_type,
  }));
}

/** Built-in valid charging problem sample aligned with scenario S003 physical parameters. */
export function createSampleChargingProblem(
  draft: Pick<ChargingConfigDraft, "tariff" | "weights">,
  options: PlaygroundBuildOptions,
): ChargingProblem {
  return {
    request_id: `REQ-PLAY-${options.seed}`,
    scenario_id: "S003",
    horizon: { start_min: 90, end_min: 480, slot_min: options.slotMin },
    vehicles: [
      {
        vehicle_id: "S003-V01",
        node_id: "N06",
        free_from_min: 90,
        free_to_min: null,
        battery_capacity_kwh: 137.4,
        soc_pct: 23.75,
        reserve_soc_pct: 15.0,
        target_soc_pct: 80.0,
        empty_kwh_per_km: 2.4,
        max_charge_rate_kw: 60.0,
        energy_need_kwh: 69.7,
        need_by_min: 220,
        quality_status: "valid",
      },
      {
        vehicle_id: "S003-V02",
        node_id: "N00",
        free_from_min: 95,
        free_to_min: null,
        battery_capacity_kwh: 137.4,
        soc_pct: 31.0,
        reserve_soc_pct: 15.0,
        target_soc_pct: 80.0,
        empty_kwh_per_km: 2.4,
        max_charge_rate_kw: 60.0,
        energy_need_kwh: 58.0,
        need_by_min: 260,
        quality_status: "valid",
      },
      {
        vehicle_id: "S003-V03",
        node_id: "N11",
        free_from_min: 120,
        free_to_min: null,
        battery_capacity_kwh: 137.4,
        soc_pct: 28.5,
        reserve_soc_pct: 15.0,
        target_soc_pct: 80.0,
        empty_kwh_per_km: 2.4,
        max_charge_rate_kw: 60.0,
        energy_need_kwh: 62.5,
        need_by_min: 340,
        quality_status: "valid",
      },
      {
        vehicle_id: "S003-V04",
        node_id: "N06",
        free_from_min: 150,
        free_to_min: null,
        battery_capacity_kwh: 137.4,
        soc_pct: 35.0,
        reserve_soc_pct: 15.0,
        target_soc_pct: 80.0,
        empty_kwh_per_km: 2.4,
        max_charge_rate_kw: 60.0,
        energy_need_kwh: 54.0,
        need_by_min: 400,
        quality_status: "valid",
      },
    ],
    chargers: [
      {
        charger_id: "S003-C01",
        node_id: "N00",
        power_kw: 60.0,
        status: "available",
        available_from_min: 0,
        available_to_min: 480,
        outages: [],
        bookings: [{ vehicle_id: "S003-V05", start_min: 90, end_min: 130 }],
      },
      {
        charger_id: "S003-C02",
        node_id: "N06",
        power_kw: 60.0,
        status: "available",
        available_from_min: 0,
        available_to_min: 480,
        outages: [],
        bookings: [],
      },
      {
        charger_id: "S003-C03",
        node_id: "N11",
        power_kw: 60.0,
        status: "out_of_service",
        available_from_min: 0,
        available_to_min: 480,
        outages: [{ start_min: 120, end_min: 185 }],
        bookings: [],
      },
    ],
    station: { station_id: "S003-ST01", max_power_kw: 180.0, base_load_kw: [] },
    tariff: toProblemTariff(draft.tariff),
    options: {
      algorithm: options.algorithm,
      time_limit_ms: options.timeLimitMs,
      seed: options.seed,
      plugin_options: {},
      max_alternatives: 1,
      weights: {
        tardiness: draft.weights.tardiness,
        queue_wait: draft.weights.queue_wait,
        energy_cost: draft.weights.energy_cost,
        peak_power: draft.weights.peak_power,
        plan_deviation: draft.weights.plan_deviation,
      },
    },
  };
}

/** Assemble a ChargingProblem from a real persisted scenario + current tariff & weights draft. */
export function buildProblemFromScenario(
  scenario: Scenario,
  draft: Pick<ChargingConfigDraft, "tariff" | "weights">,
  options: PlaygroundBuildOptions,
): ChargingProblem {
  const startMin = 90;
  const endMin = Math.min(480, draft.tariff[draft.tariff.length - 1]?.end_min ?? 480);
  const vehicles = scenario.vehicles.slice(0, 6).map((v, idx) => {
    const socPct = Math.max(v.reserve_soc_pct + 6, 22 + ((idx * 7) % 20));
    const targetSoc = Math.min(90, Math.max(socPct + 25, 80));
    const energyNeed = Math.round(((targetSoc - socPct) / 100) * v.battery_capacity_kwh * 10) / 10;
    return {
      vehicle_id: v.vehicle_id,
      node_id: v.initial_node,
      free_from_min: startMin + idx * 15,
      free_to_min: null,
      battery_capacity_kwh: v.battery_capacity_kwh,
      soc_pct: Math.round(socPct * 100) / 100,
      reserve_soc_pct: v.reserve_soc_pct,
      target_soc_pct: targetSoc,
      empty_kwh_per_km: v.empty_kwh_per_km,
      max_charge_rate_kw: 60,
      energy_need_kwh: Math.max(15, energyNeed),
      need_by_min: Math.min(endMin - 15, startMin + 130 + idx * 30),
      quality_status: "valid" as const,
    };
  });

  const chargers = scenario.chargers.map((c, idx) => ({
    charger_id: c.charger_id,
    node_id: c.node_id,
    power_kw: c.power_kw,
    status: "available" as const,
    available_from_min: c.available_from_min,
    available_to_min: c.available_to_min,
    outages: [],
    bookings:
      idx === 0 && vehicles[0]
        ? [{ vehicle_id: vehicles[0].vehicle_id, start_min: startMin, end_min: startMin + 30 }]
        : [],
  }));

  const firstStation = scenario.stations[0];

  return {
    request_id: `REQ-${scenario.scenario_id}-${options.seed}`,
    scenario_id: scenario.scenario_id,
    horizon: {
      start_min: startMin,
      end_min: Math.max(startMin + 120, endMin),
      slot_min: options.slotMin,
    },
    vehicles,
    chargers,
    station: {
      station_id: firstStation?.station_id ?? `${scenario.scenario_id}-ST01`,
      max_power_kw: firstStation?.max_power_kw ?? 180,
      base_load_kw: [],
    },
    tariff: toProblemTariff(draft.tariff),
    options: {
      algorithm: options.algorithm,
      time_limit_ms: options.timeLimitMs,
      seed: options.seed,
      plugin_options: {},
      max_alternatives: 1,
      weights: {
        tardiness: draft.weights.tardiness,
        queue_wait: draft.weights.queue_wait,
        energy_cost: draft.weights.energy_cost,
        peak_power: draft.weights.peak_power,
        plan_deviation: draft.weights.plan_deviation,
      },
    },
  };
}

/** Assemble a ChargingProblem from a live/historical run's committed state read model. */
export function buildProblemFromRunState(
  scenario: Scenario,
  runId: string,
  state: RunStateResponse,
  draft: Pick<ChargingConfigDraft, "shift_length_min" | "tariff" | "weights">,
  options: PlaygroundBuildOptions,
): ChargingProblem {
  const startMin = Math.max(0, Math.round(state.sim_time_min));
  const endMin = Math.max(startMin + 120, Math.min(480, draft.shift_length_min));
  const scenarioVehMap = new Map(scenario.vehicles.map((v) => [v.vehicle_id, v]));
  const activeReservations = state.reservations.filter((r) => r.status === "active");
  const bookedChargers = new Map<
    string,
    Array<{ vehicle_id: string; start_min: number; end_min: number }>
  >();
  for (const r of activeReservations) {
    const list = bookedChargers.get(r.charger_id) ?? [];
    list.push({
      vehicle_id: r.vehicle_id,
      start_min: r.start_min,
      end_min: r.end_min,
    });
    bookedChargers.set(r.charger_id, list);
  }

  const candidateVehicles: ChargingProblem["vehicles"] = state.vehicles
    .filter((v) => v.soc_pct < 75)
    .slice(0, 6)
    .map((v) => {
      const meta = scenarioVehMap.get(v.vehicle_id);
      const cap = meta?.battery_capacity_kwh ?? 137.4;
      const reserve = meta?.reserve_soc_pct ?? 15;
      const target = Math.min(90, Math.max(80, v.soc_pct + 35));
      const need = Math.max(15, Math.round(((target - v.soc_pct) / 100) * cap * 10) / 10);
      const freeAt = Math.max(startMin, v.free_from_min);
      return {
        vehicle_id: v.vehicle_id,
        node_id: v.node_id ?? meta?.initial_node ?? "N00",
        free_from_min: Math.min(endMin - 30, freeAt),
        free_to_min: null,
        battery_capacity_kwh: cap,
        soc_pct: v.soc_pct,
        reserve_soc_pct: reserve,
        target_soc_pct: target,
        empty_kwh_per_km: meta?.empty_kwh_per_km ?? 2.4,
        max_charge_rate_kw: 60,
        energy_need_kwh: need,
        need_by_min: Math.min(endMin - 10, freeAt + 150),
        quality_status:
          v.quality_status === "missing_soc" ||
          v.quality_status === "soc_outlier" ||
          v.quality_status === "stale"
            ? v.quality_status
            : ("valid" as "valid" | "missing_soc" | "soc_outlier" | "stale"),
      };
    });

  const vehicles =
    candidateVehicles.length > 0
      ? candidateVehicles
      : buildProblemFromScenario(scenario, draft, options).vehicles;

  const chargers = scenario.chargers.map((c) => ({
    charger_id: c.charger_id,
    node_id: c.node_id,
    power_kw: c.power_kw,
    status: "available" as const,
    available_from_min: 0,
    available_to_min: endMin,
    outages: [],
    bookings: bookedChargers.get(c.charger_id) ?? [],
  }));

  const firstStation = scenario.stations[0];
  return {
    request_id: `REQ-${runId}-${startMin}m`,
    scenario_id: scenario.scenario_id,
    run_id: runId,
    horizon: { start_min: startMin, end_min: endMin, slot_min: options.slotMin },
    vehicles,
    chargers,
    station: {
      station_id: firstStation?.station_id ?? `${scenario.scenario_id}-ST01`,
      max_power_kw: firstStation?.max_power_kw ?? 180,
      base_load_kw: [],
    },
    tariff: toProblemTariff(draft.tariff),
    options: {
      algorithm: options.algorithm,
      time_limit_ms: options.timeLimitMs,
      seed: options.seed,
      plugin_options: {},
      max_alternatives: 1,
      weights: {
        tardiness: draft.weights.tardiness,
        queue_wait: draft.weights.queue_wait,
        energy_cost: draft.weights.energy_cost,
        peak_power: draft.weights.peak_power,
        plan_deviation: draft.weights.plan_deviation,
      },
    },
  };
}

export type SessionDiffKind = "added" | "removed" | "changed" | "unchanged";

export interface SessionDiffItem {
  vehicleId: string;
  kind: SessionDiffKind;
  before: ChargingPlanSession | null;
  after: ChargingPlanSession | null;
  changes: string[];
}

export interface MetricDiffItem {
  key: string;
  label: string;
  unit: string;
  before: number;
  after: number;
  delta: number;
  lowerIsBetter: boolean;
  trend: "improved" | "worsened" | "unchanged";
}

export interface PlanDiffSummary {
  hasBaseline: boolean;
  metrics: MetricDiffItem[];
  sessions: SessionDiffItem[];
  addedRejected: string[];
  removedRejected: string[];
}

function sessionsDiffer(a: ChargingPlanSession, b: ChargingPlanSession): string[] {
  const notes: string[] = [];
  if (a.charger_id !== b.charger_id) {
    notes.push(`桩 ${a.charger_id} → ${b.charger_id}`);
  }
  if (Math.abs(a.start_min - b.start_min) > 1e-3 || Math.abs(a.end_min - b.end_min) > 1e-3) {
    notes.push(
      `时段 ${formatShiftClock(a.start_min)}–${formatShiftClock(a.end_min)} → ${formatShiftClock(b.start_min)}–${formatShiftClock(b.end_min)}`,
    );
  }
  if (Math.abs(a.energy_kwh - b.energy_kwh) > 0.05) {
    notes.push(`电量 ${a.energy_kwh.toFixed(1)} → ${b.energy_kwh.toFixed(1)} kWh`);
  }
  if (Math.abs(a.wait_min - b.wait_min) > 0.05) {
    notes.push(`等待 ${a.wait_min.toFixed(1)} → ${b.wait_min.toFixed(1)} min`);
  }
  return notes;
}

/** Compute metric, session, and rejection diffs between a baseline plan and the current plan. */
export function diffChargingPlans(
  baseline: ChargingPlanOutput | null,
  current: ChargingPlanOutput,
): PlanDiffSummary {
  const beforeMetrics = baseline?.metrics ?? {
    total_energy_kwh: 0,
    energy_cost: 0,
    peak_power_kw: 0,
    total_wait_min: 0,
    reserve_violations: 0,
  };
  const curMetrics = current.metrics;

  const makeMetric = (
    key: string,
    label: string,
    unit: string,
    before: number,
    after: number,
    lowerIsBetter: boolean,
  ): MetricDiffItem => {
    const delta = Math.round((after - before) * 1000) / 1000;
    const trend =
      !baseline || Math.abs(delta) < 1e-4
        ? "unchanged"
        : (lowerIsBetter && delta < 0) || (!lowerIsBetter && delta > 0)
          ? "improved"
          : "worsened";
    return { key, label, unit, before, after, delta, lowerIsBetter, trend };
  };

  const metrics: MetricDiffItem[] = [
    makeMetric(
      "energy_cost",
      "总充电电费",
      "元",
      beforeMetrics.energy_cost,
      curMetrics.energy_cost,
      true,
    ),
    makeMetric(
      "peak_power_kw",
      "最高充电功率",
      "kW",
      beforeMetrics.peak_power_kw,
      curMetrics.peak_power_kw,
      true,
    ),
    makeMetric(
      "total_wait_min",
      "总排队等待",
      "分钟",
      beforeMetrics.total_wait_min,
      curMetrics.total_wait_min,
      true,
    ),
    makeMetric(
      "served_vehicles",
      "安排充电车辆",
      "辆",
      baseline ? baseline.sessions.length : 0,
      current.sessions.length,
      false,
    ),
  ];

  const beforeByVeh = new Map<string, ChargingPlanSession>(
    (baseline?.sessions ?? []).map((s) => [s.vehicle_id, s]),
  );
  const afterByVeh = new Map<string, ChargingPlanSession>(
    current.sessions.map((s) => [s.vehicle_id, s]),
  );
  const vehicleIds = Array.from(new Set([...beforeByVeh.keys(), ...afterByVeh.keys()])).sort();

  const sessions: SessionDiffItem[] = vehicleIds.map((vehicleId) => {
    const before = beforeByVeh.get(vehicleId) ?? null;
    const after = afterByVeh.get(vehicleId) ?? null;
    if (!baseline) {
      return { vehicleId, kind: "unchanged", before: null, after, changes: [] };
    }
    if (before === null && after !== null) {
      return { vehicleId, kind: "added", before: null, after, changes: ["新增充电会话"] };
    }
    if (before !== null && after === null) {
      return { vehicleId, kind: "removed", before, after: null, changes: ["移出充电计划"] };
    }
    const changes = before && after ? sessionsDiffer(before, after) : [];
    return {
      vehicleId,
      kind: changes.length > 0 ? "changed" : "unchanged",
      before,
      after,
      changes,
    };
  });

  const beforeRej = new Set((baseline?.rejected ?? []).map((r) => r.vehicle_id));
  const afterRej = new Set(current.rejected.map((r) => r.vehicle_id));
  const addedRejected = [...afterRej].filter((id) => !beforeRej.has(id)).sort();
  const removedRejected = [...beforeRej].filter((id) => !afterRej.has(id)).sort();

  return {
    hasBaseline: baseline !== null,
    metrics,
    sessions,
    addedRejected,
    removedRejected,
  };
}

export function statusTagColor(
  status: ChargingPlanOutput["status"],
): "success" | "processing" | "warning" | "error" | "default" {
  switch (status) {
    case "optimal":
      return "success";
    case "feasible":
      return "processing";
    case "fallback":
      return "warning";
    case "timeout":
    case "infeasible":
    case "error":
      return "error";
  }
}

export function statusLabelZh(status: ChargingPlanOutput["status"]): string {
  switch (status) {
    case "optimal":
      return "最优方案 (optimal)";
    case "feasible":
      return "可行方案 (feasible)";
    case "fallback":
      return "已回退备用方案 (fallback)";
    case "timeout":
      return "计算超时 (timeout)";
    case "infeasible":
      return "无可行方案 (infeasible)";
    case "error":
      return "计算出错 (error)";
  }
}

export function applyConfigVersionToDraft(
  version: ConfigVersionResponse,
): Pick<ChargingConfigDraft, "tariff" | "weights"> {
  return {
    tariff: version.tariff.map((t) => ({ ...t })),
    weights: {
      tardiness: version.weights.tardiness ?? 10,
      queue_wait: version.weights.queue_wait ?? 2,
      energy: version.weights.energy ?? 1.5,
      unfinished: version.weights.unfinished ?? 50,
      reserve_penalty: version.weights.reserve_penalty ?? 100,
      energy_cost: version.weights.energy_cost ?? 1.0,
      peak_power: version.weights.peak_power ?? 0.5,
      plan_deviation: version.weights.plan_deviation ?? 0.5,
    },
  };
}
