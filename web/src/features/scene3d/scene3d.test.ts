import { act, render } from "@testing-library/react";
import { createElement } from "react";
import * as THREE from "three";
import { describe, expect, it, vi } from "vitest";

import {
  buildChargerStationGeometry,
  buildRoadMarkings,
  buildRoadNetworkGeometry,
  buildYardAndBerthGeometry,
  buildYardContainerInstances,
} from "./geometries";
import {
  buildCameraPresets,
  buildPortLayout,
  computeOverviewZoom,
  DEFAULT_SCENARIO_LAYOUT,
  nodePosition,
  shortChargerLabel,
} from "./layout";
import { MAT, METAL_MAT, PAINT_MAT, Parts, ROAD_MAT, RUBBER_MAT, SCENE_COLORS } from "./parts";
import {
  clampQuality,
  dprForQuality,
  getSceneViewState,
  MAX_DPR,
  setSceneView,
  stepQualityDown,
  stepQualityUp,
  useDetail,
  useQuality,
} from "./quality";
import { chargerStatusColor, createLabelTexture } from "./sprites";
import { createSceneTextures, disposeSceneTextures } from "./textures";
import { buildTruckGeometryBundle, disposeTruckGeometryBundle } from "./vehicleParts";
import { clearAllVehiclePoses, getLiveVehiclePose, publishVehiclePose } from "./vehiclePoses";

describe("Parts merged geometry builder", () => {
  it("merges boxes, cylinders, cones and rods into one vertex-colored BufferGeometry", () => {
    expect(MAT.roughness).toBeGreaterThan(0.5);
    expect(ROAD_MAT.roughness).toBeGreaterThan(0.85);
    expect(PAINT_MAT.roughness).toBeLessThan(0.5);
    expect(METAL_MAT.metalness).toBeGreaterThan(0.3);
    expect(RUBBER_MAT.roughness).toBeGreaterThan(0.9);

    const empty = new Parts().build();
    expect(empty.attributes.position).toBeUndefined();
    empty.dispose();

    const p = new Parts();
    p.box([1, 2, 3], [0, 1, 0], "#FF0000", 0.5);
    p.cyl(0.5, 2, [1, 0, 0], "#00FF00", "x", 8);
    p.cyl(0.5, 2, [0, 0, 1], "#0000FF", "y", 8);
    p.cyl(0.5, 2, [0, 1, 1], "#FFFF00", "z", 8);
    p.cone(0.5, 1, [2, 0, 0], "#FFFFFF", 6);
    p.rod([0, 0, 0], [1, 2, 0], 0.1, "#333333", 4);
    p.rod([1, 1, 1], [1, 1, 1], 0.1, "#333333", 4); // degenerate zero-length ignored
    p.add(new THREE.BoxGeometry(1, 1, 1).toNonIndexed(), "#123456");

    expect(p.count).toBe(7);
    const merged = p.build();
    expect(merged.attributes.position).toBeDefined();
    expect(merged.attributes.color).toBeDefined();
    // P2-02: merged geometry retains procedural box UVs for road surface detail maps
    expect(merged.attributes.uv).toBeDefined();
    expect(merged.attributes.uv!.count).toBe(merged.attributes.position!.count);
    expect(merged.boundingSphere).not.toBeNull();
    expect(p.count).toBe(0);
    merged.dispose();
  });
});

