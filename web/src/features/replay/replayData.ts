// Ported and adapted from port-logic (优秀开源项目/port-logic/frontend/src/Evidence.tsx & relationships.ts), Apache-2.0.
// Pure event ledger filtering and ECharts series derivation for Replay Workbench inspection.

import type { ChargeSessionWorld, TaskWorld, WorldState } from "@/features/world";
import type { SimEvent } from "@/shared/api/generated/sim-event.v1";

export const REPLAY_SPEEDS = [1, 2, 5, 10, 30, 60] as const;

export type EntityKind = "vehicle" | "charger" | "task";

export interface SelectedEntity {
  kind: EntityKind;
  id: string;
}

export interface SocPoint {
  t: number;
  socPct: number;
  seq: number;
  label: string;
}

export interface ChargerInterval {
  kind: "session" | "outage";
  startMin: number;
  endMin: number;
  vehicleId: string | null;
  energyKwh: number | null;
  label: string;
}

export interface ReplayEventFilter {
  prefix?: string;
  entityQuery?: string;
  textQuery?: string;
  upToMin?: number | null;
}

/** Extract all entity IDs mentioned by a simulation event for relational tracing. */
export function eventEntities(event: SimEvent): string[] {
  const ids = new Set<string>([event.entity]);
  const p = event.payload as unknown as Record<string, unknown>;
  for (const key of ["vehicle_id", "task_id", "charger_id", "plan_id", "target_id"]) {
    const val = p[key];
    if (typeof val === "string" && val.length > 0) {
      ids.add(val);
    }
  }
  return [...ids];
}

/** Filter event log by type prefix, entity substring, full-text match, and replay cutoff time. */
export function filterReplayEvents(
  events: readonly SimEvent[],
  filter: ReplayEventFilter,
): SimEvent[] {
  const prefix = filter.prefix?.trim().toLowerCase() ?? "";
  const entityQ = filter.entityQuery?.trim().toLowerCase() ?? "";
  const textQ = filter.textQuery?.trim().toLowerCase() ?? "";
  const cutoff = filter.upToMin;

  const out: SimEvent[] = [];
  for (const ev of events) {
    if (cutoff !== undefined && cutoff !== null && ev.t > cutoff) {
      continue;
    }
    if (prefix && prefix !== "all" && !ev.type.toLowerCase().startsWith(prefix)) {
      continue;
    }
    if (entityQ) {
      const refs = eventEntities(ev);
      if (!refs.some((id) => id.toLowerCase().includes(entityQ))) {
        continue;
      }
    }
    if (textQ) {
      const hay = `${ev.seq} ${ev.type} ${ev.entity} ${JSON.stringify(ev.payload)}`.toLowerCase();
      if (!hay.includes(textQ)) {
        continue;
      }
    }
    out.push(ev);
  }
  return out;
}

/** Infer whether an entity ID represents a vehicle, charger, or task. */
export function inferEntityKind(id: string, state: WorldState): EntityKind | null {
  if (state.vehicles[id]) return "vehicle";
  if (state.chargers[id]) return "charger";
  if (state.tasks[id]) return "task";
  if (id.startsWith("V")) return "vehicle";
  if (id.startsWith("C")) return "charger";
  if (id.startsWith("T")) return "task";
  return null;
}

/** Extract chronological SOC% trajectory for `vehicleId` from run events. */
export function buildVehicleSocSeries(
  events: readonly SimEvent[],
  vehicleId: string,
  state?: WorldState,
): SocPoint[] {
  const points: SocPoint[] = [];

  for (const ev of events) {
    switch (ev.type) {
      case "vehicle.idle":
        if (ev.payload.vehicle_id === vehicleId) {
          points.push({
            t: ev.payload.since_min,
            socPct: ev.payload.soc_pct,
            seq: ev.seq,
            label: "空闲待命",
          });
        }
        break;
      case "vehicle.departed":
        if (ev.payload.vehicle_id === vehicleId) {
          points.push({
            t: ev.payload.depart_min,
            socPct: ev.payload.soc_pct,
            seq: ev.seq,
            label: `出发 ${ev.payload.from_node}→${ev.payload.to_node}`,
          });
        }
        break;
      case "vehicle.arrived":
        if (ev.payload.vehicle_id === vehicleId) {
          points.push({
            t: ev.payload.arrive_min,
            socPct: ev.payload.soc_pct,
            seq: ev.seq,
            label: `到达 ${ev.payload.node_id}`,
          });
        }
        break;
      case "charge.started":
        if (ev.payload.vehicle_id === vehicleId) {
          points.push({
            t: ev.payload.start_min,
            socPct: ev.payload.soc_before_pct,
            seq: ev.seq,
            label: `开始充电 ${ev.payload.charger_id}`,
          });
        }
        break;
      case "charge.ended":
        if (ev.payload.vehicle_id === vehicleId) {
          points.push({
            t: ev.payload.end_min,
            socPct: ev.payload.soc_after_pct,
            seq: ev.seq,
            label: `结束充电 ${ev.payload.charger_id}`,
          });
        }
        break;
      default:
        break;
    }
  }

  if (points.length === 0 && state?.vehicles[vehicleId]) {
    const v = state.vehicles[vehicleId]!;
    if (!v.socUnknown) {
      points.push({
        t: state.simTimeMin,
        socPct: v.socPct,
        seq: v.updatedSeq,
        label: v.activity,
      });
    }
  }

  return points.sort((a, b) => (a.t !== b.t ? a.t - b.t : a.seq - b.seq));
}

