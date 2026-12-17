import type { CommandSubmission, DisturbanceFormKind, DisturbancePreset } from "./DisturbancePanel";

export const INJECTION_PRESETS: readonly DisturbancePreset[] = [
  {
    key: "charger_outage",
    label: "扰动1 · 充电桩停运",
    kind: "disturbance",
    eventType: "charger_outage",
    targetId: "C01",
    unit: "charger_count",
    magnitude: 1,
    durationMin: 30,
  },
  {
    key: "travel_time_surge",
    label: "扰动2 · 道路通行变慢",
    kind: "disturbance",
    eventType: "travel_time_surge",
    targetId: "all_edges",
    unit: "travel_time_multiplier",
    magnitude: 1.5,
    durationMin: 45,
  },
  {
    key: "urgent_task_surge",
    label: "扰动3 · 紧急任务集中到达",
    kind: "disturbance",
    eventType: "urgent_task_surge",
    targetId: "task_arrival_stream",
    unit: "additional_tasks",
    magnitude: 3,
    durationMin: 60,
  },
  {
    key: "vehicle_delay",
    label: "扰动4 · 车辆临时延误",
    kind: "disturbance",
    eventType: "vehicle_delay",
    targetId: "V01",
    unit: "vehicle_unavailable",
    magnitude: 1,
    durationMin: 20,
  },
  {
    key: "missing_soc",
    label: "质量1 · 电量缺失隔离",
    kind: "quality",
    eventType: "missing_soc",
    targetId: "V01",
    entityType: "vehicle",
    field: "soc_pct",
    value: "",
  },
  {
    key: "soc_outlier",
    label: "质量2 · 电量异常跳变",
    kind: "quality",
    eventType: "soc_outlier",
    targetId: "V01",
    entityType: "vehicle",
    field: "soc_pct",
    value: "-25",
  },
  {
    key: "stale_charger_status",
    label: "质量3 · 充电桩状态过期",
    kind: "quality",
    eventType: "stale_charger_status",
    targetId: "C01",
    entityType: "charger",
    field: "status",
    value: "stale",
  },
  {
    key: "duplicate_task",
    label: "质量4 · 重复任务去重",
    kind: "quality",
    eventType: "duplicate_task",
    targetId: "T001",
    entityType: "task",
    field: "task_id",
    value: "S001-T001",
  },
];

export const DISTURBANCE_UNITS: Record<string, string> = {
  charger_outage: "charger_count",
  travel_time_surge: "travel_time_multiplier",
  urgent_task_surge: "additional_tasks",
  vehicle_delay: "vehicle_unavailable",
};

export interface PresetTargetContext {
  scenarioId?: string | null;
  chargerIds?: readonly string[];
  vehicleIds?: readonly string[];
  taskIds?: readonly string[];
}

/** Resolve preset target IDs against the active scenario's full canonical IDs when available. */
export function resolvePresetTargets(
  preset: DisturbancePreset,
  ctx: PresetTargetContext = {},
): { targetId: string; value?: string } {
  const sid = ctx.scenarioId?.trim() || null;
  if (preset.eventType === "travel_time_surge") {
    return { targetId: "all_edges", value: preset.value };
  }
  if (preset.eventType === "urgent_task_surge") {
    return { targetId: "task_arrival_stream", value: preset.value };
  }
  if (preset.eventType === "charger_outage" || preset.eventType === "stale_charger_status") {
    const targetId = ctx.chargerIds?.[0] ?? (sid ? `${sid}-${preset.targetId}` : preset.targetId);
    return { targetId, value: preset.value };
  }
  if (
    preset.eventType === "vehicle_delay" ||
    preset.eventType === "missing_soc" ||
    preset.eventType === "soc_outlier"
  ) {
    const targetId = ctx.vehicleIds?.[0] ?? (sid ? `${sid}-${preset.targetId}` : preset.targetId);
    return { targetId, value: preset.value };
  }
  if (preset.eventType === "duplicate_task") {
    const targetId = ctx.taskIds?.[0] ?? (sid ? `${sid}-${preset.targetId}` : preset.targetId);
    return { targetId, value: sid ? targetId : preset.value };
  }
  return { targetId: preset.targetId, value: preset.value };
}

/** Resolve canonical default target & field metadata from an eventType string (used by dropdown sync). */
export function resolveDefaultsForEventType(
  eventType: string,
  ctx: PresetTargetContext = {},
): {
  targetId: string;
  unit: string;
  entityType?: "vehicle" | "charger" | "task";
  field?: string;
  value?: string;
} {
  const matched = INJECTION_PRESETS.find((p) => p.eventType === eventType);
  if (matched) {
    const resolved = resolvePresetTargets(matched, ctx);
    return {
      targetId: resolved.targetId,
      unit: matched.unit ?? DISTURBANCE_UNITS[eventType] ?? "charger_count",
      entityType: matched.entityType,
      field: matched.field,
      value: resolved.value,
    };
  }
  return {
    targetId: "",
    unit: DISTURBANCE_UNITS[eventType] ?? "charger_count",
  };
}

export interface CommandValidationResult {
  valid: boolean;
  errors: string[];
  warnings: string[];
}

