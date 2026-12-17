import type { ThreeEvent } from "@react-three/fiber";
import { useFrame } from "@react-three/fiber";
import { type MutableRefObject, useEffect, useMemo, useRef } from "react";
import * as THREE from "three";

import { useWorldSelect, type VehicleWorld, worldStore } from "@/features/world";

import { nodePosition, type PortLayout3D } from "./layout";
import { GLASS, GLOW, METAL_MAT, PAINT_MAT, RUBBER_MAT } from "./parts";
import { useDetail } from "./quality";
import {
  createSocAtlasTexture,
  createSocBillboardMaterial,
  MAX_VEHICLE_INSTANCES,
  selectSocTileIndex,
  selectSocTintColor,
} from "./socAtlas";
import {
  interpolateVehicleSoc,
  resolveVehicleAppearance,
  sampleVehiclePathPose,
  stepSmoothedPose,
  type VehiclePose,
} from "./vehicleMotion";
import {
  buildTruckGeometryBundle,
  disposeTruckGeometryBundle,
  type TruckGeometryBundle,
} from "./vehicleParts";
import { clearVehiclePose, publishVehiclePose } from "./vehiclePoses";

export interface FleetVehicles3DProps {
  layout: PortLayout3D;
  selectedVehicleId?: string | null;
  onSelectVehicle?: (vehicleId: string | null) => void;
}

interface SlotCacheEntry {
  ids: string;
  slots: Map<string, { slotIndex: number; slotCount: number }>;
}

/** Resolve stationary peer slots per node, recomputing only when membership or node assignment changes. */
function resolveVehicleSlot(
  cacheRef: MutableRefObject<Map<string, SlotCacheEntry>>,
  vehicles: Readonly<Record<string, VehicleWorld>>,
  target: VehicleWorld,
): { slotIndex: number; slotCount: number } {
  if (
    target.activity === "moving_empty" ||
    target.activity === "moving_loaded" ||
    target.activity === "charging"
  ) {
    return { slotIndex: 0, slotCount: 1 };
  }
  const nodeId = target.nodeId ?? "";
  const peers = Object.values(vehicles)
    .filter(
      (v) =>
        (v.nodeId ?? "") === nodeId &&
        v.activity !== "moving_empty" &&
        v.activity !== "moving_loaded" &&
        v.activity !== "charging",
    )
    .sort((a, b) => a.vehicleId.localeCompare(b.vehicleId));
  const idsKey = peers.map((v) => v.vehicleId).join(",");
  let entry = cacheRef.current.get(nodeId);
  if (!entry || entry.ids !== idsKey) {
    const slots = new Map<string, { slotIndex: number; slotCount: number }>();
    peers.forEach((v, idx) =>
      slots.set(v.vehicleId, { slotIndex: idx, slotCount: Math.max(1, peers.length) }),
    );
    entry = { ids: idsKey, slots };
    cacheRef.current.set(nodeId, entry);
  }
  return entry.slots.get(target.vehicleId) ?? { slotIndex: 0, slotCount: 1 };
}

