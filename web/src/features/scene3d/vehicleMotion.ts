import type { VehicleWorld } from "@/features/world";

import { nodePosition, type PortLayout3D } from "./layout";
import type { V3 } from "./parts";

export const EXP_EASE_RATE = 9;
export const MAX_DT_S = 0.1;

export type VehicleVisualMode =
  "idle" | "moving_empty" | "moving_loaded" | "charging" | "quarantined" | "delayed";

export interface VehiclePose {
  x: number;
  y: number;
  z: number;
  yaw: number;
}

export interface VehicleAppearance {
  mode: VehicleVisualMode;
  hasCargo: boolean;
  isCharging: boolean;
  isQuarantined: boolean;
  isDelayed: boolean;
  hasSocAlert: boolean;
  accentColor: string;
  beaconColor: string | null;
}

/** Exponential smoothing factor `1 - exp(-dt * 9)` matching PortDB track easing. */
export function expEaseAlpha(dtSeconds: number, rate = EXP_EASE_RATE): number {
  if (dtSeconds <= 0) {
    return 0;
  }
  const clamped = Math.min(dtSeconds, MAX_DT_S);
  return 1 - Math.exp(-clamped * rate);
}

/** Shortest signed angle difference from `fromRad` to `toRad` in `[-PI, PI]`. */
export function shortestAngleDelta(fromRad: number, toRad: number): number {
  const diff = toRad - fromRad;
  return Math.atan2(Math.sin(diff), Math.cos(diff));
}

/** Smoothly advance `current` toward `target` using `1 - exp(-dt * 9)`. */
export function stepSmoothedPose(
  current: VehiclePose,
  target: VehiclePose,
  dtSeconds: number,
  out: VehiclePose = { x: 0, y: 0, z: 0, yaw: 0 },
): VehiclePose {
  const alpha = expEaseAlpha(dtSeconds);
  if (alpha <= 0) {
    out.x = current.x;
    out.y = current.y;
    out.z = current.z;
    out.yaw = current.yaw;
    return out;
  }
  out.x = current.x + (target.x - current.x) * alpha;
  out.y = current.y + (target.y - current.y) * alpha;
  out.z = current.z + (target.z - current.z) * alpha;
  out.yaw = current.yaw + shortestAngleDelta(current.yaw, target.yaw) * alpha;
  return out;
}

/** Cache cumulative polyline segment lengths per `(vehicle, layout, path, moveT0, moveT1)` to eliminate per-frame array allocations. */
interface CachedPathGeometry {
  pts: V3[];
  segLens: number[];
  totalLen: number;
}

const pathGeomCache = new WeakMap<
  VehicleWorld,
  { layout: PortLayout3D; geom: CachedPathGeometry }
>();

function getCachedPathGeometry(
  vehicle: VehicleWorld,
  path: readonly string[],
  layout: PortLayout3D,
): CachedPathGeometry {
  const hit = pathGeomCache.get(vehicle);
  if (hit && hit.layout === layout) {
    return hit.geom;
  }
  const pts = path.map((nodeId) => nodePosition(layout, nodeId));
  const segLens: number[] = [];
  let totalLen = 0;
  for (let i = 0; i < pts.length - 1; i++) {
    const a = pts[i]!;
    const b = pts[i + 1]!;
    const len = Math.hypot(b[0] - a[0], b[2] - a[2]);
    segLens.push(len);
    totalLen += len;
  }
  const geom: CachedPathGeometry = { pts, segLens, totalLen };
  pathGeomCache.set(vehicle, { layout, geom });
  return geom;
}

