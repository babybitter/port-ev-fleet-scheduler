import type {
  ChargerConfigItem,
  ConfigVersionResponse,
  ObjectiveWeightsItem,
  StationConfigItem,
  TariffPeriodItem,
} from "@/shared/api/client";

export interface DraftStation extends StationConfigItem {
  _key: string;
}

export interface DraftCharger extends ChargerConfigItem {
  _key: string;
}

export interface ChargingConfigDraft {
  shift_length_min: number;
  stations: DraftStation[];
  chargers: DraftCharger[];
  tariff: TariffPeriodItem[];
  weights: ObjectiveWeightsItem;
  notes: string;
}

export interface ValidationIssue {
  field: string;
  message: string;
}

export const CSV_HEADER =
  "charger_id,station_id,node_id,power_kw,available_from_min,available_to_min";

export const DEFAULT_CHARGING_DRAFT: ChargingConfigDraft = {
  shift_length_min: 480,
  stations: [
    { _key: "st-1", station_id: "ST01", node_id: "N00", max_power_kw: 180 },
    { _key: "st-2", station_id: "ST02", node_id: "N06", max_power_kw: 180 },
    { _key: "st-3", station_id: "ST03", node_id: "N11", max_power_kw: 180 },
  ],
  chargers: [
    {
      _key: "ch-1",
      charger_id: "C01",
      station_id: "ST01",
      node_id: "N00",
      power_kw: 60,
      available_from_min: 0,
      available_to_min: 480,
    },
    {
      _key: "ch-2",
      charger_id: "C02",
      station_id: "ST02",
      node_id: "N06",
      power_kw: 60,
      available_from_min: 0,
      available_to_min: 480,
    },
    {
      _key: "ch-3",
      charger_id: "C03",
      station_id: "ST03",
      node_id: "N11",
      power_kw: 60,
      available_from_min: 0,
      available_to_min: 480,
    },
  ],
  tariff: [
    { seq: 0, start_min: 0, end_min: 180, price_per_kwh: 0.42, period_type: "valley" },
    { seq: 1, start_min: 180, end_min: 360, price_per_kwh: 0.85, period_type: "flat" },
    { seq: 2, start_min: 360, end_min: 480, price_per_kwh: 1.35, period_type: "peak" },
  ],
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
  notes: "默认港区 3 站 3 桩标准配置",
};

const ID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;

/** Look up a saved version by id, returning null when it is no longer listed. */
export function findConfigVersion(
  versions: readonly ConfigVersionResponse[],
  versionId: string,
): ConfigVersionResponse | null {
  return versions.find((v) => v.config_version_id === versionId) ?? null;
}

/** Rebuild an editable draft (with stable row keys) from a saved immutable version. */
export function draftFromVersion(v: ConfigVersionResponse): ChargingConfigDraft {
  return {
    shift_length_min: v.shift_length_min,
    stations: v.stations.map((s, idx) => ({ ...s, _key: `v-st-${idx}` })),
    chargers: v.chargers.map((c, idx) => ({ ...c, _key: `v-ch-${idx}` })),
    tariff: v.tariff.map((t) => ({ ...t })),
    weights: {
      tardiness: v.weights.tardiness ?? 10,
      queue_wait: v.weights.queue_wait ?? 2,
      energy: v.weights.energy ?? 1.5,
      unfinished: v.weights.unfinished ?? 50,
      reserve_penalty: v.weights.reserve_penalty ?? 100,
      energy_cost: v.weights.energy_cost ?? 1.0,
      peak_power: v.weights.peak_power ?? 0.5,
      plan_deviation: v.weights.plan_deviation ?? 0.5,
    },
    notes: v.notes ?? "",
  };
}