function TruckUnit({
  vehicleId,
  layout,
  bundle,
  selected,
  livePosesRef,
  slotCacheRef,
  onSelect,
}: {
  vehicleId: string;
  layout: PortLayout3D;
  bundle: TruckGeometryBundle;
  selected: boolean;
  livePosesRef: MutableRefObject<Map<string, VehiclePose>>;
  slotCacheRef: MutableRefObject<Map<string, SlotCacheEntry>>;
  onSelect?: (id: string) => void;
}) {
  const detail = useDetail();
  const groupRef = useRef<THREE.Group | null>(null);
  const cabRef = useRef<THREE.Mesh | null>(null);
  const cargoRef = useRef<THREE.Mesh | null>(null);
  const beaconMatRef = useRef<THREE.MeshBasicMaterial | null>(null);
  const beaconMeshRef = useRef<THREE.Mesh | null>(null);
  const haloMeshRef = useRef<THREE.Mesh | null>(null);
  const haloMatRef = useRef<THREE.MeshBasicMaterial | null>(null);
  const selectRingRef = useRef<THREE.Mesh | null>(null);
  const chargePulseRef = useRef<THREE.Mesh | null>(null);
  const poseRef = useRef<VehiclePose | null>(null);
  const lastModeRef = useRef<string>("idle");

  useEffect(() => {
    const map = livePosesRef.current;
    return () => {
      map.delete(vehicleId);
      clearVehiclePose(vehicleId);
    };
  }, [livePosesRef, vehicleId]);

  useFrame((_, dt) => {
    const group = groupRef.current;
    if (!group?.position) {
      return;
    }
    const state = worldStore.getState();
    const vehicle = state.vehicles[vehicleId];
    if (!vehicle) {
      group.visible = false;
      return;
    }
    group.visible = true;

    const nowMin = worldStore.simNow();
    const slotInfo = resolveVehicleSlot(slotCacheRef, state.vehicles, vehicle);
    const targetPose = sampleVehiclePathPose(
      vehicle,
      layout,
      nowMin,
      slotInfo.slotIndex,
      slotInfo.slotCount,
    );

    if (poseRef.current === null) {
      poseRef.current = { ...targetPose };
    } else {
      stepSmoothedPose(poseRef.current, targetPose, dt, poseRef.current);
    }

    const pose = poseRef.current;
    group.position.set(pose.x, pose.y, pose.z);
    group.rotation.y = pose.yaw;
    livePosesRef.current.set(vehicleId, pose);
    publishVehiclePose(vehicleId, pose);

    const appearance = resolveVehicleAppearance(vehicle, nowMin);

    if (cabRef.current && lastModeRef.current !== appearance.mode) {
      cabRef.current.geometry = bundle.cabByMode[appearance.mode];
      lastModeRef.current = appearance.mode;
    }
    if (cargoRef.current) {
      cargoRef.current.visible = appearance.hasCargo;
    }

    // Overhead warning/charging beacon strobe
    if (beaconMeshRef.current && beaconMatRef.current) {
      const showBeacon = appearance.beaconColor !== null;
      beaconMeshRef.current.visible = showBeacon;
      if (showBeacon && appearance.beaconColor) {
        const pulse = 0.5 + 0.5 * Math.sin(performance.now() * 0.01);
        beaconMatRef.current.color.set(appearance.beaconColor);
        beaconMeshRef.current.scale.setScalar(0.85 + pulse * 0.45);
      }
    }

    // Ground operational status ring (quarantine / delay / charging) — never overridden by selection
    if (haloMeshRef.current && haloMatRef.current) {
      const showStatusHalo =
        appearance.isQuarantined || appearance.isDelayed || appearance.isCharging;
      haloMeshRef.current.visible = showStatusHalo;
      if (showStatusHalo) {
        const haloColor = appearance.isQuarantined
          ? "#9333EA"
          : appearance.isDelayed
            ? "#DC2626"
            : "#0EA5E9";
        haloMatRef.current.color.set(haloColor);
        const pulse = appearance.isCharging ? 1 + 0.08 * Math.sin(performance.now() * 0.006) : 1;
        haloMeshRef.current.scale.setScalar(pulse);
      }
    }

    // Dedicated outer selection ring (independent of status halo)
    if (selectRingRef.current) {
      selectRingRef.current.visible = selected;
    }

    // Subtle charging battery wave indicator rising above truck flatbed
    if (chargePulseRef.current) {
      chargePulseRef.current.visible = appearance.isCharging;
      if (appearance.isCharging) {
        const phase = (performance.now() * 0.002) % 1;
        const soc = interpolateVehicleSoc(vehicle, nowMin);
        const fill = Math.max(0.25, soc / 100);
        chargePulseRef.current.position.y = 0.72 + phase * 0.65;
        chargePulseRef.current.scale.set(fill + phase * 0.22, 1, fill + phase * 0.22);
      }
    }
  });

  const handleClick = (e: ThreeEvent<MouseEvent>) => {
    e.stopPropagation();
    onSelect?.(vehicleId);
  };

  return (
    <group ref={groupRef} name={`truck-${vehicleId}`} onClick={handleClick}>
      <mesh
        ref={cabRef}
        geometry={bundle.cabByMode.idle}
        material={PAINT_MAT}
        castShadow
        receiveShadow
      />
      <mesh geometry={bundle.chassis} material={METAL_MAT} castShadow receiveShadow />
      <mesh geometry={bundle.tires} material={RUBBER_MAT} castShadow />
      <mesh geometry={bundle.glass} material={GLASS} />
      <mesh geometry={bundle.glow} material={GLOW} />
      {detail && <mesh geometry={bundle.detail} material={METAL_MAT} />}
      <mesh
        ref={cargoRef}
        geometry={bundle.cargo}
        material={PAINT_MAT}
        visible={false}
        castShadow
      />

      {/* Overhead beacon for charging / low SOC / quarantine / delay alerts */}
      <mesh ref={beaconMeshRef} position={[0.88, 1.04, 0]} visible={false}>
        <sphereGeometry args={[0.14, 10, 10]} />
        <meshBasicMaterial ref={beaconMatRef} color="#F59E0B" toneMapped={false} />
      </mesh>

      {/* Ground status ring for quarantine, delay, or charging (never overridden by selection) */}
      <mesh
        name="status-halo"
        ref={haloMeshRef}
        rotation-x={-Math.PI / 2}
        position={[0.05, 0.085, 0]}
        visible={false}
      >
        <ringGeometry args={[1.32, 1.54, 24]} />
        <meshBasicMaterial
          ref={haloMatRef}
          color="#0EA5E9"
          transparent
          opacity={0.84}
          side={THREE.DoubleSide}
          depthWrite={false}
          polygonOffset
          polygonOffsetFactor={-1}
          toneMapped={false}
        />
      </mesh>

      {/* Dedicated outer selection ring (coexists cleanly with status halo) */}
      <mesh
        name="selection-ring"
        ref={selectRingRef}
        rotation-x={-Math.PI / 2}
        position={[0.05, 0.095, 0]}
        visible={selected}
      >
        <ringGeometry args={[1.66, 1.92, 28]} />
        <meshBasicMaterial
          color="#F59E0B"
          transparent
          opacity={0.96}
          side={THREE.DoubleSide}
          depthWrite={false}
          polygonOffset
          polygonOffsetFactor={-2}
          toneMapped={false}
        />
      </mesh>

      {/* Subtle rising energy pulse while charging */}
      <mesh ref={chargePulseRef} rotation-x={-Math.PI / 2} position={[0, 0.8, 0]} visible={false}>
        <ringGeometry args={[0.28, 0.42, 16]} />
        <meshBasicMaterial
          color="#22C55E"
          transparent
          opacity={0.44}
          side={THREE.DoubleSide}
          depthWrite={false}
          toneMapped={false}
        />
      </mesh>
    </group>
  );
}

