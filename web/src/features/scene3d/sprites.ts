import * as THREE from "three";

import type { ChargerStatus } from "@/features/world";

import { SCENE_COLORS } from "./parts";

export function chargerStatusColor(status?: ChargerStatus): string {
  switch (status) {
    case "occupied":
      return SCENE_COLORS.chargerOccupied;
    case "out_of_service":
      return SCENE_COLORS.chargerOutage;
    case "stale":
      return SCENE_COLORS.chargerStale;
    case "available":
    default:
      return SCENE_COLORS.chargerAvailable;
  }
}

export function createLabelTexture(
  title: string,
  subtitle?: string,
  accentColor: string = SCENE_COLORS.steel,
): THREE.CanvasTexture | null {
  if (typeof document === "undefined") {
    return null;
  }
  const canvas = document.createElement("canvas");
  canvas.width = 256;
  canvas.height = 96;
  const ctx = canvas.getContext("2d");
  if (!ctx) {
    return null;
  }

  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.fillStyle = "rgba(255, 253, 249, 0.92)";
  ctx.strokeStyle = accentColor;
  ctx.lineWidth = 4;
  ctx.beginPath();
  ctx.roundRect(6, 6, canvas.width - 12, canvas.height - 12, 16);
  ctx.fill();
  ctx.stroke();

  ctx.fillStyle = "#1E293B";
  ctx.font = "700 30px system-ui, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(title, canvas.width / 2, subtitle ? 36 : 48);

  if (subtitle) {
    ctx.fillStyle = "#475569";
    ctx.font = "600 22px system-ui, sans-serif";
    ctx.fillText(subtitle, canvas.width / 2, 68);
  }

  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.minFilter = THREE.LinearFilter;
  texture.generateMipmaps = false;
  return texture;
}