describe("Port 3D layout & geometries", () => {
  it("builds 12 nodes, 17 edges, 3 chargers and focus presets from default scenario", () => {
    const layout = buildPortLayout(DEFAULT_SCENARIO_LAYOUT);
    expect(layout.nodes).toHaveLength(12);
    expect(layout.edges).toHaveLength(17);
    expect(layout.chargers).toHaveLength(3);
    expect(nodePosition(layout, "N00")).toEqual(layout.nodeMap["N00"]!.pos);
    expect(nodePosition(layout, "MISSING")).toEqual([0, 0, 0]);

    const presets = buildCameraPresets(layout, {
      vehicleId: "V01",
      nodeId: "N06",
    });
    expect(presets.map((p) => p.key)).toEqual([
      "overview",
      "chargers",
      "charger:C01",
      "charger:C02",
      "charger:C03",
      "vehicle:V01",
    ]);
  });

  it("handles empty layout and edges referencing unknown nodes gracefully", () => {
    const empty = buildPortLayout({
      nodes: [],
      edges: [{ edge_id: "E1", from_node: "A", to_node: "B", distance_km: 1 }],
      chargers: [{ charger_id: "C1", node_id: "A", power_kw: 60 }],
    });
    expect(empty.nodes).toHaveLength(0);
    expect(empty.edges).toHaveLength(0);
    expect(buildCameraPresets(empty)).toHaveLength(3);

    expect(shortChargerLabel("S006-C01")).toBe("C01");
    expect(shortChargerLabel("C02")).toBe("C02");

    const layout = buildPortLayout();
    const wideZoom = computeOverviewZoom(layout, 800, 480);
    const narrowZoom = computeOverviewZoom(layout, 420, 480);
    const veryNarrowZoom = computeOverviewZoom(layout, 320, 480);
    expect(wideZoom).toBeGreaterThanOrEqual(5);
    expect(wideZoom).toBeLessThanOrEqual(24);
    expect(narrowZoom).toBeLessThanOrEqual(wideZoom);
    // Projected horizontal span of default 12-node bounds at camera [24,34,32] is ~49.2 world units;
    // at 420x480 canvas (available ~384px), zoom must keep all 12 node centers strictly inside canvas!
    expect(narrowZoom * 49.2).toBeLessThan(420 - 24);
    expect(veryNarrowZoom * 49.2).toBeLessThan(320 - 24);
    expect(veryNarrowZoom).toBeGreaterThanOrEqual(4);
  });

  it("generates merged road, berth, charger geometries and instanced markings/containers", () => {
    const layout = buildPortLayout();
    const roadGeo = buildRoadNetworkGeometry(layout);
    const berthGeo = buildYardAndBerthGeometry(layout);
    const chargerGeo = buildChargerStationGeometry();
    const markings = buildRoadMarkings(layout);
    const containers = buildYardContainerInstances(layout);

    expect(roadGeo.attributes.position!.count).toBeGreaterThan(100);
    expect(berthGeo.attributes.position!.count).toBeGreaterThan(100);
    expect(chargerGeo.attributes.position!.count).toBeGreaterThan(30);
    expect(markings.length).toBeGreaterThan(30);
    expect(containers.length).toBeGreaterThan(20);

    roadGeo.dispose();
    berthGeo.dispose();
    chargerGeo.dispose();
  });
});

