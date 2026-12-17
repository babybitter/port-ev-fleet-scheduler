import * as THREE from "three";
import { describe, expect, it, vi } from "vitest";

import type { VehicleWorld } from "@/features/world";

import {
  createSocAtlasTexture,
  createSocBillboardMaterial,
  selectSocTileIndex,
  selectSocTintColor,
  SOC_TILE_DELAYED,
  SOC_TILE_QUARANTINED,
  SOC_TILE_UNKNOWN,
} from "./socAtlas";
import { buildTruckGeometryBundle, disposeTruckGeometryBundle } from "./vehicleParts";

function makeVehicle(overrides: Partial<VehicleWorld> = {}): VehicleWorld {
  return {
    vehicleId: "V01",
    nodeId: "N00",
    activity: "idle",
    currentTaskId: null,
    targetNode: null,
    path: null,
    moveT0: null,
    moveT1: null,
    movePurpose: null,
    socPct: 68,
    departSocPct: null,
    freeFromMin: 0,
    qualityStatus: "valid",
    socAlert: "ok",
    chargerId: null,
    delayedUntilMin: null,
    chargingPlannedEndMin: null,
    updatedSeq: 1,
    batteryCapacityKwh: 280,
    ...overrides,
  };
}

describe("socAtlas & vehicleParts", () => {
  it("selects SOC tile index and pill tint across states", () => {
    expect(selectSocTileIndex(makeVehicle({ socPct: 68.4 }), 0)).toBe(68);
    expect(selectSocTintColor(makeVehicle({ socPct: 68 }), 0)).toBe("#BBF7D0");

    expect(selectSocTileIndex(makeVehicle({ activity: "quarantined" }), 0)).toBe(
      SOC_TILE_QUARANTINED,
    );
    expect(selectSocTintColor(makeVehicle({ qualityStatus: "missing_soc" }), 0)).toBe("#E9D5FF");

    expect(selectSocTileIndex(makeVehicle({ activity: "unavailable" }), 0)).toBe(SOC_TILE_DELAYED);
    expect(selectSocTintColor(makeVehicle({ delayedUntilMin: 40 }), 10)).toBe("#FECACA");
    expect(selectSocTileIndex(makeVehicle({ socUnknown: true }), 0)).toBe(SOC_TILE_UNKNOWN);
    expect(selectSocTintColor(makeVehicle({ socUnknown: true }), 0)).toBe("#E2E8F0");

    expect(selectSocTintColor(makeVehicle({ activity: "charging" }), 0)).toBe("#BAE6FD");
    expect(selectSocTintColor(makeVehicle({ socAlert: "critical", socPct: 12 }), 0)).toBe(
      "#FCA5A5",
    );
    expect(selectSocTintColor(makeVehicle({ socAlert: "low", socPct: 28 }), 0)).toBe("#FDE68A");
  });

  it("renders CanvasTexture atlas and injects UV tile shader hook", () => {
    const fakeCtx = {
      clearRect: vi.fn(),
      fillRect: vi.fn(),
      strokeRect: vi.fn(),
      fillText: vi.fn(),
      fillStyle: "",
      strokeStyle: "",
      lineWidth: 1,
      font: "",
      textAlign: "left",
      textBaseline: "alphabetic",
    };
    const origGetContext = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = vi.fn(
      () => fakeCtx as unknown as CanvasRenderingContext2D,
    ) as unknown as typeof origGetContext;

    const tex = createSocAtlasTexture();
    expect(tex).not.toBeNull();
    // 101 percent tiles + 3 special tiles (隔离, 延迟, 未知) = 104 fillText calls
    expect(fakeCtx.fillText).toHaveBeenCalledTimes(104);

    const mat = createSocBillboardMaterial(tex);
    const shader = {
      vertexShader: "#include <common>\nvoid main() {\n#include <uv_vertex>\n}",
    } as unknown as THREE.WebGLProgramParametersWithUniforms;
    mat.onBeforeCompile(shader, {} as THREE.WebGLRenderer);
    expect(shader.vertexShader).toContain("attribute float aTile;");
    expect(shader.vertexShader).toContain("vMapUv = vec2");

    mat.dispose();
    tex?.dispose();
    HTMLCanvasElement.prototype.getContext = origGetContext;
  });

  it("builds and disposes merged truck geometry variants cleanly", () => {
    const bundle = buildTruckGeometryBundle();
    expect(bundle.chassis.attributes.position?.count).toBeGreaterThan(20);
    expect(bundle.cargo.attributes.position?.count).toBeGreaterThan(10);
    expect(Object.keys(bundle.cabByMode)).toEqual([
      "idle",
      "moving_empty",
      "moving_loaded",
      "charging",
      "quarantined",
      "delayed",
    ]);
    disposeTruckGeometryBundle(bundle);
  });
});