/** Validate the entire charging configuration draft before sending to POST /api/v1/configs. */
export function validateChargingConfigDraft(draft: ChargingConfigDraft): ValidationIssue[] {
  const issues: ValidationIssue[] = [];

  if (!Number.isFinite(draft.shift_length_min) || draft.shift_length_min <= 0) {
    issues.push({ field: "shift_length_min", message: "班次时长必须大于 0 分钟。" });
  }

  if (draft.chargers.length === 0) {
    issues.push({ field: "chargers", message: "至少需要配置 1 台充电桩，不能为空。" });
  }

  const stationMap = new Map<string, StationConfigItem>();
  for (const st of draft.stations) {
    if (!ID_RE.test(st.station_id)) {
      issues.push({
        field: `station.${st.station_id}`,
        message: `充电站编号非法：${st.station_id}`,
      });
    }
    if (stationMap.has(st.station_id)) {
      issues.push({
        field: `station.${st.station_id}`,
        message: `充电站编号重复：${st.station_id}`,
      });
    }
    if (!ID_RE.test(st.node_id)) {
      issues.push({
        field: `station.${st.station_id}.node`,
        message: `节点编号非法：${st.node_id}`,
      });
    }
    if (!Number.isFinite(st.max_power_kw) || st.max_power_kw <= 0) {
      issues.push({
        field: `station.${st.station_id}.max_power_kw`,
        message: `充电站 ${st.station_id} 最大允许功率必须为正数。`,
      });
    }
    stationMap.set(st.station_id, st);
  }

  const seenChargers = new Set<string>();
  const powerByStation = new Map<string, number>();
  for (const ch of draft.chargers) {
    if (!ID_RE.test(ch.charger_id)) {
      issues.push({
        field: `charger.${ch.charger_id}`,
        message: `充电桩编号非法：${ch.charger_id}`,
      });
    }
    if (seenChargers.has(ch.charger_id)) {
      issues.push({
        field: `charger.${ch.charger_id}`,
        message: `充电桩编号重复：${ch.charger_id}`,
      });
    }
    seenChargers.add(ch.charger_id);

    if (!Number.isFinite(ch.power_kw) || ch.power_kw <= 0) {
      issues.push({
        field: `charger.${ch.charger_id}.power_kw`,
        message: `充电桩 ${ch.charger_id} 额定功率必须大于 0 kW。`,
      });
    }
    if (
      !Number.isFinite(ch.available_from_min) ||
      !Number.isFinite(ch.available_to_min) ||
      ch.available_from_min < 0 ||
      ch.available_to_min <= ch.available_from_min
    ) {
      issues.push({
        field: `charger.${ch.charger_id}.window`,
        message: `充电桩 ${ch.charger_id} 可用时段倒置或为负 (${ch.available_from_min}–${ch.available_to_min}m)。`,
      });
    } else if (ch.available_from_min >= draft.shift_length_min) {
      issues.push({
        field: `charger.${ch.charger_id}.window`,
        message: `充电桩 ${ch.charger_id} 起始时刻超出班次时长 (${draft.shift_length_min}m)。`,
      });
    }

    const st = stationMap.get(ch.station_id);
    if (draft.stations.length > 0) {
      if (!st) {
        issues.push({
          field: `charger.${ch.charger_id}.station`,
          message: `充电桩 ${ch.charger_id} 引用了未定义的充电站 ${ch.station_id}。`,
        });
      } else if (st.node_id !== ch.node_id) {
        issues.push({
          field: `charger.${ch.charger_id}.node`,
          message: `充电桩 ${ch.charger_id} 节点 (${ch.node_id}) 与所属站 ${st.station_id} (${st.node_id}) 不一致。`,
        });
      }
    }
    powerByStation.set(
      ch.station_id,
      (powerByStation.get(ch.station_id) ?? 0) + Math.max(0, ch.power_kw),
    );
  }

  for (const [sid, total] of powerByStation.entries()) {
    const st = stationMap.get(sid);
    if (st && total > st.max_power_kw + 1e-9) {
      issues.push({
        field: `station.${sid}.capacity`,
        message: `充电站 ${sid} 下桩总功率 ${total} kW 超出该站最大功率上限 ${st.max_power_kw} kW。`,
      });
    }
  }

  // Validate TOU tariff windows
  if (draft.tariff.length > 0) {
    const sorted = [...draft.tariff].sort((a, b) => a.start_min - b.start_min);
    for (const p of sorted) {
      if (p.price_per_kwh < 0 || !Number.isFinite(p.price_per_kwh)) {
        issues.push({ field: `tariff.${p.seq}`, message: `电价时段 #${p.seq} 电价不能为负。` });
      }
      if (p.start_min < 0 || p.end_min <= p.start_min) {
        issues.push({
          field: `tariff.${p.seq}`,
          message: `电价时段 #${p.seq} 时间窗口倒置或非法 (${p.start_min}–${p.end_min}m)。`,
        });
      }
      if (p.end_min > draft.shift_length_min + 1e-9) {
        issues.push({
          field: `tariff.${p.seq}`,
          message: `电价时段 #${p.seq} 结束时刻 (${p.end_min}m) 超出班次 (${draft.shift_length_min}m)。`,
        });
      }
    }
    for (let i = 1; i < sorted.length; i++) {
      if (sorted[i]!.start_min < sorted[i - 1]!.end_min - 1e-9) {
        issues.push({
          field: "tariff.overlap",
          message: `电价时段 #${sorted[i]!.seq} 与 #${sorted[i - 1]!.seq} 存在重叠。`,
        });
      }
    }
    if (
      sorted[0]!.start_min > 1e-9 ||
      sorted[sorted.length - 1]!.end_min < draft.shift_length_min - 1e-9
    ) {
      issues.push({
        field: "tariff.coverage",
        message: `分时电价时段须完整覆盖 [0, ${draft.shift_length_min}] 分钟。`,
      });
    }
  }

  const totalWeight = Object.values(draft.weights).reduce((acc, w) => acc + w, 0);
  if (Object.values(draft.weights).some((w) => !Number.isFinite(w) || w < 0)) {
    issues.push({ field: "weights", message: "目标权重不能为负数。" });
  } else if (totalWeight <= 0) {
    issues.push({ field: "weights", message: "至少需要一项目标权重大于 0。" });
  }

  return issues;
}