describe("Scene quality tiers, DPR cap & sprite helpers", () => {
  it("caps DPR at 1.5 and steps quality tiers down/up cleanly", () => {
    setSceneView({ quality: 2, detail: false });
    expect(dprForQuality(2, 2.5)).toBe(MAX_DPR);
    expect(dprForQuality(2, 1.25)).toBe(1.25);
    expect(dprForQuality(2, Number.NaN)).toBe(1);
    expect(dprForQuality(1, 2.0)).toBe(1);
    expect(dprForQuality(0, 2.0)).toBe(1);
    expect(clampQuality(-1)).toBe(0);
    expect(clampQuality(5)).toBe(2);

    let capturedQ = 2;
    let capturedDetail = false;
    function Probe() {
      capturedQ = useQuality();
      capturedDetail = useDetail();
      return createElement("div", null, `${capturedQ}:${String(capturedDetail)}`);
    }
    render(createElement(Probe));

    act(() => {
      expect(stepQualityDown()).toBe(1);
      expect(stepQualityDown()).toBe(0);
      expect(stepQualityDown()).toBe(0);
      expect(stepQualityUp()).toBe(1);
      expect(stepQualityUp()).toBe(2);
      setSceneView({ detail: true });
    });
    expect(getSceneViewState()).toEqual({ quality: 2, detail: true });
    expect(capturedQ).toBe(2);
    expect(capturedDetail).toBe(true);
  });

  it("maps charger status colors and builds canvas label textures safely", () => {
    expect(chargerStatusColor("available")).toBe(SCENE_COLORS.chargerAvailable);
    expect(chargerStatusColor("occupied")).toBe(SCENE_COLORS.chargerOccupied);
    expect(chargerStatusColor("out_of_service")).toBe(SCENE_COLORS.chargerOutage);
    expect(chargerStatusColor("stale")).toBe(SCENE_COLORS.chargerStale);
    expect(chargerStatusColor(undefined)).toBe(SCENE_COLORS.chargerAvailable);

    // jsdom has no 2D canvas without mock -> gracefully returns null
    expect(createLabelTexture("C01")).toBeNull();

    const ctxMock = {
      clearRect: vi.fn(),
      fillStyle: "",
      strokeStyle: "",
      lineWidth: 0,
      font: "",
      textAlign: "center",
      textBaseline: "middle",
      beginPath: vi.fn(),
      roundRect: vi.fn(),
      fill: vi.fn(),
      stroke: vi.fn(),
      fillText: vi.fn(),
    };
    const origCreate = document.createElement.bind(document);
    vi.spyOn(document, "createElement").mockImplementation(((tag: string) => {
      if (tag === "canvas") {
        return {
          width: 0,
          height: 0,
          getContext: () => ctxMock,
        } as unknown as HTMLCanvasElement;
      }
      return origCreate(tag);
    }) as typeof document.createElement);

    const tex = createLabelTexture("C01", "N00 · 60kW");
    expect(tex).toBeInstanceOf(THREE.CanvasTexture);
    expect(ctxMock.fillText).toHaveBeenCalledTimes(2);
    tex?.dispose();

    // Procedural surface textures return null when 2D context is unavailable and dispose cleanly when available
    vi.restoreAllMocks();
    const noCtxBundle = createSceneTextures();
    expect(noCtxBundle.water).toBeNull();
    expect(noCtxBundle.paving).toBeNull();
    expect(noCtxBundle.containerCorrugation).toBeNull();
    disposeSceneTextures(noCtxBundle);

    const drawCtxMock = {
      ...ctxMock,
      fillRect: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      closePath: vi.fn(),
    };
    vi.spyOn(document, "createElement").mockImplementation(((tag: string) => {
      if (tag === "canvas") {
        return {
          width: 0,
          height: 0,
          getContext: () => drawCtxMock,
        } as unknown as HTMLCanvasElement;
      }
      return origCreate(tag);
    }) as typeof document.createElement);
    const fullBundle = createSceneTextures();
    expect(fullBundle.water).toBeInstanceOf(THREE.CanvasTexture);
    expect(fullBundle.paving).toBeInstanceOf(THREE.CanvasTexture);
    expect(fullBundle.containerCorrugation).toBeInstanceOf(THREE.CanvasTexture);
    expect(fullBundle.roadGrain).toBeInstanceOf(THREE.CanvasTexture);
    const waterDispose = vi.spyOn(fullBundle.water!, "dispose");
    const pavingDispose = vi.spyOn(fullBundle.paving!, "dispose");
    const containerDispose = vi.spyOn(fullBundle.containerCorrugation!, "dispose");
    const grainDispose = vi.spyOn(fullBundle.roadGrain!, "dispose");
    disposeSceneTextures(fullBundle);
    expect(waterDispose).toHaveBeenCalledTimes(1);
    expect(pavingDispose).toHaveBeenCalledTimes(1);
    expect(containerDispose).toHaveBeenCalledTimes(1);
    expect(grainDispose).toHaveBeenCalledTimes(1);
    vi.restoreAllMocks();

    // P2-06 live interpolated pose registry & P2-03 20-segment tire bundle
    publishVehiclePose("V01", { x: 12.5, y: 0, z: -4.2, yaw: 0.5 });
    expect(getLiveVehiclePose("V01")).toEqual({ x: 12.5, y: 0, z: -4.2, yaw: 0.5 });
    clearAllVehiclePoses();
    expect(getLiveVehiclePose("V01")).toBeUndefined();

    const truckBundle = buildTruckGeometryBundle();
    expect(truckBundle.tires.attributes.position!.count).toBeGreaterThan(400);
    disposeTruckGeometryBundle(truckBundle);
  });
});
