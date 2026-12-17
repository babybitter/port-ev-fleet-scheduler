// Ported and adapted from PortDB (优秀开源项目/PortDB/frontend/src/world.ts), Apache-2.0.
// Pure state reducer `apply(state, event)` and snapshot hydrator for `events-v1`.

import type { SimEvent } from "@/shared/api/generated/sim-event.v1";

import type {
  ChargerBookingWorld,
  ChargerStatus,
  ChargerWorld,
  ChargeSessionWorld,
  DisturbanceWorld,
  PlanWorld,
  QualityRecordWorld,
  QualityStatus,
  SnapshotHydrateContext,
  SnapshotLike,
  SocAlert,
  TaskStatus,
  TaskWorld,
  VehicleActivity,
  VehicleWorld,
  WorldLogEntry,
  WorldLogLevel,
  WorldState,
} from "./types";

export const DEFAULT_SHIFT_LENGTH_MIN = 480;
export const MAX_LOG_ENTRIES = 80;

export function createInitialWorldState(
  runId: string | null = null,
  shiftLengthMin = DEFAULT_SHIFT_LENGTH_MIN,
): WorldState {
  return {
    runId,
    scenarioId: null,
    status: "created",
    outcome: null,
    policy: null,
    running: false,
    revision: 0,
    simTimeMin: 0,
    shiftLengthMin,
    lastSeq: 0,
    snapshotSeq: 0,
    vehicles: {},
    tasks: {},
    chargers: {},
    disturbances: {},
    plans: {},
    chargeSessions: {},
    qualityRecords: {},
    log: [],
  };
}

/** Format shift minutes (0..480) as HH:MM. */
export function formatShiftClock(simTimeMin: number): string {
  const clamped = Math.max(0, Math.floor(simTimeMin));
  const hours = Math.floor(clamped / 60);
  const mins = clamped % 60;
  return `${String(hours).padStart(2, "0")}:${String(mins).padStart(2, "0")}`;
}

function appendLog(
  log: readonly WorldLogEntry[],
  event: SimEvent,
  level: WorldLogLevel,
  text: string,
): readonly WorldLogEntry[] {
  const entry: WorldLogEntry = {
    seq: event.seq,
    t: event.t,
    type: event.type,
    entity: event.entity,
    level,
    text,
  };
  if (log.length < MAX_LOG_ENTRIES) {
    return [...log, entry];
  }
  return [...log.slice(log.length - MAX_LOG_ENTRIES + 1), entry];
}

function defaultVehicle(vehicleId: string, prev?: VehicleWorld): VehicleWorld {
  if (prev !== undefined) {
    return prev;
  }
  return {
    vehicleId,
    nodeId: "N00",
    activity: "idle",
    currentTaskId: null,
    targetNode: null,
    path: null,
    moveT0: null,
    moveT1: null,
    movePurpose: null,
    socPct: 100,
    departSocPct: null,
    freeFromMin: 0,
    qualityStatus: "valid",
    socAlert: "ok",
    chargerId: null,
    delayedUntilMin: null,
    chargingPlannedEndMin: null,
    updatedSeq: 0,
    batteryCapacityKwh: null,
  };
}

function defaultTask(taskId: string, prev?: TaskWorld): TaskWorld {
  if (prev !== undefined) {
    return prev;
  }
  return {
    taskId,
    status: "pending",
    vehicleId: null,
    originNode: null,
    destinationNode: null,
    releaseMin: null,
    deadlineMin: null,
    priority: null,
    planId: null,
    planVersion: null,
    plannedStartMin: null,
    plannedFinishMin: null,
    actualStartMin: null,
    actualFinishMin: null,
    tardinessMin: null,
    onTime: null,
    energyKwh: null,
    unassignedReason: null,
  };
}

function defaultCharger(chargerId: string, prev?: ChargerWorld): ChargerWorld {
  if (prev !== undefined) {
    return prev;
  }
  return {
    chargerId,
    status: "available",
    currentVehicleId: null,
    outageUntilMin: null,
    staleSinceMin: null,
    stalePending: false,
    bookings: [],
    outages: {},
  };
}

function withVehicle(
  state: WorldState,
  vehicleId: string,
  updater: (current: VehicleWorld) => VehicleWorld,
): WorldState["vehicles"] {
  const prev = defaultVehicle(vehicleId, state.vehicles[vehicleId]);
  return { ...state.vehicles, [vehicleId]: updater(prev) };
}

function withTask(
  state: WorldState,
  taskId: string,
  updater: (current: TaskWorld) => TaskWorld,
): WorldState["tasks"] {
  const prev = defaultTask(taskId, state.tasks[taskId]);
  return { ...state.tasks, [taskId]: updater(prev) };
}

function withCharger(
  state: WorldState,
  chargerId: string,
  updater: (current: ChargerWorld) => ChargerWorld,
): WorldState["chargers"] {
  const prev = defaultCharger(chargerId, state.chargers[chargerId]);
  return { ...state.chargers, [chargerId]: updater(prev) };
}

