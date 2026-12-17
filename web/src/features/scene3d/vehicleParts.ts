// Ported and adapted from PortDB (优秀开源项目/PortDB/frontend/src/models.tsx), Apache-2.0.
// Single-draw-call merged vertex-colored electric port tractor + detachable container geometry.

import * as THREE from "three";

import { Parts, SCENE_COLORS } from "./parts";
import type { VehicleVisualMode } from "./vehicleMotion";

export interface TruckGeometryBundle {
  chassis: THREE.BufferGeometry;
  tires: THREE.BufferGeometry;
  glass: THREE.BufferGeometry;
  glow: THREE.BufferGeometry;
  detail: THREE.BufferGeometry;
  cargo: THREE.BufferGeometry;
  cabByMode: Record<VehicleVisualMode, THREE.BufferGeometry>;
}

const MODE_CAB_COLORS: Record<VehicleVisualMode, string> = {
  idle: "#D97706",
  moving_empty: "#F59E0B",
  moving_loaded: "#2563EB",
  charging: "#0EA5E9",
  quarantined: "#9333EA",
  delayed: "#DC2626",
};

function buildCabGeometry(tint: string): THREE.BufferGeometry {
  return new Parts()
    .box([0.52, 0.56, 0.68], [0.88, 0.46, 0], tint)
    .box([0.34, 0.14, 0.62], [0.82, 0.8, 0], tint)
    .build();
}

export function buildTruckGeometryBundle(): TruckGeometryBundle {
  const chassis = new Parts()
    // Front bumper and frame spine
    .box([0.09, 0.11, 0.72], [1.18, 0.2, 0], SCENE_COLORS.steel)
    .box([2.12, 0.09, 0.24], [0.1, 0.24, 0], SCENE_COLORS.steel)
    // Flatbed deck supporting a 20ft/40ft container
    .box([1.48, 0.08, 0.64], [-0.28, 0.36, 0], SCENE_COLORS.steel)
    // Under-chassis EV battery pack housing
    .box([0.62, 0.14, 0.54], [0.16, 0.16, 0], "#1E293B");

  const tires = new Parts();
  for (const x of [0.88, 0.36, -0.52, -0.82]) {
    for (const z of [-0.31, 0.31]) {
      tires.cyl(0.14, 0.1, [x, 0.14, z], "#222533", "z", 20);
    }
  }

  const glass = new Parts()
    .box([0.03, 0.22, 0.56], [1.145, 0.56, 0], SCENE_COLORS.glass)
    .box([0.26, 0.16, 0.01], [0.9, 0.58, 0.345], SCENE_COLORS.glass)
    .box([0.26, 0.16, 0.01], [0.9, 0.58, -0.345], SCENE_COLORS.glass);

  const glow = new Parts()
    .box([0.02, 0.07, 0.1], [1.21, 0.28, 0.22], "#FFE8B0")
    .box([0.02, 0.07, 0.1], [1.21, 0.28, -0.22], "#FFE8B0")
    .box([0.02, 0.06, 0.09], [-1.03, 0.32, 0.24], "#E0503A")
    .box([0.02, 0.06, 0.09], [-1.03, 0.32, -0.24], "#E0503A");

  const detail = new Parts()
    .box([0.03, 0.12, 0.05], [1.12, 0.6, 0.39], SCENE_COLORS.steel)
    .box([0.03, 0.12, 0.05], [1.12, 0.6, -0.39], SCENE_COLORS.steel)
    .box([0.16, 0.1, 0.02], [0.68, 0.18, 0.37], "#2B2D42")
    .box([0.16, 0.1, 0.02], [0.68, 0.18, -0.37], "#2B2D42");

  for (const x of [0.88, 0.36, -0.52, -0.82]) {
    for (const z of [-0.365, 0.365]) {
      detail.cyl(0.06, 0.015, [x, 0.14, z], SCENE_COLORS.hub, "z", 16);
    }
  }

  // Container cargo mounted on flatbed only when activity === "moving_loaded"
  const cargo = new Parts()
    .box([1.36, 0.56, 0.6], [-0.28, 0.68, 0], "#5B8FB9")
    .box([1.38, 0.05, 0.62], [-0.28, 0.96, 0], "#3D5A80");

  return {
    chassis: chassis.build(),
    tires: tires.build(),
    glass: glass.build(),
    glow: glow.build(),
    detail: detail.build(),
    cargo: cargo.build(),
    cabByMode: {
      idle: buildCabGeometry(MODE_CAB_COLORS.idle),
      moving_empty: buildCabGeometry(MODE_CAB_COLORS.moving_empty),
      moving_loaded: buildCabGeometry(MODE_CAB_COLORS.moving_loaded),
      charging: buildCabGeometry(MODE_CAB_COLORS.charging),
      quarantined: buildCabGeometry(MODE_CAB_COLORS.quarantined),
      delayed: buildCabGeometry(MODE_CAB_COLORS.delayed),
    },
  };
}

export function disposeTruckGeometryBundle(bundle: TruckGeometryBundle): void {
  bundle.chassis.dispose();
  bundle.tires.dispose();
  bundle.glass.dispose();
  bundle.glow.dispose();
  bundle.detail.dispose();
  bundle.cargo.dispose();
  for (const geo of Object.values(bundle.cabByMode)) {
    geo.dispose();
  }
}
