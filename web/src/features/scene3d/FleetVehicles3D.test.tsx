import { fireEvent, render } from "@testing-library/react";
import * as THREE from "three";
import { describe, expect, it, vi } from "vitest";

import { WorldStore } from "@/features/world";

const { frameCallbacks, storeInstance } = vi.hoisted(() => ({
  frameCallbacks: [] as Array<(state: { camera: THREE.OrthographicCamera }, dt: number) => void>,
  storeInstance: { current: null as WorldStore | null },
}));

vi.mock("@react-three/fiber", () => ({
  useFrame: (cb: (state: { camera: THREE.OrthographicCamera }, dt: number) => void) => {
    frameCallbacks.push(cb);
  },
}));

vi.mock("@/features/world", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/features/world")>();
  const store = new mod.WorldStore({ notifyIntervalMs: 0, playoutDelayS: 0 });
  storeInstance.current = store;
  return {
    ...mod,
    worldStore: store,
    useWorldSelect: <T,>(
      selector: (s: import("@/features/world").WorldState, st: WorldStore) => T,
    ): T => mod.useWorldSelect(selector, store),
  };
});

import { FleetVehicles3D } from "./FleetVehicles3D";
import { buildPortLayout } from "./layout";

describe("FleetVehicles3D", () => {
  it("animates vehicles in useFrame with zero React re-renders during movement updates", () => {
    const store = storeInstance.current!;
    store.reset("R-TEST-3D");
    store.ingestEvents(
      [
        {
          seq: 1,
          t: 0,
          type: "vehicle.idle",
          entity: "V01",
          payload: { vehicle_id: "V01", node_id: "N00", since_min: 0, soc_pct: 80 },
        },
        {
          seq: 2,
          t: 0,
          type: "vehicle.idle",
          entity: "V02",
          payload: { vehicle_id: "V02", node_id: "N06", since_min: 0, soc_pct: 32 },
        },
        {
          seq: 3,
          t: 0,
          type: "vehicle.idle",
          entity: "V03",
          payload: { vehicle_id: "V03", node_id: "N03", since_min: 0, soc_pct: 60 },
        },
        {
          seq: 4,
          t: 1,
          type: "task.released",
          entity: "T001",
          payload: {
            task_id: "T001",
            vehicle_id: null,
            origin_node: "N00",
            destination_node: "N05",
            release_min: 1,
            deadline_min: 40,
            priority: 2,
          },
        },
        {
          seq: 5,
          t: 2,
          type: "task.assigned",
          entity: "T001",
          payload: {
            task_id: "T001",
            vehicle_id: "V01",
            plan_id: "P1",
            plan_version: 1,
            planned_start_min: 10,
            planned_finish_min: 20,
          },
        },
        {
          seq: 6,
          t: 10,
          type: "vehicle.departed",
          entity: "V01",
          payload: {
            vehicle_id: "V01",
            from_node: "N00",
            to_node: "N05",
            path: ["N00", "N02", "N05"],
            depart_min: 10,
            arrive_min: 20,
            soc_pct: 75,
            purpose: "loaded",
          },
        },
        {
          seq: 7,
          t: 10,
          type: "vehicle.delayed",
          entity: "V03",
          payload: {
            vehicle_id: "V03",
            delay_min: 15,
            until_min: 25,
            reason: "traffic",
            task_id: null,
          },
        },
        {
          seq: 8,
          t: 10,
          type: "charge.started",
          entity: "V02",
          payload: {
            vehicle_id: "V02",
            charger_id: "C02",
            start_min: 10,
            wait_min: 1,
            soc_before_pct: 32,
            planned_end_min: 22,
          },
        },
      ],
      { immediate: true },
    );

    let renderCount = 0;
    const onSelectVehicle = vi.fn();
    function Harness({ selectedVehicleId }: { selectedVehicleId: string | null }) {
      renderCount++;
      return (
        <FleetVehicles3D
          layout={buildPortLayout()}
          selectedVehicleId={selectedVehicleId}
          onSelectVehicle={onSelectVehicle}
        />
      );
    }

    frameCallbacks.length = 0;
    const { container, rerender, unmount } = render(<Harness selectedVehicleId="V01" />);
    expect(renderCount).toBe(1);
    expect(frameCallbacks.length).toBeGreaterThanOrEqual(4);

    // Hydrate Three.js properties on jsdom placeholder elements so useFrame animations run end-to-end.
    for (const el of container.querySelectorAll("group, mesh")) {
      Object.assign(el, {
        position: new THREE.Vector3(),
        rotation: new THREE.Euler(),
        scale: new THREE.Vector3(1, 1, 1),
        visible: true,
        geometry: null,
      });
    }
    for (const matEl of container.querySelectorAll("meshbasicmaterial")) {
      Object.assign(matEl, { color: new THREE.Color() });
    }
    const instEl = container.querySelector("instancedmesh");
    if (instEl) {
      const aTile = new THREE.InstancedBufferAttribute(new Float32Array(32), 1);
      const geo = new THREE.PlaneGeometry();
      geo.setAttribute("aTile", aTile);
      Object.assign(instEl, {
        count: 0,
        geometry: geo,
        instanceMatrix: { needsUpdate: false },
        instanceColor: { needsUpdate: false },
        setMatrixAt: vi.fn(),
        setColorAt: vi.fn(),
        computeBoundingSphere: vi.fn(),
      });
    }

    const camera = new THREE.OrthographicCamera();
    store.clock = { t: 14, at: performance.now(), speed: 60, paused: true, rate: 1 };
    for (const cb of frameCallbacks) {
      cb({ camera }, 1 / 60);
    }

    const truckEl = container.querySelector('group[name="truck-V01"]') as unknown as HTMLElement & {
      position: THREE.Vector3;
    };
    expect(truckEl.position.length()).toBeGreaterThan(0);
    fireEvent.click(truckEl);
    expect(onSelectVehicle).toHaveBeenCalledWith("V01");

    // Verify TaskEndpointHighlights enabled both origin & destination marker groups for selected V01
    const taskHighlights = container.querySelector(
      'group[name="task-endpoint-highlights"]',
    ) as HTMLElement;
    const childGroups = taskHighlights.querySelectorAll(":scope > group") as NodeListOf<
      HTMLElement & { visible?: boolean }
    >;
    expect(childGroups[0]?.visible).toBe(true);
    expect(childGroups[1]?.visible).toBe(true);

    // Delayed unselected V03 shows status halo; once selected, BOTH status halo and selection ring stay visible
    const truckV03 = container.querySelector('group[name="truck-V03"]') as HTMLElement;
    const statusHalo = truckV03.querySelector('mesh[name="status-halo"]') as HTMLElement & {
      visible?: boolean;
    };
    const selectRing = truckV03.querySelector('mesh[name="selection-ring"]') as HTMLElement & {
      visible?: boolean;
    };
    expect(statusHalo.visible).toBe(true);
    expect(selectRing.visible).toBe(false);

    // Advance clock + emit arrival event: FleetVehicles3D must NOT re-render during playback ticks!
    store.ingestEvents(
      [
        {
          seq: 9,
          t: 15,
          type: "vehicle.arrived",
          entity: "V01",
          payload: {
            vehicle_id: "V01",
            node_id: "N05",
            arrive_min: 15,
            soc_pct: 66,
            distance_km: 1.4,
            task_id: "T001",
          },
        },
      ],
      { immediate: true },
    );
    store.clock = { t: 18, at: performance.now(), speed: 60, paused: true, rate: 1 };
    for (const cb of frameCallbacks) {
      cb({ camera }, 1 / 60);
    }

    expect(renderCount).toBe(1);
    for (const cb of frameCallbacks) {
      cb({ camera }, 1 / 60);
    }
    // Selecting delayed V03 keeps BOTH its red status halo AND outer selection ring active, then clearing hides task endpoints
    rerender(<Harness selectedVehicleId="V03" />);
    expect(renderCount).toBe(2);
    for (const cb of frameCallbacks) {
      cb({ camera }, 1 / 60);
    }
    expect(statusHalo.visible).toBe(true);
    expect(selectRing.visible).toBe(true);
    rerender(<Harness selectedVehicleId={null} />);
    expect(renderCount).toBe(3);
    for (const cb of frameCallbacks) {
      cb({ camera }, 1 / 60);
    }
    expect(childGroups[0]?.visible).toBe(false);
    expect(childGroups[1]?.visible).toBe(false);
    unmount();
  });
});
