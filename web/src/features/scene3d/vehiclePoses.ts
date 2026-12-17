// Lightweight module-level registry of live interpolated 3D vehicle poses (zero React re-renders).
// Used by Rig camera focusing / optional follow mode and PortSceneView hover HUD.

import type { VehiclePose } from "./vehicleMotion";

const livePoses = new Map<string, VehiclePose>();

export function publishVehiclePose(vehicleId: string, pose: VehiclePose): void {
  livePoses.set(vehicleId, pose);
}

export function clearVehiclePose(vehicleId: string): void {
  livePoses.delete(vehicleId);
}

export function getLiveVehiclePose(vehicleId: string): VehiclePose | undefined {
  return livePoses.get(vehicleId);
}

export function clearAllVehiclePoses(): void {
  livePoses.clear();
}
