import { describe, expect, it } from "vitest";

import type { VehicleWorld } from "@/features/world";

import { buildPortLayout, nodePosition } from "./layout";
import {
  EXP_EASE_RATE,
  expEaseAlpha,
  interpolateVehicleSoc,
  MAX_DT_S,
  resolveVehicleAppearance,
  sampleVehiclePathPose,
  shortestAngleDelta,
  stepSmoothedPose,
} from "./vehicleMotion";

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
    socPct: 75,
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

describe("vehicleMotion", () => {
  it("computes exponential ease alpha 1 - exp(-dt * 9) and clamps dt", () => {
    expect(expEaseAlpha(0)).toBe(0);
    expect(expEaseAlpha(-0.5)).toBe(0);
    expect(expEaseAlpha(1 / 60)).toBeCloseTo(1 - Math.exp(-(1 / 60) * EXP_EASE_RATE), 8);
    expect(expEaseAlpha(2.0)).toBeCloseTo(1 - Math.exp(-MAX_DT_S * EXP_EASE_RATE), 8);
  });

  it("wraps shortest angular deltas cleanly across +/- PI", () => {
    expect(shortestAngleDelta(0, 0)).toBeCloseTo(0, 8);
    expect(shortestAngleDelta(Math.PI - 0.1, -Math.PI + 0.1)).toBeCloseTo(0.2, 6);
    expect(shortestAngleDelta(-Math.PI + 0.1, Math.PI - 0.1)).toBeCloseTo(-0.2, 6);
  });

  it("steps smoothed pose toward target with 1 - exp(-dt * 9) and preserves on dt <= 0", () => {
    const cur = { x: 0, y: 0, z: 0, yaw: Math.PI - 0.05 };
    const tgt = { x: 10, y: 2, z: -4, yaw: -Math.PI + 0.05 };
    const noStep = stepSmoothedPose(cur, tgt, 0);
    expect(noStep).toEqual(cur);

    const next = stepSmoothedPose(cur, tgt, 1 / 60);
    const alpha = 1 - Math.exp(-(1 / 60) * 9);
    expect(next.x).toBeCloseTo(10 * alpha, 6);
    expect(next.y).toBeCloseTo(2 * alpha, 6);
    expect(next.z).toBeCloseTo(-4 * alpha, 6);
    // Shortest yaw moves +0.1 * alpha instead of rotating ~2*PI backward
    expect(next.yaw).toBeCloseTo(cur.yaw + 0.1 * alpha, 6);
  });

  it("interpolates multi-hop vehicle path proportionally by Euclidean distance", () => {
    const layout = buildPortLayout();
    const n0 = nodePosition(layout, "N00");
    const n1 = nodePosition(layout, "N01");
    const n2 = nodePosition(layout, "N02");
    const len01 = Math.hypot(n1[0] - n0[0], n1[2] - n0[2]);
    const len12 = Math.hypot(n2[0] - n1[0], n2[2] - n1[2]);
    const total = len01 + len12;

    const moving = makeVehicle({
      activity: "moving_loaded",
      path: ["N00", "N01", "N02"],
      moveT0: 10,
      moveT1: 20,
      targetNode: "N02",
    });

    // Clamped at start
    const startPose = sampleVehiclePathPose(moving, layout, 5);
    expect(startPose.x).toBeCloseTo(n0[0], 5);
    expect(startPose.z).toBeCloseTo(n0[2], 5);

    // Mid-journey sample matching edge ratio
    const frac = len01 / total;
    const junctionT = 10 + 10 * frac;
    const midPose = sampleVehiclePathPose(moving, layout, junctionT);
    expect(midPose.x).toBeCloseTo(n1[0], 4);
    expect(midPose.z).toBeCloseTo(n1[2], 4);

    // Past moveT1 clamps to destination node
    const endPose = sampleVehiclePathPose(moving, layout, 25);
    expect(endPose.x).toBeCloseTo(n2[0], 5);
    expect(endPose.z).toBeCloseTo(n2[2], 5);
  });

  it("snaps charging trucks into charger bay and disperses stationary co-located trucks", () => {
    const layout = buildPortLayout();
    const charger = layout.chargers[0]!;
    const charging = makeVehicle({
      activity: "charging",
      nodeId: charger.nodeId,
      chargerId: charger.chargerId,
    });
    const chPose = sampleVehiclePathPose(charging, layout, 15);
    expect(chPose.x).toBeCloseTo(charger.bayPos[0], 5);
    expect(chPose.z).toBeCloseTo(charger.bayPos[2], 5);

    const parked0 = sampleVehiclePathPose(makeVehicle({ nodeId: "N00" }), layout, 0, 0, 4);
    const parked1 = sampleVehiclePathPose(makeVehicle({ nodeId: "N00" }), layout, 0, 1, 4);
    expect(Math.hypot(parked0.x - parked1.x, parked0.z - parked1.z)).toBeGreaterThan(0.8);

    // Degenerate zero-length path falls back cleanly to nodePosition
    const sameNodePath = makeVehicle({
      nodeId: "N03",
      path: ["N03", "N03"],
      moveT0: 1,
      moveT1: 5,
    });
    const fallback = sampleVehiclePathPose(sameNodePath, layout, 3);
    expect(fallback.x).toBeCloseTo(nodePosition(layout, "N03")[0], 5);

    // Unknown charger falls back cleanly to stationary node position
    const unknownCharger = makeVehicle({
      activity: "charging",
      nodeId: "N00",
      chargerId: "C99",
    });
    expect(sampleVehiclePathPose(unknownCharger, layout, 3).x).toBeCloseTo(
      nodePosition(layout, "N00")[0],
      5,
    );
    expect(interpolateVehicleSoc(makeVehicle({ socPct: Number.NaN }), 0)).toBe(0);
  });

  it("interpolates SOC during travel and resolves appearances for every operational mode", () => {
    const travel = makeVehicle({
      activity: "moving_empty",
      departSocPct: 80,
      socPct: 60,
      moveT0: 10,
      moveT1: 20,
    });
    expect(interpolateVehicleSoc(travel, 15)).toBeCloseTo(70, 5);
    expect(interpolateVehicleSoc(travel, 25)).toBe(60);

    expect(resolveVehicleAppearance(makeVehicle({ activity: "idle" }), 0)).toMatchObject({
      mode: "idle",
      hasCargo: false,
      beaconColor: null,
    });
    expect(resolveVehicleAppearance(makeVehicle({ activity: "moving_loaded" }), 0)).toMatchObject({
      mode: "moving_loaded",
      hasCargo: true,
    });
    expect(resolveVehicleAppearance(makeVehicle({ activity: "moving_empty" }), 0)).toMatchObject({
      mode: "moving_empty",
      hasCargo: false,
    });
    expect(resolveVehicleAppearance(makeVehicle({ activity: "charging" }), 0)).toMatchObject({
      mode: "charging",
      isCharging: true,
    });
    expect(
      resolveVehicleAppearance(makeVehicle({ qualityStatus: "soc_outlier" }), 0),
    ).toMatchObject({
      mode: "quarantined",
      isQuarantined: true,
    });
    expect(resolveVehicleAppearance(makeVehicle({ delayedUntilMin: 30 }), 25)).toMatchObject({
      mode: "delayed",
      isDelayed: true,
    });
    expect(resolveVehicleAppearance(makeVehicle({ socAlert: "critical" }), 0).beaconColor).toBe(
      "#EF4444",
    );
    expect(
      resolveVehicleAppearance(makeVehicle({ activity: "moving_empty", socAlert: "low" }), 0)
        .beaconColor,
    ).toBe("#F59E0B");
  });
});