function settleVehicleActivityAfterWork(
  vehicle: VehicleWorld,
  atMin: number,
  fallbackActivity: VehicleActivity = "idle",
): VehicleActivity {
  if (vehicle.qualityStatus !== "valid") {
    return "quarantined";
  }
  if (vehicle.delayedUntilMin !== null && atMin < vehicle.delayedUntilMin) {
    return "unavailable";
  }
  return fallbackActivity;
}

function assertNever(value: never): never {
  throw new Error(`Unhandled simulation event: ${JSON.stringify(value)}`);
}

/**
 * Pure event reducer matching `libs/sim/src/portev/sim/world.py` and the v1 event catalog.
 *
 * Events whose `seq <= state.lastSeq` are dropped idempotently, returning `state` unchanged.
 */
export function apply(state: WorldState, event: SimEvent): WorldState {
  if (event.seq <= state.lastSeq) {
    return state;
  }

  const nextTime = Math.max(state.simTimeMin, event.t);
  const base: WorldState = {
    ...state,
    lastSeq: event.seq,
    simTimeMin: nextTime,
  };

  switch (event.type) {
    case "run.started": {
      const p = event.payload;
      return {
        ...base,
        runId: p.run_id,
        status: "running",
        outcome: null,
        policy: p.policy ?? base.policy,
        running: true,
        simTimeMin: Math.max(nextTime, p.sim_time_min),
        log: appendLog(base.log, event, "info", `RUN START ${p.run_id} (${p.policy ?? "default"})`),
      };
    }

    case "run.paused": {
      const p = event.payload;
      return {
        ...base,
        runId: p.run_id,
        status: "paused",
        running: false,
        simTimeMin: Math.max(nextTime, p.sim_time_min),
        log: appendLog(base.log, event, "info", `RUN PAUSE @ ${p.sim_time_min.toFixed(1)}m`),
      };
    }

    case "run.resumed": {
      const p = event.payload;
      return {
        ...base,
        runId: p.run_id,
        status: "running",
        running: true,
        simTimeMin: Math.max(nextTime, p.sim_time_min),
        log: appendLog(base.log, event, "info", `RUN RESUME @ ${p.sim_time_min.toFixed(1)}m`),
      };
    }

    case "run.finished": {
      const p = event.payload;
      const outcome = p.outcome ?? "completed";
      const status =
        outcome === "cancelled" ? "cancelled" : outcome === "failed" ? "failed" : "finished";
      return {
        ...base,
        runId: p.run_id,
        status,
        outcome,
        running: false,
        simTimeMin: Math.max(nextTime, p.sim_time_min),
        log: appendLog(base.log, event, "info", `RUN END   ${outcome}`),
      };
    }

    case "task.released": {
      const p = event.payload;
      return {
        ...base,
        tasks: withTask(base, p.task_id, (prev) => ({
          ...prev,
          status: "released",
          vehicleId: null,
          originNode: p.origin_node,
          destinationNode: p.destination_node,
          releaseMin: p.release_min,
          deadlineMin: p.deadline_min,
          priority: p.priority,
          plannedStartMin: null,
          plannedFinishMin: null,
        })),
        log: appendLog(
          base.log,
          event,
          "info",
          `RELEASE   ${p.task_id} ${p.origin_node}→${p.destination_node} (P${p.priority})`,
        ),
      };
    }

    case "task.assigned": {
      const p = event.payload;
      const prevVehicle = base.vehicles[p.vehicle_id];
      const nextVehicles =
        prevVehicle !== undefined && prevVehicle.currentTaskId === null
          ? withVehicle(base, p.vehicle_id, (v) => ({
              ...v,
              currentTaskId: p.task_id,
              updatedSeq: event.seq,
            }))
          : base.vehicles;
      return {
        ...base,
        vehicles: nextVehicles,
        tasks: withTask(base, p.task_id, (prev) => ({
          ...prev,
          status: "assigned",
          vehicleId: p.vehicle_id,
          planId: p.plan_id,
          planVersion: p.plan_version,
          plannedStartMin: p.planned_start_min,
          plannedFinishMin: p.planned_finish_min,
          unassignedReason: null,
        })),
      };
    }

    case "task.started": {
      const p = event.payload;
      return {
        ...base,
        tasks: withTask(base, p.task_id, (prev) => ({
          ...prev,
          status: "started",
          vehicleId: p.vehicle_id,
          actualStartMin: p.start_min,
        })),
        vehicles: withVehicle(base, p.vehicle_id, (prev) => ({
          ...prev,
          activity: "handling",
          currentTaskId: p.task_id,
          updatedSeq: event.seq,
        })),
      };
    }

    case "task.completed": {
      const p = event.payload;
      const status: TaskStatus =
        p.finish_min > base.shiftLengthMin ? "completed_after_shift" : "completed";
      return {
        ...base,
        tasks: withTask(base, p.task_id, (prev) => ({
          ...prev,
          status,
          vehicleId: p.vehicle_id,
          actualStartMin: prev.actualStartMin ?? p.start_min,
          actualFinishMin: p.finish_min,
          tardinessMin: p.tardiness_min,
          onTime: p.on_time,
          energyKwh: p.energy_kwh,
        })),
        vehicles: withVehicle(base, p.vehicle_id, (prev) => ({
          ...prev,
          currentTaskId: prev.currentTaskId === p.task_id ? null : prev.currentTaskId,
          activity: settleVehicleActivityAfterWork(prev, event.t, prev.activity),
          updatedSeq: event.seq,
        })),
        log: appendLog(
          base.log,
          event,
          p.on_time ? "info" : "warn",
          `DONE      ${p.task_id} by ${p.vehicle_id} (${p.on_time ? "on-time" : `+${p.tardiness_min.toFixed(1)}m late`})`,
        ),
      };
    }

    case "task.unassigned": {
      const p = event.payload;
      const status: TaskStatus =
        p.reason === "cancelled" ? "cancelled" : "unassigned_no_feasible_vehicle";
      const prevVehicleId = p.vehicle_id;
      const nextVehicles =
        prevVehicleId !== null && base.vehicles[prevVehicleId]?.currentTaskId === p.task_id
          ? withVehicle(base, prevVehicleId, (v) => ({
              ...v,
              currentTaskId: null,
              updatedSeq: event.seq,
            }))
          : base.vehicles;
      return {
        ...base,
        vehicles: nextVehicles,
        tasks: withTask(base, p.task_id, (prev) => ({
          ...prev,
          status,
          vehicleId: null,
          unassignedReason: p.reason,
        })),
        log: appendLog(base.log, event, "warn", `UNASSIGN  ${p.task_id} (${p.reason})`),
      };
    }

    case "vehicle.departed": {
      const p = event.payload;
      const activity: VehicleActivity = p.purpose === "loaded" ? "moving_loaded" : "moving_empty";
      return {
        ...base,
        vehicles: withVehicle(base, p.vehicle_id, (prev) => ({
          ...prev,
          nodeId: p.from_node,
          activity,
          targetNode: p.to_node,
          path: [...p.path],
          moveT0: p.depart_min,
          moveT1: p.arrive_min,
          movePurpose: p.purpose,
          socPct: p.soc_pct,
          departSocPct: p.soc_pct,
          socUnknown: false,
          chargerId: p.purpose === "to_charger" ? prev.chargerId : null,
          updatedSeq: event.seq,
        })),
      };
    }

    case "vehicle.arrived": {
      const p = event.payload;
      const stillAssigned = p.task_id !== null && base.tasks[p.task_id]?.status === "assigned";
      return {
        ...base,
        vehicles: withVehicle(base, p.vehicle_id, (prev) => ({
          ...prev,
          nodeId: p.node_id,
          activity: stillAssigned ? "idle" : settleVehicleActivityAfterWork(prev, event.t, "idle"),
          targetNode: null,
          path: null,
          moveT0: null,
          moveT1: null,
          movePurpose: null,
          socPct: p.soc_pct,
          departSocPct: null,
          socUnknown: false,
          currentTaskId: stillAssigned ? p.task_id : null,
          updatedSeq: event.seq,
        })),
      };
    }

    case "vehicle.idle": {
      const p = event.payload;
      return {
        ...base,
        vehicles: withVehicle(base, p.vehicle_id, (prev) => ({
          ...prev,
          nodeId: p.node_id,
          activity: "idle",
          currentTaskId: null,
          targetNode: null,
          path: null,
          moveT0: null,
          moveT1: null,
          movePurpose: null,
          socPct: p.soc_pct,
          departSocPct: null,
          socUnknown: false,
          freeFromMin: p.since_min,
          chargerId: null,
          updatedSeq: event.seq,
        })),
      };
    }

    case "vehicle.delayed": {
      const p = event.payload;
      return {
        ...base,
        vehicles: withVehicle(base, p.vehicle_id, (prev) => {
          const busyInFlight =
            prev.activity === "moving_empty" ||
            prev.activity === "moving_loaded" ||
            prev.activity === "handling" ||
            prev.activity === "queued" ||
            prev.activity === "charging" ||
            prev.activity === "quarantined";
          return {
            ...prev,
            activity: busyInFlight ? prev.activity : "unavailable",
            delayedUntilMin: p.until_min,
            freeFromMin: Math.max(prev.freeFromMin, p.until_min),
            currentTaskId: p.task_id ?? prev.currentTaskId,
            updatedSeq: event.seq,
          };
        }),
        log: appendLog(
          base.log,
          event,
          "warn",
          `DELAY     ${p.vehicle_id} +${p.delay_min.toFixed(1)}m (${p.reason})`,
        ),
      };
    }

    case "charge.queued": {
      const p = event.payload;
      return {
        ...base,
        vehicles: withVehicle(base, p.vehicle_id, (prev) => ({
          ...prev,
          activity: "queued",
          chargerId: p.charger_id,
          targetNode: null,
          path: null,
          moveT0: null,
          moveT1: null,
          movePurpose: null,
          updatedSeq: event.seq,
        })),
        log: appendLog(
          base.log,
          event,
          "charge",
          `QUEUE     ${p.vehicle_id} → ${p.charger_id} (#${p.queue_position})`,
        ),
      };
    }

    case "charge.started": {
      const p = event.payload;
      return {
        ...base,
        vehicles: withVehicle(base, p.vehicle_id, (prev) => ({
          ...prev,
          activity: "charging",
          chargerId: p.charger_id,
          socPct: p.soc_before_pct,
          socUnknown: false,
          chargingPlannedEndMin: p.planned_end_min,
          updatedSeq: event.seq,
        })),
        chargers: withCharger(base, p.charger_id, (prev) => ({
          ...prev,
          status: "occupied",
          currentVehicleId: p.vehicle_id,
        })),
        log: appendLog(
          base.log,
          event,
          "charge",
          `CHARGE    ${p.vehicle_id} @ ${p.charger_id} (${p.soc_before_pct.toFixed(1)}%)`,
        ),
      };
    }

    case "charge.ended": {
      const p = event.payload;
      const sessionId = `S${event.seq}`;
      const session: ChargeSessionWorld = {
        sessionId,
        vehicleId: p.vehicle_id,
        chargerId: p.charger_id,
        startMin: p.start_min,
        endMin: p.end_min,
        waitMin: p.wait_min,
        energyKwh: p.energy_kwh,
        socBeforePct: p.soc_before_pct,
        socAfterPct: p.soc_after_pct,
        reason: p.reason,
      };
      return {
        ...base,
        vehicles: withVehicle(base, p.vehicle_id, (prev) => ({
          ...prev,
          activity: "idle",
          chargerId: null,
          socPct: p.soc_after_pct,
          socUnknown: false,
          socAlert: prev.qualityStatus === "valid" ? "ok" : "invalid",
          chargingPlannedEndMin: null,
          updatedSeq: event.seq,
        })),
        chargers: withCharger(base, p.charger_id, (prev) => ({
          ...prev,
          status: prev.stalePending ? "stale" : "available",
          currentVehicleId: null,
          stalePending: false,
        })),
        chargeSessions: { ...base.chargeSessions, [sessionId]: session },
        log: appendLog(
          base.log,
          event,
          "charge",
          `CHARGED   ${p.vehicle_id} @ ${p.charger_id} +${p.energy_kwh.toFixed(1)}kWh → ${p.soc_after_pct.toFixed(1)}%`,
        ),
      };
    }

    case "charge.cancelled": {
      const p = event.payload;
      const prevVehicle = base.vehicles[p.vehicle_id];
      const nextVehicles =
        prevVehicle !== undefined
          ? withVehicle(base, p.vehicle_id, (prev) => ({
              ...prev,
              activity: prev.activity === "queued" ? "idle" : prev.activity,
              chargerId: prev.chargerId === p.charger_id ? null : prev.chargerId,
              chargingPlannedEndMin: null,
              updatedSeq: event.seq,
            }))
          : base.vehicles;
      return {
        ...base,
        vehicles: nextVehicles,
        log: appendLog(
          base.log,
          event,
          "warn",
          `CHG DROP  ${p.vehicle_id} @ ${p.charger_id} (${p.reason})`,
        ),
      };
    }

    case "charger.outage": {
      const p = event.payload;
      return {
        ...base,
        chargers: withCharger(base, event.entity, (prev) => ({
          ...prev,
          status: "out_of_service",
          outageUntilMin: p.until_min,
          currentVehicleId: null,
        })),
        log: appendLog(
          base.log,
          event,
          "warn",
          `OUTAGE    ${event.entity} until ${p.until_min.toFixed(1)}m`,
        ),
      };
    }

    case "charger.restored": {
      return {
        ...base,
        chargers: withCharger(base, event.entity, (prev) => ({
          ...prev,
          status: prev.stalePending ? "stale" : "available",
          outageUntilMin: null,
          stalePending: false,
        })),
        log: appendLog(base.log, event, "info", `RESTORED  ${event.entity}`),
      };
    }

    case "charger.stale": {
      const p = event.payload;
      return {
        ...base,
        chargers: withCharger(base, event.entity, (prev) => {
          if (prev.status === "occupied" || prev.status === "out_of_service") {
            return { ...prev, staleSinceMin: p.stale_since_min, stalePending: true };
          }
          return { ...prev, status: "stale", staleSinceMin: p.stale_since_min };
        }),
        log: appendLog(base.log, event, "quality", `STALE     ${event.entity}`),
      };
    }

    case "soc.low": {
      const p = event.payload;
      return {
        ...base,
        vehicles: withVehicle(base, event.entity, (prev) => ({
          ...prev,
          socPct: p.soc_pct,
          socUnknown: false,
          socAlert: prev.socAlert === "critical" ? "critical" : "low",
          updatedSeq: event.seq,
        })),
        log: appendLog(
          base.log,
          event,
          "warn",
          `SOC LOW   ${event.entity} ${p.soc_pct.toFixed(1)}%`,
        ),
      };
    }

    case "soc.critical": {
      const p = event.payload;
      return {
        ...base,
        vehicles: withVehicle(base, event.entity, (prev) => ({
          ...prev,
          socPct: p.soc_pct,
          socUnknown: false,
          socAlert: "critical",
          updatedSeq: event.seq,
        })),
        log: appendLog(
          base.log,
          event,
          "warn",
          `CRITICAL  ${event.entity} ${p.soc_pct.toFixed(1)}% (reserve ${p.reserve_pct}%)`,
        ),
      };
    }

    case "soc.invalid": {
      const p = event.payload;
      return {
        ...base,
        vehicles: withVehicle(base, event.entity, (prev) => ({
          ...prev,
          activity:
            prev.activity === "idle" || prev.activity === "quarantined"
              ? "quarantined"
              : prev.activity,
          qualityStatus: p.fault_type,
          socAlert: "invalid",
          updatedSeq: event.seq,
        })),
        log: appendLog(base.log, event, "quality", `SOC BAD   ${event.entity} (${p.fault_type})`),
      };
    }

    case "disturbance.injected": {
      const p = event.payload;
      const dist: DisturbanceWorld = {
        disturbanceId: p.disturbance_id,
        eventType: p.event_type,
        targetId: p.target_id,
        magnitude: p.magnitude,
        unit: p.unit,
        status: "injected",
        applyAtMin: p.apply_at_min ?? event.t,
        startMin: null,
        durationMin: null,
        endMin: null,
      };
      return {
        ...base,
        disturbances: { ...base.disturbances, [p.disturbance_id]: dist },
        log: appendLog(
          base.log,
          event,
          "warn",
          `INJECTED  ${p.event_type} → ${p.target_id || "fleet"}`,
        ),
      };
    }

    case "disturbance.applied": {
      const p = event.payload;
      const prev = base.disturbances[p.disturbance_id];
      const dist: DisturbanceWorld = {
        disturbanceId: p.disturbance_id,
        eventType: p.event_type,
        targetId: p.target_id,
        magnitude: p.magnitude,
        unit: p.unit,
        status: "applied",
        applyAtMin: prev?.applyAtMin ?? p.start_min ?? event.t,
        startMin: p.start_min ?? event.t,
        durationMin: p.duration_min ?? prev?.durationMin ?? null,
        endMin:
          p.start_min !== undefined && p.duration_min !== undefined
            ? p.start_min + p.duration_min
            : (prev?.endMin ?? null),
      };
      return {
        ...base,
        disturbances: { ...base.disturbances, [p.disturbance_id]: dist },
        log: appendLog(
          base.log,
          event,
          "warn",
          `APPLIED   ${p.event_type} → ${p.target_id || "fleet"}`,
        ),
      };
    }

    case "disturbance.expired": {
      const p = event.payload;
      const prev = base.disturbances[p.disturbance_id];
      const dist: DisturbanceWorld = {
        disturbanceId: p.disturbance_id,
        eventType: p.event_type,
        targetId: p.target_id,
        magnitude: p.magnitude,
        unit: p.unit,
        status: "expired",
        applyAtMin: prev?.applyAtMin ?? null,
        startMin: prev?.startMin ?? null,
        durationMin: prev?.durationMin ?? null,
        endMin: p.end_min ?? event.t,
      };
      return {
        ...base,
        disturbances: { ...base.disturbances, [p.disturbance_id]: dist },
        log: appendLog(base.log, event, "info", `EXPIRED   ${p.event_type}`),
      };
    }

    case "quality.quarantined":
    case "quality.deduplicated":
    case "quality.stale": {
      const p = event.payload;
      const key = `${p.case_id}:${p.entity_id}:${event.type}`;
      const record: QualityRecordWorld = {
        key,
        caseId: p.case_id,
        entityType: p.entity_type,
        entityId: p.entity_id,
        faultType: p.fault_type,
        handling: p.handling,
        fieldName: p.field_name ?? null,
        injectedValue: p.injected_value ?? null,
        t: event.t,
        seq: event.seq,
      };
      let nextVehicles = base.vehicles;
      let nextChargers = base.chargers;
      if (event.type === "quality.quarantined" && p.entity_type === "vehicle") {
        const qualityStatus: QualityStatus =
          p.fault_type === "missing_soc" ? "missing_soc" : "soc_outlier";
        nextVehicles = withVehicle(base, p.entity_id, (prev) => ({
          ...prev,
          qualityStatus,
          socAlert: "invalid",
          updatedSeq: event.seq,
        }));
      } else if (event.type === "quality.stale" && p.entity_type === "charger") {
        nextChargers = withCharger(base, p.entity_id, (prev) =>
          prev.status === "occupied" || prev.status === "out_of_service"
            ? { ...prev, stalePending: true }
            : { ...prev, status: "stale" },
        );
      }
      return {
        ...base,
        vehicles: nextVehicles,
        chargers: nextChargers,
        qualityRecords: { ...base.qualityRecords, [key]: record },
        log: appendLog(
          base.log,
          event,
          "quality",
          `QUALITY   ${p.handling} ${p.entity_id} (${p.fault_type})`,
        ),
      };
    }

    case "plan.proposed": {
      const p = event.payload;
      const plan: PlanWorld = {
        planId: p.plan_id,
        planVersion: p.plan_version,
        baseRevision: p.base_revision,
        policy: p.policy,
        trigger: p.trigger,
        assignments: p.assignments,
        chargingSessions: p.charging_sessions,
        kpiDelta: { ...p.kpi_delta },
        status: "proposed",
        reason: null,
        actor: null,
        supersededBy: null,
      };
      return {
        ...base,
        plans: { ...base.plans, [p.plan_id]: plan },
        log: appendLog(
          base.log,
          event,
          "plan",
          `PLAN      ${p.plan_id} v${p.plan_version} (${p.trigger}, ${p.assignments} tasks)`,
        ),
      };
    }

    case "plan.approved":
    case "plan.rejected":
    case "plan.superseded": {
      const p = event.payload;
      const status =
        event.type === "plan.approved"
          ? "approved"
          : event.type === "plan.rejected"
            ? "rejected"
            : "superseded";
      const prev = base.plans[p.plan_id];
      const plan: PlanWorld = {
        planId: p.plan_id,
        planVersion: p.plan_version,
        baseRevision: prev?.baseRevision ?? null,
        policy: prev?.policy ?? null,
        trigger: prev?.trigger ?? null,
        assignments: prev?.assignments ?? 0,
        chargingSessions: prev?.chargingSessions ?? 0,
        kpiDelta: prev?.kpiDelta ?? {},
        status,
        reason: p.reason,
        actor: p.actor,
        supersededBy: p.superseded_by,
      };
      return {
        ...base,
        plans: { ...base.plans, [p.plan_id]: plan },
        log: appendLog(
          base.log,
          event,
          status === "rejected" ? "warn" : "plan",
          `PLAN      ${p.plan_id} ${status}${p.actor ? ` by ${p.actor}` : ""}`,
        ),
      };
    }

    default:
      return assertNever(event);
  }
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function asString(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function asNullableString(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function asNumber(value: unknown, fallback = 0): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function asNullableNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function levelToSocAlert(level: unknown, quality: QualityStatus): SocAlert {
  if (quality !== "valid") {
    return "invalid";
  }
  if (level === "critical") {
    return "critical";
  }
  if (level === "low") {
    return "low";
  }
  return "ok";
}

/**
 * Hydrate a `WorldState` from a serialized `Snapshot` or WS `SnapshotFrame`.
 *
 * Reads `portev.sim-state.v1` (`state.world`) when present and gracefully tolerates
 * empty or minimal snapshot payloads.
 */
export function hydrateFromSnapshot(
  prevState: WorldState,
  snapshot: SnapshotLike,
  context: SnapshotHydrateContext = {},
): WorldState {
  const root = asRecord(snapshot.state) ?? {};
  const worldRaw = asRecord(root.world) ?? {};
  const seq = snapshot.last_event_seq ?? snapshot.last_seq ?? prevState.lastSeq;

  const vehicles: Record<string, VehicleWorld> = {};
  for (const item of asArray(worldRaw.vehicles)) {
    const raw = asRecord(item);
    if (!raw) continue;
    const vehicleId = asString(raw.vehicle_id);
    if (!vehicleId) continue;
    const existing = prevState.vehicles[vehicleId];
    const stands = asRecord(raw.stands) ?? {};
    const whenFree = asRecord(raw.when_free) ?? {};
    const onTheWay = asRecord(raw.on_the_way);
    const workList = asArray(raw.work);
    const firstWork = asRecord(workList[0]);
    const firstAssignment = asRecord(firstWork?.assignment);
    const quality = (asString(raw.quality, "valid") as QualityStatus) || "valid";
    const capacity = context.batteryCapacities?.[vehicleId] ?? existing?.batteryCapacityKwh ?? null;
    const socKwh = asNullableNumber(stands.soc_kwh);
    let socPct: number;
    let socUnknown: boolean;
    if (socKwh === null) {
      socPct = existing?.socPct ?? 50;
      socUnknown = existing?.socUnknown ?? true;
    } else if (capacity !== null && capacity > 0) {
      socPct = Number(((socKwh / capacity) * 100).toFixed(3));
      socUnknown = false;
    } else if (existing && !existing.socUnknown) {
      socPct = existing.socPct;
      socUnknown = false;
    } else {
      socPct = 50;
      socUnknown = true;
    }

    const activity = (asString(raw.activity, "idle") as VehicleActivity) || "idle";
    const targetNode = onTheWay ? asNullableString(onTheWay.to_node) : null;
    const fromNode = onTheWay ? asNullableString(onTheWay.from_node) : null;
    const path = fromNode !== null && targetNode !== null ? [fromNode, targetNode] : null;

    vehicles[vehicleId] = {
      vehicleId,
      nodeId: asString(stands.node_id, existing?.nodeId ?? "N00"),
      activity,
      currentTaskId: asNullableString(firstAssignment?.task_id),
      targetNode,
      path,
      moveT0: onTheWay ? asNullableNumber(onTheWay.depart_min) : null,
      moveT1: onTheWay ? asNullableNumber(onTheWay.arrive_min) : null,
      movePurpose:
        activity === "moving_loaded" ? "loaded" : activity === "moving_empty" ? "empty" : null,
      socPct,
      departSocPct: existing?.departSocPct ?? null,
      freeFromMin: asNumber(whenFree.from_min, snapshot.sim_time_min),
      qualityStatus: quality,
      socAlert: levelToSocAlert(raw.level, quality),
      chargerId: asNullableString(raw.charger_id),
      delayedUntilMin: asNullableNumber(raw.delayed_until_min),
      chargingPlannedEndMin: existing?.chargingPlannedEndMin ?? null,
      updatedSeq: seq,
      batteryCapacityKwh: capacity,
      socUnknown,
    };
  }

  const dynamicTaskMeta: Record<
    string,
    {
      originNode: string;
      destinationNode: string;
      releaseMin: number;
      deadlineMin: number;
      priority: number;
    }
  > = {};
  for (const item of asArray(worldRaw.dynamic_tasks)) {
    const raw = asRecord(item);
    if (!raw) continue;
    const id = asString(raw.task_id);
    if (!id) continue;
    dynamicTaskMeta[id] = {
      originNode: asString(raw.origin_node),
      destinationNode: asString(raw.destination_node),
      releaseMin: asNumber(raw.release_min),
      deadlineMin: asNumber(raw.deadline_min),
      priority: asNumber(raw.priority, 2),
    };
  }

  const tasks: Record<string, TaskWorld> = {};
  for (const item of asArray(worldRaw.tasks)) {
    const raw = asRecord(item);
    if (!raw) continue;
    const taskId = asString(raw.task_id);
    if (!taskId) continue;
    const existing = prevState.tasks[taskId];
    const meta = dynamicTaskMeta[taskId] ?? context.taskMeta?.[taskId];
    tasks[taskId] = {
      taskId,
      status: (asString(raw.status, "pending") as TaskStatus) || "pending",
      vehicleId: asNullableString(raw.vehicle_id),
      originNode: meta?.originNode ?? existing?.originNode ?? null,
      destinationNode: meta?.destinationNode ?? existing?.destinationNode ?? null,
      releaseMin: meta?.releaseMin ?? existing?.releaseMin ?? null,
      deadlineMin: meta?.deadlineMin ?? existing?.deadlineMin ?? null,
      priority: meta?.priority ?? existing?.priority ?? null,
      planId: existing?.planId ?? null,
      planVersion: existing?.planVersion ?? null,
      plannedStartMin: asNullableNumber(raw.planned_start_min),
      plannedFinishMin: asNullableNumber(raw.planned_finish_min),
      actualStartMin: existing?.actualStartMin ?? null,
      actualFinishMin: existing?.actualFinishMin ?? null,
      tardinessMin: existing?.tardinessMin ?? null,
      onTime: existing?.onTime ?? null,
      energyKwh: existing?.energyKwh ?? null,
      unassignedReason: existing?.unassignedReason ?? null,
    };
  }

  const chargers: Record<string, ChargerWorld> = {};
  for (const item of asArray(worldRaw.chargers)) {
    const raw = asRecord(item);
    if (!raw) continue;
    const chargerId = asString(raw.charger_id);
    if (!chargerId) continue;
    const bookings: ChargerBookingWorld[] = [];
    for (const bItem of asArray(raw.bookings)) {
      const b = asRecord(bItem);
      if (!b) continue;
      const w = asRecord(b.window) ?? {};
      bookings.push({
        bookingId: asString(b.booking_id),
        vehicleId: asString(b.vehicle_id),
        taskId: asString(b.task_id),
        startMin: asNumber(w.start_min),
        endMin: asNumber(w.end_min),
        status: (asString(b.status, "active") as ChargerBookingWorld["status"]) || "active",
        energyKwh: asNumber(b.energy_kwh),
        planVersion: asNumber(b.plan_version, 1),
      });
    }
    const outagesRaw = asRecord(raw.outages) ?? {};
    const outages: Record<string, { start_min: number; end_min: number }> = {};
    let maxOutageEnd: number | null = null;
    for (const [key, val] of Object.entries(outagesRaw)) {
      const w = asRecord(val);
      if (!w) continue;
      const startMin = asNumber(w.start_min);
      const endMin = asNumber(w.end_min);
      outages[key] = { start_min: startMin, end_min: endMin };
      maxOutageEnd = maxOutageEnd === null ? endMin : Math.max(maxOutageEnd, endMin);
    }
    const status = (asString(raw.status, "available") as ChargerStatus) || "available";
    const occupyingVehicle =
      status === "occupied"
        ? (Object.values(vehicles).find(
            (v) => v.activity === "charging" && v.chargerId === chargerId,
          )?.vehicleId ?? null)
        : null;

    chargers[chargerId] = {
      chargerId,
      status,
      currentVehicleId: occupyingVehicle,
      outageUntilMin: status === "out_of_service" ? maxOutageEnd : null,
      staleSinceMin: prevState.chargers[chargerId]?.staleSinceMin ?? null,
      stalePending: raw.stale_pending === true,
      bookings,
      outages,
    };
  }

  const activeSet = new Set(asArray(worldRaw.active_disturbances).map((v) => asString(v)));
  const disturbances: Record<string, DisturbanceWorld> = {};
  for (const item of asArray(worldRaw.disturbances)) {
    const raw = asRecord(item);
    if (!raw) continue;
    const disturbanceId = asString(raw.event_id);
    if (!disturbanceId) continue;
    const startMin = asNullableNumber(raw.start_min);
    const durationMin = asNullableNumber(raw.duration_min);
    const isActive = activeSet.has(disturbanceId);
    disturbances[disturbanceId] = {
      disturbanceId,
      eventType: asString(raw.event_type, "charger_outage") as DisturbanceWorld["eventType"],
      targetId: asString(raw.target_id),
      magnitude: asNumber(raw.magnitude),
      unit: asString(raw.unit, "charger_count") as DisturbanceWorld["unit"],
      status: isActive ? "applied" : "injected",
      applyAtMin: startMin,
      startMin: isActive ? startMin : null,
      durationMin,
      endMin: isActive && startMin !== null && durationMin !== null ? startMin + durationMin : null,
    };
  }

  const kernel = asRecord(root.kernel) ?? {};
  const finished = asNullableString(kernel.finished);
  const status =
    finished === "completed"
      ? "finished"
      : finished === "cancelled"
        ? "cancelled"
        : finished === "failed"
          ? "failed"
          : prevState.status;

  return {
    ...prevState,
    runId: snapshot.run_id,
    scenarioId: asNullableString(root.scenario_id) ?? prevState.scenarioId,
    policy: asNullableString(root.policy) ?? prevState.policy,
    status,
    outcome:
      finished === "completed" || finished === "cancelled" || finished === "failed"
        ? finished
        : prevState.outcome,
    simTimeMin: snapshot.sim_time_min,
    shiftLengthMin: context.shiftLengthMin ?? prevState.shiftLengthMin,
    lastSeq: seq,
    snapshotSeq: snapshot.snapshot_seq,
    vehicles: Object.keys(vehicles).length > 0 ? vehicles : prevState.vehicles,
    tasks: Object.keys(tasks).length > 0 ? tasks : prevState.tasks,
    chargers: Object.keys(chargers).length > 0 ? chargers : prevState.chargers,
    disturbances: Object.keys(disturbances).length > 0 ? disturbances : prevState.disturbances,
  };
}

/** Build a `SnapshotHydrateContext` from scenario master data (vehicle capacities & task metadata). */
export function buildHydrateContextFromScenario(scenario: {
  shift_length_min?: number | null;
  vehicles?: ReadonlyArray<{ vehicle_id: string; battery_capacity_kwh: number }>;
  tasks?: ReadonlyArray<{
    task_id: string;
    origin_node: string;
    destination_node: string;
    release_min: number;
    deadline_min: number;
    priority: number;
  }>;
}): SnapshotHydrateContext {
  const batteryCapacities: Record<string, number> = {};
  for (const v of scenario.vehicles ?? []) {
    if (v.vehicle_id && Number.isFinite(v.battery_capacity_kwh) && v.battery_capacity_kwh > 0) {
      batteryCapacities[v.vehicle_id] = v.battery_capacity_kwh;
    }
  }
  const taskMeta: Record<
    string,
    {
      originNode: string;
      destinationNode: string;
      releaseMin: number;
      deadlineMin: number;
      priority: number;
    }
  > = {};
  for (const t of scenario.tasks ?? []) {
    if (t.task_id) {
      taskMeta[t.task_id] = {
        originNode: t.origin_node,
        destinationNode: t.destination_node,
        releaseMin: t.release_min,
        deadlineMin: t.deadline_min,
        priority: t.priority,
      };
    }
  }
  return {
    shiftLengthMin:
      typeof scenario.shift_length_min === "number" && Number.isFinite(scenario.shift_length_min)
        ? scenario.shift_length_min
        : undefined,
    batteryCapacities,
    taskMeta,
  };
}