function SocBadgesInstanced({
  livePosesRef,
}: {
  livePosesRef: MutableRefObject<Map<string, VehiclePose>>;
}) {
  const meshRef = useRef<THREE.InstancedMesh | null>(null);
  const atlas = useMemo(() => createSocAtlasTexture(), []);
  const material = useMemo(() => createSocBillboardMaterial(atlas), [atlas]);
  const geo = useMemo(() => {
    const g = new THREE.PlaneGeometry(2.05, 0.52);
    g.setAttribute(
      "aTile",
      new THREE.InstancedBufferAttribute(new Float32Array(MAX_VEHICLE_INSTANCES), 1),
    );
    return g;
  }, []);

  const scratch = useMemo(
    () => ({
      mat: new THREE.Matrix4(),
      pos: new THREE.Vector3(),
      scale: new THREE.Vector3(1, 1, 1),
      color: new THREE.Color(),
    }),
    [],
  );

  useEffect(() => {
    return () => {
      geo.dispose();
      material.dispose();
      atlas?.dispose();
    };
  }, [geo, material, atlas]);

  useFrame(({ camera }) => {
    const mesh = meshRef.current;
    if (!mesh || typeof mesh.setMatrixAt !== "function") {
      return;
    }
    const state = worldStore.getState();
    const nowMin = worldStore.simNow();
    const tiles = mesh.geometry?.attributes?.aTile as THREE.InstancedBufferAttribute | undefined;
    const ids = Object.keys(state.vehicles).sort();

    const zoom = Math.max(6, (camera as THREE.OrthographicCamera).zoom || 16);
    const targetWorldH = Math.max(0.42, Math.min(1.65, 20 / zoom));
    const badgeScale = targetWorldH / 0.52;
    scratch.scale.set(badgeScale, badgeScale, 1);

    let count = 0;
    for (const id of ids) {
      if (count >= MAX_VEHICLE_INSTANCES) {
        break;
      }
      const vehicle = state.vehicles[id];
      const pose = livePosesRef.current.get(id);
      if (!vehicle || !pose) {
        continue;
      }
      scratch.pos.set(pose.x, pose.y + 1.55 + targetWorldH * 0.55, pose.z);
      mesh.setMatrixAt(count, scratch.mat.compose(scratch.pos, camera.quaternion, scratch.scale));
      if (tiles) {
        tiles.setX(count, selectSocTileIndex(vehicle, nowMin));
      }
      if (typeof mesh.setColorAt === "function") {
        scratch.color.set(selectSocTintColor(vehicle, nowMin));
        mesh.setColorAt(count, scratch.color);
      }
      count++;
    }

    mesh.count = count;
    mesh.instanceMatrix.needsUpdate = true;
    if (tiles) {
      tiles.needsUpdate = true;
    }
    if (mesh.instanceColor) {
      mesh.instanceColor.needsUpdate = true;
    }
    mesh.computeBoundingSphere();
  });

  return (
    <instancedMesh
      ref={meshRef}
      args={[geo, material, MAX_VEHICLE_INSTANCES]}
      frustumCulled={false}
    />
  );
}