/** Client-side contract check mirroring `libs/sim/src/portev/sim/world.py` before sending a command. */
export function validateCommandBeforeSubmit(params: {
  kind: DisturbanceFormKind;
  eventType: string;
  targetId: string;
  startMin: number;
  durationMin: number;
  magnitude: number;
  currentSimTimeMin: number;
  scenarioId?: string | null;
  chargerIds?: readonly string[];
  vehicleIds?: readonly string[];
  taskIds?: readonly string[];
  value?: string;
}): CommandValidationResult {
  const errors: string[] = [];
  const warnings: string[] = [];
  const target = params.targetId.trim();
  const sid = params.scenarioId?.trim() || null;

  if (params.kind === "disturbance") {
    if (!Number.isFinite(params.durationMin) || params.durationMin <= 0) {
      errors.push("持续时长必须大于 0 分钟。");
    }
    if (!Number.isFinite(params.startMin) || params.startMin < params.currentSimTimeMin) {
      errors.push(
        `生效时刻 (${params.startMin} 分钟) 早于当前模拟时刻 (${params.currentSimTimeMin.toFixed(2)} 分钟)，请调大生效时刻。`,
      );
    } else if (params.startMin > params.currentSimTimeMin) {
      warnings.push(
        `已预约在未来时刻 ${params.startMin} 分钟生效（当前 ${params.currentSimTimeMin.toFixed(1)} 分钟），需推进模拟至该时刻后查看生效与重排。`,
      );
    }

    if (params.eventType === "charger_outage") {
      if (!target) {
        errors.push("充电桩停运必须填写有效的充电桩编号（如 S006-C01）。");
      } else if (params.chargerIds?.length && !params.chargerIds.includes(target)) {
        errors.push(`充电桩 ${target} 不在当前场景 (${sid ?? "当前"}) 的设施列表中。`);
      }
    } else if (params.eventType === "vehicle_delay") {
      if (!target) {
        errors.push("车辆临时延误必须填写有效的车辆编号（如 S006-V01）。");
      } else if (params.vehicleIds?.length && !params.vehicleIds.includes(target)) {
        errors.push(`车辆 ${target} 不在当前场景 (${sid ?? "当前"}) 的车队列表中。`);
      }
    } else if (params.eventType === "travel_time_surge") {
      if (target !== "" && target !== "all_edges") {
        errors.push("道路通行变慢的目标必须为 all_edges 或留空（全港区道路生效）。");
      }
    } else if (params.eventType === "urgent_task_surge") {
      if (target !== "" && target !== "task_arrival_stream") {
        errors.push("紧急任务集中到达的目标必须为 task_arrival_stream 或留空（全局任务流）。");
      }
      if (Math.round(params.magnitude) < 1) {
        errors.push("紧急任务集中到达的新增任务数必须至少为 1 项。");
      }
    }
  } else {
    if (!target) {
      errors.push("异常数据模拟必须填写目标对象完整编号。");
    } else if (params.eventType === "duplicate_task") {
      if (params.taskIds?.length && !params.taskIds.includes(target)) {
        errors.push(`任务 ${target} 不在当前场景 (${sid ?? "当前"}) 的任务列表中。`);
      }
    } else if (params.eventType === "stale_charger_status") {
      if (params.chargerIds?.length && !params.chargerIds.includes(target)) {
        errors.push(`充电桩 ${target} 不在当前场景 (${sid ?? "当前"}) 的设施列表中。`);
      }
    } else if (params.eventType === "missing_soc" || params.eventType === "soc_outlier") {
      if (params.vehicleIds?.length && !params.vehicleIds.includes(target)) {
        errors.push(`车辆 ${target} 不在当前场景 (${sid ?? "当前"}) 的车队列表中。`);
      }
    }
  }

  return { valid: errors.length === 0, errors, warnings };
}

export function buildCommandPayload(params: {
  kind: DisturbanceFormKind;
  eventId: string;
  eventType: string;
  targetId: string;
  startMin: number;
  durationMin: number;
  magnitude: number;
  unit: string;
  entityType: "vehicle" | "charger" | "task";
  field: string;
  value: string;
  expectedRevision: number;
  commandId?: string;
}): CommandSubmission {
  const cmdId =
    params.commandId ??
    `CMD-${params.kind === "disturbance" ? "DIST" : "OBS"}-${Date.now()}-${Math.floor(Math.random() * 1000)}`;

  if (params.kind === "disturbance") {
    return {
      command_id: cmdId,
      expected_revision: params.expectedRevision,
      action: "disturbance.inject",
      args: {
        event_id: params.eventId.trim(),
        event_type: params.eventType,
        start_min: params.startMin,
        duration_min: params.durationMin,
        target_id: params.targetId.trim(),
        magnitude: params.magnitude,
        unit: params.unit,
      },
    };
  }

  return {
    command_id: cmdId,
    expected_revision: params.expectedRevision,
    action: "observation.ingest",
    args: {
      source: "console-operator",
      event_id: params.eventId.trim(),
      entity_type: params.entityType,
      entity_id: params.targetId.trim(),
      field_name: params.field.trim(),
      observed_at_min: params.startMin,
      value: params.value.trim() === "" ? null : params.value.trim(),
      fault_type: params.eventType,
    },
  };
}
