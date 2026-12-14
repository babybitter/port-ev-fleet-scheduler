// Ported and adapted from PortDB (优秀开源项目/PortDB/frontend/src/scene.tsx), Apache-2.0.
// Isometric R3F Canvas for the 12-node, 17-edge, 3-charger port EV terminal.

import { OrbitControls, OrthographicCamera, PerformanceMonitor } from "@react-three/drei";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { type ComponentRef, type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";

import { useWorldSelect } from "@/features/world";

import { FleetVehicles3D } from "./FleetVehicles3D";
import {
  buildChargerStationGeometry,
  buildRoadMarkings,
  buildRoadNetworkGeometry,
  buildYardAndBerthGeometry,
  buildYardContainerInstances,
  type InstanceTransform,
} from "./geometries";
import type { CameraFocusPreset, PortCharger3D, PortLayout3D } from "./layout";
import { MAT, SCENE_COLORS, type V3 } from "./parts";
import {
  dprForQuality,
  getSceneViewState,
  MAX_DPR,
  setSceneView,
  stepQualityDown,
  stepQualityUp,
  useQuality,
} from "./quality";
import { chargerStatusColor, createLabelTexture } from "./sprites";

export interface PortSceneCanvasProps {
  layout: PortLayout3D;
  focusPreset: CameraFocusPreset;
  selectedChargerId?: string | null;
  selectedVehicleId?: string | null;
  onSelectCharger?: (chargerId: string | null) => void;
  onSelectVehicle?: (vehicleId: string | null) => void;
  onReady?: () => void;
  children?: ReactNode;
}

const DETAIL_ON = 36;
const DETAIL_OFF = 30;

function InstancedProps({
  items,
  castShadow = false,
  children,
}: {
  items: readonly InstanceTransform[];
  castShadow?: boolean;
  children: ReactNode;
}) {
  const meshRef = useRef<THREE.InstancedMesh | null>(null);

  useEffect(() => {
    const mesh = meshRef.current;
    if (!mesh || typeof mesh.setMatrixAt !== "function" || items.length === 0) {
      return;
    }
    const mat = new THREE.Matrix4();
    const quat = new THREE.Quaternion();
    const euler = new THREE.Euler();
    const pos = new THREE.Vector3();
    const scale = new THREE.Vector3();
    const color = new THREE.Color();
    let hasColor = false;

    items.forEach((item, idx) => {
      euler.set(0, item.rotY, 0);
      quat.setFromEuler(euler);
      pos.set(item.pos[0], item.pos[1], item.pos[2]);
      scale.set(item.scale[0], item.scale[1], item.scale[2]);
      mesh.setMatrixAt(idx, mat.compose(pos, quat, scale));
      if (item.color) {
        color.set(item.color);
        mesh.setColorAt(idx, color);
        hasColor = true;
      }
    });
    mesh.instanceMatrix.needsUpdate = true;
    if (hasColor && mesh.instanceColor) {
      mesh.instanceColor.needsUpdate = true;
    }
    mesh.computeBoundingSphere();
  }, [items]);

  if (items.length === 0) {
    return null;
  }

  return (
    <instancedMesh
      ref={meshRef}
      args={[undefined, undefined, items.length]}
      castShadow={castShadow}
      receiveShadow
    >
      {children}
    </instancedMesh>
  );
}

function Rig({ focusPreset }: { focusPreset: CameraFocusPreset }) {
  const controls = useRef<ComponentRef<typeof OrbitControls> | null>(null);
  const goal = useRef<{ target: THREE.Vector3; zoom: number } | null>(null);
  const lastKey = useRef(focusPreset.key);

  useFrame(({ camera }, dt) => {
    if (focusPreset.key !== lastKey.current) {
      lastKey.current = focusPreset.key;
      goal.current = {
        target: new THREE.Vector3(...focusPreset.target),
        zoom: focusPreset.zoom,
      };
    }
    const g = goal.current;
    if (g && controls.current) {
      const k = 1 - Math.exp(-Math.min(dt, 0.1) * 4);
      const step = g.target.clone().sub(controls.current.target).multiplyScalar(k);
      controls.current.target.add(step);
      camera.position.add(step);
      camera.zoom += (g.zoom - camera.zoom) * k;
      camera.updateProjectionMatrix();
      controls.current.update();
      if (step.length() < 0.01 && Math.abs(g.zoom - camera.zoom) < 0.05) {
        goal.current = null;
      }
    }

    const zoom = (camera as THREE.OrthographicCamera).zoom;
    const current = getSceneViewState();
    if (!current.detail && zoom >= DETAIL_ON) {
      setSceneView({ detail: true });
    } else if (current.detail && zoom <= DETAIL_OFF) {
      setSceneView({ detail: false });
    }
  });

  // Capture initial camera placement once so preset switches ease smoothly via useFrame.
  const initialPlacement = useMemo(
    () => ({
      pos: [focusPreset.target[0] + 24, 34, focusPreset.target[2] + 32] as V3,
      target: [...focusPreset.target] as V3,
      zoom: focusPreset.zoom,
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  return (
    <>
      <OrthographicCamera
        makeDefault
        position={initialPlacement.pos}
        zoom={initialPlacement.zoom}
        near={-200}
        far={400}
      />
      <OrbitControls
        ref={controls}
        target={initialPlacement.target}
        enableDamping
        minZoom={8}
        maxZoom={110}
        maxPolarAngle={1.3}
        minPolarAngle={0.3}
      />
    </>
  );
}

function QualityController() {
  const quality = useQuality();
  const setDpr = useThree((s) => s.setDpr);

  useEffect(() => {
    const rawDpr = typeof window !== "undefined" ? window.devicePixelRatio : 1;
    setDpr(dprForQuality(quality, rawDpr));
  }, [quality, setDpr]);

  return (
    <PerformanceMonitor
      onDecline={() => stepQualityDown()}
      onIncline={() => stepQualityUp()}
      flipflops={3}
      onFallback={() => setSceneView({ quality: 0 })}
    />
  );
}

function useContextAlive(onReady?: () => void) {
  const gl = useThree((s) => s.gl);
  const [alive, setAlive] = useState(() => !gl.getContext().isContextLost());
  const onReadyRef = useRef(onReady);
  useEffect(() => {
    onReadyRef.current = onReady;
  }, [onReady]);

  useEffect(() => {
    onReadyRef.current?.();
    const el = gl.domElement;
    const lost = (e: Event) => {
      e.preventDefault();
      setAlive(false);
    };
    const restored = () => setAlive(true);
    el.addEventListener("webglcontextlost", lost);
    el.addEventListener("webglcontextrestored", restored);
    return () => {
      el.removeEventListener("webglcontextlost", lost);
      el.removeEventListener("webglcontextrestored", restored);
    };
  }, [gl]);

  return alive;
}

function SpriteBadge({
  position,
  title,
  subtitle,
  accentColor,
  scale = [4.2, 1.55, 1],
}: {
  position: V3;
  title: string;
  subtitle?: string;
  accentColor?: string;
  scale?: V3;
}) {
  const texture = useMemo(
    () => createLabelTexture(title, subtitle, accentColor),
    [title, subtitle, accentColor],
  );
  useEffect(() => () => texture?.dispose(), [texture]);
  if (!texture) {
    return null;
  }
  return (
    <sprite position={position} scale={scale}>
      <spriteMaterial map={texture} transparent depthWrite={false} />
    </sprite>
  );
}

function ChargingStationMesh({
  charger,
  geometry,
  selected,
  onSelect,
}: {
  charger: PortCharger3D;
  geometry: THREE.BufferGeometry;
  selected: boolean;
  onSelect?: (chargerId: string) => void;
}) {
  const status = useWorldSelect((s) => s.chargers[charger.chargerId]?.status ?? "available");
  const statusColor = chargerStatusColor(status);
  const facing = charger.pos[0] < charger.bayPos[0] ? 0 : Math.PI;

  return (
    <group
      position={charger.pos}
      onClick={(e) => {
        e.stopPropagation();
        onSelect?.(charger.chargerId);
      }}
    >
      <mesh geometry={geometry} material={MAT} rotation-y={facing} castShadow receiveShadow />
      {/* Status indicator beacon above canopy */}
      <mesh position={[0, 2.75, 0]}>
        <sphereGeometry args={[0.26, 12, 12]} />
        <meshStandardMaterial
          color={statusColor}
          emissive={statusColor}
          emissiveIntensity={selected ? 2.2 : 1.1}
        />
      </mesh>
      <SpriteBadge
        position={[0, 3.85, 0]}
        title={charger.chargerId}
        subtitle={`${charger.nodeId} · ${charger.powerKw}kW`}
        accentColor={selected ? "#F59E0B" : statusColor}
      />
    </group>
  );
}

function PortEnvironment({
  layout,
  selectedChargerId,
  onSelectCharger,
  onReady,
}: {
  layout: PortLayout3D;
  selectedChargerId?: string | null;
  onSelectCharger?: (chargerId: string | null) => void;
  onReady?: () => void;
}) {
  const quality = useQuality();
  useContextAlive(onReady);

  const roadGeo = useMemo(() => buildRoadNetworkGeometry(layout), [layout]);
  const yardBerthGeo = useMemo(() => buildYardAndBerthGeometry(layout), [layout]);
  const chargerGeo = useMemo(() => buildChargerStationGeometry(), []);
  const markings = useMemo(() => buildRoadMarkings(layout), [layout]);
  const containers = useMemo(() => buildYardContainerInstances(layout), [layout]);

  useEffect(() => {
    return () => {
      roadGeo.dispose();
      yardBerthGeo.dispose();
    };
  }, [roadGeo, yardBerthGeo]);

  useEffect(() => () => chargerGeo.dispose(), [chargerGeo]);

  return (
    <group>
      <hemisphereLight args={["#FFF4E6", "#C9D6DF", 1.1]} />
      <directionalLight
        position={[24, 38, 22]}
        intensity={2.0}
        color="#FFE1C2"
        castShadow={quality >= 1}
        shadow-mapSize={[512, 512]}
        shadow-camera-left={-45}
        shadow-camera-right={45}
        shadow-camera-top={45}
        shadow-camera-bottom={-45}
        shadow-camera-near={1}
        shadow-camera-far={120}
      />

      {/* Base table & harbor water */}
      <mesh rotation-x={-Math.PI / 2} position={[0, -0.5, 0]} receiveShadow>
        <planeGeometry args={[260, 260]} />
        <meshLambertMaterial color={SCENE_COLORS.table} />
      </mesh>
      <mesh rotation-x={-Math.PI / 2} position={[0, -0.18, -32]}>
        <planeGeometry args={[140, 26]} />
        <meshLambertMaterial color={SCENE_COLORS.water} />
      </mesh>
      <mesh position={[0, -0.25, 0]} receiveShadow>
        <boxGeometry args={[72, 0.5, 46]} />
        <meshLambertMaterial color={SCENE_COLORS.land} />
      </mesh>

      {/* Road network + berth + yard cranes */}
      <mesh geometry={roadGeo} material={MAT} receiveShadow />
      <mesh geometry={yardBerthGeo} material={MAT} castShadow={quality >= 1} receiveShadow />

      {/* Instanced dashed lane lines & decorative yard container stacks */}
      <InstancedProps items={markings}>
        <boxGeometry args={[1, 1, 1]} />
        <meshLambertMaterial color={SCENE_COLORS.marking} />
      </InstancedProps>
      <InstancedProps items={containers} castShadow={quality >= 1}>
        <boxGeometry args={[1, 1, 1]} />
        <meshLambertMaterial />
      </InstancedProps>

      {/* 3 EV Charging Stations */}
      {layout.chargers.map((charger) => (
        <ChargingStationMesh
          key={charger.chargerId}
          charger={charger}
          geometry={chargerGeo}
          selected={selectedChargerId === charger.chargerId}
          onSelect={(id) => onSelectCharger?.(id)}
        />
      ))}

      {/* Subtle node index markers */}
      {layout.nodes.map((node) => (
        <SpriteBadge
          key={node.nodeId}
          position={[node.pos[0], 0.9, node.pos[2] - 1.9]}
          title={node.nodeId}
          accentColor={node.zoneType === "yard" ? "#16A34A" : "#2563EB"}
          scale={[2.2, 0.9, 1]}
        />
      ))}
    </group>
  );
}

export default function PortSceneCanvas({
  layout,
  focusPreset,
  selectedChargerId,
  selectedVehicleId,
  onSelectCharger,
  onSelectVehicle,
  onReady,
  children,
}: PortSceneCanvasProps) {
  const initialDpr = dprForQuality(
    getSceneViewState().quality,
    typeof window !== "undefined" ? window.devicePixelRatio : 1,
  );

  return (
    <Canvas
      shadows
      dpr={[1, Math.min(MAX_DPR, initialDpr)]}
      gl={{ antialias: true, powerPreference: "high-performance" }}
      onPointerMissed={() => {
        onSelectCharger?.(null);
        onSelectVehicle?.(null);
      }}
    >
      <color attach="background" args={[SCENE_COLORS.table]} />
      <QualityController />
      <Rig focusPreset={focusPreset} />
      <PortEnvironment
        layout={layout}
        selectedChargerId={selectedChargerId}
        onSelectCharger={onSelectCharger}
        onReady={onReady}
      />
      <FleetVehicles3D
        layout={layout}
        selectedVehicleId={selectedVehicleId}
        onSelectVehicle={onSelectVehicle}
      />
      {children}
    </Canvas>
  );
}