function TaskEndpointHighlights({
  layout,
  selectedVehicleId,
}: {
  layout: PortLayout3D;
  selectedVehicleId?: string | null;
}) {
  const originRef = useRef<THREE.Group | null>(null);
  const destRef = useRef<THREE.Group | null>(null);

  useFrame(() => {
    const originGroup = originRef.current;
    const destGroup = destRef.current;
    if (!originGroup?.position || !destGroup?.position) {
      return;
    }
    const state = worldStore.getState();
    const selectedVehicle = selectedVehicleId ? state.vehicles[selectedVehicleId] : undefined;
    // Attribute endpoint highlights strictly to the selected vehicle's active task (never an unrelated truck).
    const task = selectedVehicle?.currentTaskId
      ? state.tasks[selectedVehicle.currentTaskId]
      : undefined;

    if (!task || !task.originNode || !task.destinationNode) {
      originGroup.visible = false;
      destGroup.visible = false;
      return;
    }

    const p0 = nodePosition(layout, task.originNode);
    const p1 = nodePosition(layout, task.destinationNode);
    const pulse = 1 + 0.1 * Math.sin(performance.now() * 0.005);

    originGroup.visible = true;
    originGroup.position.set(p0[0], 0.095, p0[2]);
    originGroup.scale.setScalar(pulse);

    destGroup.visible = true;
    destGroup.position.set(p1[0], 0.095, p1[2]);
    destGroup.scale.setScalar(pulse);
  });

  return (
    <group name="task-endpoint-highlights">
      <group ref={originRef} visible={false}>
        <mesh rotation-x={-Math.PI / 2}>
          <ringGeometry args={[1.65, 2.05, 24]} />
          <meshBasicMaterial
            color="#22C55E"
            transparent
            opacity={0.85}
            side={THREE.DoubleSide}
            toneMapped={false}
          />
        </mesh>
      </group>
      <group ref={destRef} visible={false}>
        <mesh rotation-x={-Math.PI / 2}>
          <ringGeometry args={[1.65, 2.05, 24]} />
          <meshBasicMaterial
            color="#2563EB"
            transparent
            opacity={0.85}
            side={THREE.DoubleSide}
            toneMapped={false}
          />
        </mesh>
      </group>
    </group>
  );
}

export function FleetVehicles3D({
  layout,
  selectedVehicleId = null,
  onSelectVehicle,
}: FleetVehicles3DProps) {
  // Subscribe only to vehicle ID membership so 60 Hz vehicle movement causes zero React renders.
  const vehicleKeyList = useWorldSelect((s) => Object.keys(s.vehicles).sort().join(","));
  const vehicleIds = useMemo(() => vehicleKeyList.split(",").filter(Boolean), [vehicleKeyList]);
  const bundle = useMemo(() => buildTruckGeometryBundle(), []);
  const livePosesRef = useRef<Map<string, VehiclePose>>(new Map());
  const slotCacheRef = useRef<Map<string, SlotCacheEntry>>(new Map());

  useEffect(() => {
    return () => {
      disposeTruckGeometryBundle(bundle);
    };
  }, [bundle]);

  return (
    <group name="fleet-vehicles-3d">
      {vehicleIds.map((vehicleId) => (
        <TruckUnit
          key={vehicleId}
          vehicleId={vehicleId}
          layout={layout}
          bundle={bundle}
          selected={selectedVehicleId === vehicleId}
          livePosesRef={livePosesRef}
          slotCacheRef={slotCacheRef}
          onSelect={(id) => onSelectVehicle?.(id)}
        />
      ))}
      <SocBadgesInstanced livePosesRef={livePosesRef} />
      <TaskEndpointHighlights layout={layout} selectedVehicleId={selectedVehicleId} />
    </group>
  );
}