/** Collect all tasks associated with `vehicleId` from `WorldState`. */
export function tasksForVehicle(state: WorldState, vehicleId: string): TaskWorld[] {
  return Object.values(state.tasks)
    .filter((t) => t.vehicleId === vehicleId)
    .sort((a, b) => (a.releaseMin ?? 0) - (b.releaseMin ?? 0) || a.taskId.localeCompare(b.taskId));
}

/** Collect charging sessions for `vehicleId` or `chargerId` from `WorldState` and events. */
export function sessionsForEntity(
  state: WorldState,
  events: readonly SimEvent[],
  filter: { vehicleId?: string; chargerId?: string },
): ChargeSessionWorld[] {
  const byKey = new Map<string, ChargeSessionWorld>();

  for (const session of Object.values(state.chargeSessions)) {
    if (filter.vehicleId && session.vehicleId !== filter.vehicleId) continue;
    if (filter.chargerId && session.chargerId !== filter.chargerId) continue;
    byKey.set(`${session.vehicleId}@${session.chargerId}@${session.startMin}`, session);
  }

  // Enrich from full event log so completed or upcoming sessions are inspectable across the shift.
  for (const ev of events) {
    if (ev.type === "charge.ended") {
      const p = ev.payload;
      if (filter.vehicleId && p.vehicle_id !== filter.vehicleId) continue;
      if (filter.chargerId && p.charger_id !== filter.chargerId) continue;
      const key = `${p.vehicle_id}@${p.charger_id}@${p.start_min}`;
      byKey.set(key, {
        sessionId: key,
        vehicleId: p.vehicle_id,
        chargerId: p.charger_id,
        startMin: p.start_min,
        endMin: p.end_min,
        waitMin: p.wait_min,
        energyKwh: p.energy_kwh,
        socBeforePct: p.soc_before_pct,
        socAfterPct: p.soc_after_pct,
        reason: p.reason,
      });
    }
  }

  return [...byKey.values()].sort((a, b) => a.startMin - b.startMin);
}

/** Build timeline segments (charging sessions + outage intervals) for `chargerId`. */
export function buildChargerTimelineIntervals(
  events: readonly SimEvent[],
  state: WorldState,
  chargerId: string,
): ChargerInterval[] {
  const intervals: ChargerInterval[] = [];
  const sessionSeen = new Set<string>();

  for (const s of sessionsForEntity(state, events, { chargerId })) {
    sessionSeen.add(`${s.vehicleId}@${s.startMin}`);
    intervals.push({
      kind: "session",
      startMin: s.startMin,
      endMin: Math.max(s.startMin + 0.5, s.endMin),
      vehicleId: s.vehicleId,
      energyKwh: s.energyKwh,
      label: `${s.vehicleId} (${s.energyKwh.toFixed(1)} kWh)`,
    });
  }

  for (const ev of events) {
    if (ev.type === "charge.started" && ev.payload.charger_id === chargerId) {
      const key = `${ev.payload.vehicle_id}@${ev.payload.start_min}`;
      if (!sessionSeen.has(key)) {
        intervals.push({
          kind: "session",
          startMin: ev.payload.start_min,
          endMin: Math.max(ev.payload.start_min + 0.5, ev.payload.planned_end_min),
          vehicleId: ev.payload.vehicle_id,
          energyKwh: null,
          label: `${ev.payload.vehicle_id} 计划充电`,
        });
      }
    } else if (ev.type === "charger.outage" && ev.entity === chargerId) {
      intervals.push({
        kind: "outage",
        startMin: ev.t,
        endMin: Math.max(ev.t + 0.5, ev.payload.until_min),
        vehicleId: null,
        energyKwh: null,
        label: `停运 (${ev.t.toFixed(0)}–${ev.payload.until_min.toFixed(0)}m)`,
      });
    }
  }

  return intervals.sort((a, b) => a.startMin - b.startMin);
}
