import type { CommandSubmission, DisturbanceFormKind, DisturbancePreset } from "./DisturbancePanel";

export const INJECTION_PRESETS: readonly DisturbancePreset[] = [
  {
    key: "charger_outage",
    label: "扰动1 · 充电位停运",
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
    targetId: "N00-N01",
    unit: "travel_time_multiplier",
    magnitude: 1.5,
    durationMin: 45,
  },
  {
    key: "urgent_task_surge",
    label: "扰动3 · 紧急任务波峰",
    kind: "disturbance",
    eventType: "urgent_task_surge",
    targetId: "N05",
    unit: "additional_tasks",
    magnitude: 3,
    durationMin: 60,
  },
  {
    key: "vehicle_delay",
    label: "扰动4 · 车辆延迟不可用",
    kind: "disturbance",
    eventType: "vehicle_delay",
    targetId: "V01",
    unit: "vehicle_unavailable",
    magnitude: 1,
    durationMin: 20,
  },
  {
    key: "missing_soc",
    label: "质量1 · SOC 缺失隔离",
    kind: "quality",
    eventType: "missing_soc",
    targetId: "V01",
    entityType: "vehicle",
    field: "soc_pct",
    value: "",
  },
  {
    key: "soc_outlier",
    label: "质量2 · SOC 异常跳变",
    kind: "quality",
    eventType: "soc_outlier",
    targetId: "V01",
    entityType: "vehicle",
    field: "soc_pct",
    value: "-25",
  },
  {
    key: "stale_charger_status",
    label: "质量3 · 充电桩过时遥测",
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