/** Sample path position and heading yaw across a multi-hop node polyline. */
export function sampleVehiclePathPose(
  vehicle: VehicleWorld,
  layout: PortLayout3D,
  simNowMin: number,
  slotIndex = 0,
  slotCount = 1,
): VehiclePose {
  // Active charging truck aligns cleanly in its charger bay facing the pedestal.
  if (vehicle.activity === "charging" && vehicle.chargerId) {
    const charger = layout.chargers.find((ch) => ch.chargerId === vehicle.chargerId);
    if (charger) {
      const dx = charger.pos[0] - charger.bayPos[0];
      const dz = charger.pos[2] - charger.bayPos[2];
      return {
        x: charger.bayPos[0],
        y: 0,
        z: charger.bayPos[2],
        yaw: Math.hypot(dx, dz) > 1e-4 ? Math.atan2(-dz, dx) : 0,
      };
    }
  }

  // Moving vehicle interpolates proportionally across segment lengths between moveT0..moveT1.
  const path = vehicle.path;
  if (
    path &&
    path.length >= 2 &&
    vehicle.moveT0 !== null &&
    vehicle.moveT1 !== null &&
    vehicle.moveT1 > vehicle.moveT0
  ) {
    const { pts, segLens, totalLen } = getCachedPathGeometry(vehicle, path, layout);

    if (totalLen > 1e-4) {
      const rawU = (simNowMin - vehicle.moveT0) / (vehicle.moveT1 - vehicle.moveT0);
      const u = Math.max(0, Math.min(1, rawU));
      const targetDist = u * totalLen;
      let walked = 0;

      for (let i = 0; i < segLens.length; i++) {
        const len = segLens[i]!;
        const a = pts[i]!;
        const b = pts[i + 1]!;
        if (walked + len >= targetDist || i === segLens.length - 1) {
          const localU = len > 1e-4 ? Math.max(0, Math.min(1, (targetDist - walked) / len)) : 1;
          const dx = b[0] - a[0];
          const dz = b[2] - a[2];
          return {
            x: a[0] + dx * localU,
            y: 0,
            z: a[2] + dz * localU,
            yaw: len > 1e-4 ? Math.atan2(-dz, dx) : 0,
          };
        }
        walked += len;
      }
    }
  }

  // Stationary trucks at the same node fan out slightly so silhouettes never clip into one spot.
  const base = nodePosition(layout, vehicle.nodeId);
  if (slotCount <= 1) {
    return { x: base[0], y: 0, z: base[2], yaw: 0 };
  }
  const angle = (slotIndex / slotCount) * Math.PI * 2;
  const radius = Math.min(1.6, 0.75 + slotCount * 0.08);
  return {
    x: base[0] + Math.cos(angle) * radius,
    y: 0,
    z: base[2] + Math.sin(angle) * radius,
    yaw: 0,
  };
}

/** Interpolate SOC smoothly during travel or queued-to-charging telemetry gaps. */
export function interpolateVehicleSoc(vehicle: VehicleWorld, simNowMin: number): number {
  const baseSoc = Number.isFinite(vehicle.socPct) ? vehicle.socPct : 0;
  if (
    vehicle.departSocPct !== null &&
    vehicle.moveT0 !== null &&
    vehicle.moveT1 !== null &&
    vehicle.moveT1 > vehicle.moveT0 &&
    simNowMin >= vehicle.moveT0 &&
    simNowMin < vehicle.moveT1 &&
    (vehicle.activity === "moving_empty" || vehicle.activity === "moving_loaded")
  ) {
    const u = Math.max(
      0,
      Math.min(1, (simNowMin - vehicle.moveT0) / (vehicle.moveT1 - vehicle.moveT0)),
    );
    const interpolated = vehicle.departSocPct + (baseSoc - vehicle.departSocPct) * u;
    return Math.max(0, Math.min(100, interpolated));
  }
  return Math.max(0, Math.min(100, baseSoc));
}

/** Classify vehicle appearance & alert flags from store state and simulation clock. */
export function resolveVehicleAppearance(
  vehicle: VehicleWorld,
  simNowMin: number,
): VehicleAppearance {
  const isQuarantined =
    vehicle.activity === "quarantined" ||
    vehicle.qualityStatus === "missing_soc" ||
    vehicle.qualityStatus === "soc_outlier" ||
    vehicle.qualityStatus === "stale";
  const isDelayed =
    vehicle.activity === "unavailable" ||
    (vehicle.delayedUntilMin !== null && simNowMin < vehicle.delayedUntilMin);
  const isCharging = vehicle.activity === "charging";
  const hasCargo = vehicle.activity === "moving_loaded";
  const hasSocAlert = vehicle.socAlert !== "ok";

  let mode: VehicleVisualMode = "idle";
  let accentColor = "#E9C46A";
  let beaconColor: string | null = null;

  if (isQuarantined) {
    mode = "quarantined";
    accentColor = "#9333EA";
    beaconColor = "#A855F7";
  } else if (isDelayed) {
    mode = "delayed";
    accentColor = "#DC2626";
    beaconColor = "#EF4444";
  } else if (isCharging) {
    mode = "charging";
    accentColor = "#0EA5E9";
    beaconColor = "#22C55E";
  } else if (hasCargo) {
    mode = "moving_loaded";
    accentColor = "#2563EB";
    beaconColor = hasSocAlert ? "#F59E0B" : null;
  } else if (vehicle.activity === "moving_empty") {
    mode = "moving_empty";
    accentColor = "#F59E0B";
    beaconColor = hasSocAlert ? "#F59E0B" : null;
  } else if (hasSocAlert) {
    beaconColor =
      vehicle.socAlert === "critical" || vehicle.socAlert === "invalid" ? "#EF4444" : "#F59E0B";
  }

  return {
    mode,
    hasCargo,
    isCharging,
    isQuarantined,
    isDelayed,
    hasSocAlert,
    accentColor,
    beaconColor,
  };
}
