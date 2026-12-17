import type { EventType } from "@/shared/api/generated/event-catalog";
import type {
  DisturbancePayload,
  PlanProposedPayload,
  QualityPayload,
  RunPayload,
  TaskUnassignedPayload,
  VehicleDelayedPayload,
  VehicleDepartedPayload,
} from "@/shared/api/generated/sim-event.v1";

export type VehicleActivity =
  | "idle"
  | "moving_empty"
  | "moving_loaded"
  | "handling"
  | "queued"
  | "charging"
  | "unavailable"
  | "quarantined";

export type QualityStatus = "valid" | "missing_soc" | "soc_outlier" | "stale";

export type SocAlert = "ok" | "low" | "critical" | "invalid";

export interface VehicleWorld {
  vehicleId: string;
  nodeId: string;
  activity: VehicleActivity;
  currentTaskId: string | null;
  targetNode: string | null;
  path: readonly string[] | null;
  moveT0: number | null;
  moveT1: number | null;
  movePurpose: VehicleDepartedPayload["purpose"] | null;
  socPct: number;
  departSocPct: number | null;
  freeFromMin: number;
  qualityStatus: QualityStatus;
  socAlert: SocAlert;
  chargerId: string | null;
  delayedUntilMin: number | null;
  chargingPlannedEndMin: number | null;
  updatedSeq: number;
  batteryCapacityKwh: number | null;
  /** True when snapshot hydration lacked battery capacity or soc_kwh (socPct is only a placeholder). */
  socUnknown?: boolean;
}

export type TaskStatus =
  | "pending"
  | "released"
  | "assigned"
  | "started"
  | "completed"
  | "completed_after_shift"
  | "unassigned_no_feasible_vehicle"
  | "cancelled";

export interface TaskWorld {
  taskId: string;
  status: TaskStatus;
  vehicleId: string | null;
  originNode: string | null;
  destinationNode: string | null;
  releaseMin: number | null;
  deadlineMin: number | null;
  priority: number | null;
  planId: string | null;
  planVersion: number | null;
  plannedStartMin: number | null;
  plannedFinishMin: number | null;
  actualStartMin: number | null;
  actualFinishMin: number | null;
  tardinessMin: number | null;
  onTime: boolean | null;
  energyKwh: number | null;
  unassignedReason: TaskUnassignedPayload["reason"] | null;
}

export type ChargerStatus = "available" | "occupied" | "out_of_service" | "stale";

export interface ChargerBookingWorld {
  bookingId: string;
  vehicleId: string;
  taskId: string;
  startMin: number;
  endMin: number;
  status: "active" | "completed" | "cancelled";
  energyKwh: number;
  planVersion: number;
}

export interface ChargerWorld {
  chargerId: string;
  status: ChargerStatus;
  currentVehicleId: string | null;
  outageUntilMin: number | null;
  staleSinceMin: number | null;
  stalePending: boolean;
  bookings: readonly ChargerBookingWorld[];
  outages: Readonly<Record<string, { start_min: number; end_min: number }>>;
}

export interface DisturbanceWorld {
  disturbanceId: string;
  eventType: DisturbancePayload["event_type"];
  targetId: string;
  magnitude: number;
  unit: DisturbancePayload["unit"];
  status: "injected" | "applied" | "expired";
  applyAtMin: number | null;
  startMin: number | null;
  durationMin: number | null;
  endMin: number | null;
}

export interface PlanWorld {
  planId: string;
  planVersion: number;
  baseRevision: number | null;
  policy: PlanProposedPayload["policy"] | null;
  trigger: PlanProposedPayload["trigger"] | null;
  assignments: number;
  chargingSessions: number;
  kpiDelta: Readonly<Record<string, number>>;
  status: "proposed" | "approved" | "rejected" | "superseded";
  reason: string | null;
  actor: string | null;
  supersededBy: string | null;
}

export interface ChargeSessionWorld {
  sessionId: string;
  vehicleId: string;
  chargerId: string;
  startMin: number;
  endMin: number;
  waitMin: number;
  energyKwh: number;
  socBeforePct: number;
  socAfterPct: number;
  reason: string;
}

export interface QualityRecordWorld {
  key: string;
  caseId: string;
  entityType: QualityPayload["entity_type"];
  entityId: string;
  faultType: QualityPayload["fault_type"];
  handling: QualityPayload["handling"];
  fieldName: string | null;
  injectedValue: string | null;
  t: number;
  seq: number;
}

export type WorldLogLevel = "info" | "warn" | "charge" | "quality" | "plan";

export interface WorldLogEntry {
  seq: number;
  t: number;
  type: EventType;
  entity: string;
  level: WorldLogLevel;
  text: string;
}

export type RunStatus = "created" | "running" | "paused" | "finished" | "failed" | "cancelled";

export interface WorldState {
  runId: string | null;
  scenarioId: string | null;
  status: RunStatus;
  outcome: NonNullable<RunPayload["outcome"]> | null;
  policy: string | null;
  running: boolean;
  revision: number;
  simTimeMin: number;
  shiftLengthMin: number;
  lastSeq: number;
  snapshotSeq: number;
  vehicles: Readonly<Record<string, VehicleWorld>>;
  tasks: Readonly<Record<string, TaskWorld>>;
  chargers: Readonly<Record<string, ChargerWorld>>;
  disturbances: Readonly<Record<string, DisturbanceWorld>>;
  plans: Readonly<Record<string, PlanWorld>>;
  chargeSessions: Readonly<Record<string, ChargeSessionWorld>>;
  qualityRecords: Readonly<Record<string, QualityRecordWorld>>;
  log: readonly WorldLogEntry[];
}

export interface WorldClock {
  t: number;
  at: number;
  speed: number;
  paused: boolean;
  rate: number;
}

export type WorldMode = "live" | "replay";

export interface SnapshotLike {
  run_id: string;
  snapshot_seq: number;
  sim_time_min: number;
  last_event_seq?: number;
  last_seq?: number;
  state: Record<string, unknown>;
}

export interface SnapshotHydrateContext {
  batteryCapacities?: Readonly<Record<string, number>>;
  shiftLengthMin?: number;
  taskMeta?: Readonly<
    Record<
      string,
      {
        originNode: string;
        destinationNode: string;
        releaseMin: number;
        deadlineMin: number;
        priority: number;
      }
    >
  >;
}

export type VehicleDelayedReason = VehicleDelayedPayload["reason"];