/** Parse charger rows from CSV text on the client side before optional server confirmation. */
export function parseChargersCsvClient(csvText: string): {
  chargers: ChargerConfigItem[];
  error: string | null;
} {
  const lines = csvText
    .trim()
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);
  if (lines.length < 2) {
    return { chargers: [], error: "CSV 至少需要包含表头和 1 行充电桩数据。" };
  }
  const header = lines[0]!.split(",").map((s) => s.trim());
  if (header.join(",") !== CSV_HEADER) {
    return { chargers: [], error: `CSV 表头必须严格为：${CSV_HEADER}` };
  }
  const chargers: ChargerConfigItem[] = [];
  for (let i = 1; i < lines.length; i++) {
    const cols = lines[i]!.split(",").map((s) => s.trim());
    if (cols.length !== 6) {
      return { chargers: [], error: `CSV 第 ${i + 1} 行列数应为 6，实际为 ${cols.length}。` };
    }
    const power = Number(cols[3]);
    const fromMin = Number(cols[4]);
    const toMin = Number(cols[5]);
    if (!Number.isFinite(power) || !Number.isFinite(fromMin) || !Number.isFinite(toMin)) {
      return { chargers: [], error: `CSV 第 ${i + 1} 行存在非法数字。` };
    }
    chargers.push({
      charger_id: cols[0]!,
      station_id: cols[1]!,
      node_id: cols[2]!,
      power_kw: power,
      available_from_min: fromMin,
      available_to_min: toMin,
    });
  }
  return { chargers, error: null };
}

/** Serialize charger list to standard CSV text for export or server import. */
export function chargersToCsvClient(chargers: readonly ChargerConfigItem[]): string {
  const rows = chargers.map(
    (c) =>
      `${c.charger_id},${c.station_id},${c.node_id},${c.power_kw},${c.available_from_min},${c.available_to_min}`,
  );
  return [CSV_HEADER, ...rows].join("\n") + "\n";
}

/** Compare an editable draft against its loaded immutable version to surface unsaved changes. */
export function diffChargingConfigDraft(
  base: ConfigVersionResponse,
  draft: ChargingConfigDraft,
): string[] {
  const changed: string[] = [];
  if (base.shift_length_min !== draft.shift_length_min) {
    changed.push("班次时长");
  }
  const normStations = (list: readonly StationConfigItem[]) =>
    JSON.stringify(
      list.map((s) => ({
        station_id: s.station_id,
        node_id: s.node_id,
        max_power_kw: s.max_power_kw,
      })),
    );
  if (normStations(base.stations) !== normStations(draft.stations)) {
    changed.push("充电站");
  }
  const normChargers = (list: readonly ChargerConfigItem[]) =>
    JSON.stringify(
      list.map((c) => ({
        charger_id: c.charger_id,
        station_id: c.station_id,
        node_id: c.node_id,
        power_kw: c.power_kw,
        available_from_min: c.available_from_min,
        available_to_min: c.available_to_min,
      })),
    );
  if (normChargers(base.chargers) !== normChargers(draft.chargers)) {
    changed.push("充电桩");
  }
  const normTariff = (list: readonly TariffPeriodItem[]) =>
    JSON.stringify(
      list.map((t) => ({
        start_min: t.start_min,
        end_min: t.end_min,
        price_per_kwh: t.price_per_kwh,
        period_type: t.period_type,
      })),
    );
  if (normTariff(base.tariff) !== normTariff(draft.tariff)) {
    changed.push("分时电价");
  }
  const baseWeights = draftFromVersion(base).weights;
  if (JSON.stringify(baseWeights) !== JSON.stringify(draft.weights)) {
    changed.push("目标权重");
  }
  if ((base.notes ?? "").trim() !== draft.notes.trim()) {
    changed.push("备注");
  }
  return changed;
}

/** Generate `count` chargers sequentially for batch creation. */
export function generateChargersBatch(params: {
  existingCount: number;
  count: number;
  stationId: string;
  nodeId: string;
  powerKw: number;
  availableFromMin: number;
  availableToMin: number;
}): DraftCharger[] {
  const out: DraftCharger[] = [];
  for (let i = 1; i <= params.count; i++) {
    const num = params.existingCount + i;
    out.push({
      _key: `gen-${num}-${i}`,
      charger_id: `C${String(num).padStart(2, "0")}`,
      station_id: params.stationId,
      node_id: params.nodeId,
      power_kw: params.powerKw,
      available_from_min: params.availableFromMin,
      available_to_min: params.availableToMin,
    });
  }
  return out;
}
