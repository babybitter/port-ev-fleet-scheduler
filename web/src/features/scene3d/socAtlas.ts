// Ported atlas-instancing pattern from PortDB (优秀开源项目/PortDB/frontend/src/scene.tsx), Apache-2.0.
// Renders all vehicle SOC/status badges in a single InstancedMesh draw call (no DOM <Html>).

import * as THREE from "three";

import { interpolateVehicleSoc, resolveVehicleAppearance } from "./vehicleMotion";
import type { VehicleWorld } from "@/features/world";

export const SOC_ATLAS_COLS = 8;
export const SOC_ATLAS_ROWS = 16;
export const SOC_TILE_QUARANTINED = 101;
export const SOC_TILE_DELAYED = 102;
export const SOC_TILE_UNKNOWN = 103;
export const MAX_VEHICLE_INSTANCES = 32;

const TILE_W = 128;
const TILE_H = 32;

/** Select atlas tile index (`0..100` SOC% or special status tile) for a vehicle. */
export function selectSocTileIndex(vehicle: VehicleWorld, simNowMin: number): number {
  const appearance = resolveVehicleAppearance(vehicle, simNowMin);
  if (appearance.isQuarantined) {
    return SOC_TILE_QUARANTINED;
  }
  if (appearance.isDelayed) {
    return SOC_TILE_DELAYED;
  }
  if (vehicle.socUnknown) {
    return SOC_TILE_UNKNOWN;
  }
  const pct = Math.round(interpolateVehicleSoc(vehicle, simNowMin));
  return Math.max(0, Math.min(100, pct));
}

/** Select pill background tint color matching vehicle SOC alert and operational mode. */
export function selectSocTintColor(vehicle: VehicleWorld, simNowMin: number): string {
  const appearance = resolveVehicleAppearance(vehicle, simNowMin);
  if (appearance.isQuarantined) {
    return "#E9D5FF";
  }
  if (appearance.isDelayed) {
    return "#FECACA";
  }
  if (vehicle.socUnknown) {
    return "#E2E8F0";
  }
  if (appearance.isCharging) {
    return "#BAE6FD";
  }
  const pct = interpolateVehicleSoc(vehicle, simNowMin);
  if (vehicle.socAlert === "critical" || vehicle.socAlert === "invalid" || pct < 20) {
    return "#FCA5A5";
  }
  if (vehicle.socAlert === "low" || pct < 35) {
    return "#FDE68A";
  }
  return "#BBF7D0";
}

function drawAtlasTile(
  ctx: CanvasRenderingContext2D,
  canvasHeight: number,
  tileIndex: number,
  text: string,
  accentBarColor?: string,
): void {
  const col = tileIndex % SOC_ATLAS_COLS;
  const row = Math.floor(tileIndex / SOC_ATLAS_COLS);
  const x = col * TILE_W;
  const y = canvasHeight - (row + 1) * TILE_H;

  ctx.fillStyle = "#FFFFFF";
  ctx.fillRect(x + 2, y + 2, TILE_W - 4, TILE_H - 4);
  ctx.strokeStyle = "#334155";
  ctx.lineWidth = 2;
  ctx.strokeRect(x + 2, y + 2, TILE_W - 4, TILE_H - 4);

  if (accentBarColor) {
    ctx.fillStyle = accentBarColor;
    ctx.fillRect(x + 4, y + 4, 8, TILE_H - 8);
  }

  ctx.fillStyle = "#0F172A";
  ctx.font = "700 18px 'Plus Jakarta Sans', 'Segoe UI', system-ui, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(text, x + TILE_W / 2 + (accentBarColor ? 3 : 0), y + TILE_H / 2 + 1);
}

/** Build shared 1024x512 CanvasTexture atlas containing 0..100% and status badge tiles. */
export function createSocAtlasTexture(): THREE.CanvasTexture | null {
  if (typeof document === "undefined") {
    return null;
  }
  const canvas = document.createElement("canvas");
  canvas.width = TILE_W * SOC_ATLAS_COLS;
  canvas.height = TILE_H * SOC_ATLAS_ROWS;
  const ctx = canvas.getContext("2d");
  if (!ctx) {
    return null;
  }

  ctx.clearRect(0, 0, canvas.width, canvas.height);

  for (let pct = 0; pct <= 100; pct++) {
    drawAtlasTile(ctx, canvas.height, pct, `${pct}%`);
  }
  drawAtlasTile(ctx, canvas.height, SOC_TILE_QUARANTINED, "隔离", "#9333EA");
  drawAtlasTile(ctx, canvas.height, SOC_TILE_DELAYED, "延迟", "#DC2626");
  drawAtlasTile(ctx, canvas.height, SOC_TILE_UNKNOWN, "未知", "#64748B");

  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.generateMipmaps = false;
  texture.minFilter = THREE.LinearFilter;
  texture.magFilter = THREE.LinearFilter;
  return texture;
}

/** Build instanced billboard material sampling atlas tile `aTile` per truck instance. */
export function createSocBillboardMaterial(map: THREE.Texture | null): THREE.MeshBasicMaterial {
  const mat = new THREE.MeshBasicMaterial({
    map: map ?? undefined,
    transparent: true,
    depthWrite: false,
    toneMapped: false,
    side: THREE.DoubleSide,
  });
  if (map) {
    mat.onBeforeCompile = (shader) => {
      shader.vertexShader = shader.vertexShader
        .replace("#include <common>", "#include <common>\nattribute float aTile;")
        .replace(
          "#include <uv_vertex>",
          `#include <uv_vertex>
#ifdef USE_MAP
  vMapUv = vec2(
    (vMapUv.x * 0.94 + 0.03 + mod(aTile, ${SOC_ATLAS_COLS.toFixed(1)})) / ${SOC_ATLAS_COLS.toFixed(1)},
    (vMapUv.y * 0.94 + 0.03 + floor(aTile / ${SOC_ATLAS_COLS.toFixed(1)})) / ${SOC_ATLAS_ROWS.toFixed(1)}
  );
#endif`,
        );
    };
  }
  return mat;
}
