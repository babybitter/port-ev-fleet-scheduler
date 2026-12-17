// Ported and adapted from PortDB (优秀开源项目/PortDB/frontend/src/scene.tsx), Apache-2.0.
// Isometric R3F Canvas for the 12-node, 17-edge, 3-charger port EV terminal.

import { OrbitControls, OrthographicCamera, PerformanceMonitor } from "@react-three/drei";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { type ComponentRef, type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";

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
import {
  type CameraFocusPreset,
  computeOverviewZoom,
  type PortCharger3D,
  type PortLayout3D,
  shortChargerLabel,
} from "./layout";
import { METAL_MAT, PAINT_MAT, ROAD_MAT, SCENE_COLORS, type V3 } from "./parts";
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
import { createSceneTextures, disposeSceneTextures } from "./textures";
import { getLiveVehiclePose } from "./vehiclePoses";

export interface PortSceneCanvasProps {
  layout: PortLayout3D;
  focusPreset: CameraFocusPreset;
  focusResetNonce?: number;
  toolbarTopPx?: number;
  selectedChargerId?: string | null;
  selectedVehicleId?: string | null;
  followSelected?: boolean;
  onSelectCharger?: (chargerId: string | null) => void;
  onSelectVehicle?: (vehicleId: string | null) => void;
  onReady?: () => void;
  onContextAliveChange?: (alive: boolean) => void;
  children?: ReactNode;
}

const DETAIL_ON = 28;
const DETAIL_OFF = 24;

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

function Rig({
  layout,
  focusPreset,
  focusResetNonce = 0,
  toolbarTopPx = 48,
  selectedVehicleId = null,
  followSelected = false,
}: {
  layout: PortLayout3D;
  focusPreset: CameraFocusPreset;
  focusResetNonce?: number;
  toolbarTopPx?: number;
  selectedVehicleId?: string | null;
  followSelected?: boolean;
}) {
  const size = useThree((s) => s.size);
  const controls = useRef<ComponentRef<typeof OrbitControls> | null>(null);
  const goal = useRef<{ target: THREE.Vector3; zoom: number } | null>(null);
  const followOffset = useRef<THREE.Vector3 | null>(null);
  const followActiveRef = useRef(false);
  const lastKey = useRef(focusPreset.key);
  const lastNonce = useRef(focusResetNonce);
  const userAdjustedRef = useRef(false);
  const initializedOverviewRef = useRef(false);
  const scratchVec = useMemo(() => new THREE.Vector3(), []);

  const overviewZoom = useMemo(
    () =>
      size?.width && size?.height
        ? computeOverviewZoom(layout, size.width, size.height, toolbarTopPx)
        : focusPreset.zoom,
    [layout, size, focusPreset.zoom, toolbarTopPx],
  );

  const targetZoom = focusPreset.key === "overview" ? overviewZoom : focusPreset.zoom;

  useFrame(({ camera: frameCam }, dt) => {
    if (
      focusPreset.key === "overview" &&
      !initializedOverviewRef.current &&
      !userAdjustedRef.current
    ) {
      initializedOverviewRef.current = true;
      if (Math.abs(frameCam.zoom - targetZoom) > 0.1) {
        goal.current = {
          target: new THREE.Vector3(...focusPreset.target),
          zoom: targetZoom,
        };
      }
    }
    const presetChanged = focusPreset.key !== lastKey.current;
    const resetRequested = focusResetNonce !== lastNonce.current;
    if (presetChanged || resetRequested) {
      lastKey.current = focusPreset.key;
      lastNonce.current = focusResetNonce;
      userAdjustedRef.current = false;
      const livePose =
        focusPreset.key.startsWith("vehicle:") && focusPreset.key === `vehicle:${selectedVehicleId}`
          ? getLiveVehiclePose(focusPreset.key.slice("vehicle:".length))
          : undefined;
      const nextTarget = livePose
        ? new THREE.Vector3(livePose.x, livePose.y, livePose.z)
        : new THREE.Vector3(...focusPreset.target);
      goal.current = {
        target: nextTarget,
        zoom: targetZoom,
      };
      followOffset.current = null;
      followActiveRef.current = Boolean(followSelected && livePose && selectedVehicleId);
    } else if (
      focusPreset.key === "overview" &&
      !userAdjustedRef.current &&
      Math.abs(frameCam.zoom - targetZoom) > 0.25
    ) {
      // Follow container resizes cleanly while the user has not taken manual camera control.
      goal.current = {
        target: new THREE.Vector3(...focusPreset.target),
        zoom: targetZoom,
      };
    }
    const g = goal.current;
    if (g && controls.current) {
      const k = 1 - Math.exp(-Math.min(dt, 0.1) * 4);
      const step = g.target.clone().sub(controls.current.target).multiplyScalar(k);
      controls.current.target.add(step);
      frameCam.position.add(step);
      frameCam.zoom += (g.zoom - frameCam.zoom) * k;
      frameCam.updateProjectionMatrix();
      controls.current.update();
      if (step.length() < 0.01 && Math.abs(g.zoom - frameCam.zoom) < 0.05) {
        if (followActiveRef.current && selectedVehicleId && controls.current) {
          followOffset.current = frameCam.position.clone().sub(controls.current.target);
        }
        goal.current = null;
      }
    } else if (followActiveRef.current && selectedVehicleId && controls.current) {
      const livePose = getLiveVehiclePose(selectedVehicleId);
      if (livePose) {
        scratchVec.set(livePose.x, livePose.y, livePose.z).sub(controls.current.target);
        if (scratchVec.lengthSq() > 1e-6) {
          const k = 1 - Math.exp(-Math.min(dt, 0.1) * 6);
          scratchVec.multiplyScalar(k);
          controls.current.target.add(scratchVec);
          frameCam.position.add(scratchVec);
          frameCam.updateProjectionMatrix();
        }
      }
    }

    const zoom = (frameCam as THREE.OrthographicCamera).zoom;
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
      zoom: targetZoom,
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
        minZoom={4}
        maxZoom={110}
        maxPolarAngle={1.3}
        minPolarAngle={0.3}
        onStart={() => {
          userAdjustedRef.current = true;
          followActiveRef.current = false;
          goal.current = null;
        }}
      />
    </>
  );
}

function QualityController() {
  const quality = useQuality();
  const setDpr = useThree((s) => s.setDpr);
  const declineStreakRef = useRef(0);

  useEffect(() => {
    const rawDpr = typeof window !== "undefined" ? window.devicePixelRatio : 1;
    setDpr(dprForQuality(quality, rawDpr));
  }, [quality, setDpr]);

  // Note: Omit Drei's `flipflops` limit because Drei increments `flipped` on BOTH `onIncline` and `onDecline`,
  // which would otherwise lock a steady 60 FPS device down to tier 0 after 4 incline ticks.
  return (
    <PerformanceMonitor
      onDecline={() => {
        declineStreakRef.current += 1;
        stepQualityDown();
      }}
      onIncline={() => {
        declineStreakRef.current = 0;
        stepQualityUp();
      }}
      onFallback={() => setSceneView({ quality: 0 })}
    />
  );
}

function useContextAlive(onReady?: () => void, onContextAliveChange?: (alive: boolean) => void) {
  const gl = useThree((s) => s.gl);
  const [alive, setAlive] = useState(() => !gl.getContext().isContextLost());
  const onReadyRef = useRef(onReady);
  const onAliveRef = useRef(onContextAliveChange);
  useEffect(() => {
    onReadyRef.current = onReady;
    onAliveRef.current = onContextAliveChange;
  }, [onReady, onContextAliveChange]);

  useEffect(() => {
    onReadyRef.current?.();
    onAliveRef.current?.(!gl.getContext().isContextLost());
    const el = gl.domElement;
    const lost = (e: Event) => {
      e.preventDefault();
      setAlive(false);
      onAliveRef.current?.(false);
    };
    const restored = () => {
      setAlive(true);
      onAliveRef.current?.(true);
    };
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
  scale = [4.8, 1.8, 1],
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
      <spriteMaterial map={texture} transparent depthWrite={false} toneMapped={false} />
    </sprite>
  );
}

function ChargingStationMesh({
  charger,
  layoutChargerIds,
  geometry,
  selected,
  onSelect,
}: {
  charger: PortCharger3D;
  layoutChargerIds: ReadonlySet<string>;
  geometry: THREE.BufferGeometry;
  selected: boolean;
  onSelect?: (chargerId: string) => void;
}) {
  const chargerEntry = useWorldSelect((s) => s.chargers[charger.chargerId]);
  const hasMismatchedWorldChargers = useWorldSelect((s) => {
    const keys = Object.keys(s.chargers);
    return (
      keys.length > 0 &&
      !s.chargers[charger.chargerId] &&
      keys.some((k) => !layoutChargerIds.has(k))
    );
  });

  const status = chargerEntry?.status;
  const isUnknown = !hasMismatchedWorldChargers && status === undefined;
  const statusColor = hasMismatchedWorldChargers
    ? "#94A3B8"
    : isUnknown
      ? "#94A3B8"
      : chargerStatusColor(status);
  const facing = charger.pos[0] < charger.bayPos[0] ? 0 : Math.PI;
  const displayTitle = shortChargerLabel(charger.chargerId);
  const subtitle = hasMismatchedWorldChargers
    ? `${charger.nodeId} · 待匹配`
    : isUnknown
      ? `${charger.nodeId} · 待同步`
      : `${charger.nodeId} · ${charger.powerKw}kW`;

  return (
    <group
      position={charger.pos}
      onClick={(e) => {
        e.stopPropagation();
        onSelect?.(charger.chargerId);
      }}
    >
      <mesh geometry={geometry} material={PAINT_MAT} rotation-y={facing} castShadow receiveShadow />
      {/* Status indicator beacon above canopy */}
      <mesh position={[0, 2.75, 0]}>
        <sphereGeometry args={[0.28, 12, 12]} />
        <meshStandardMaterial
          color={statusColor}
          emissive={statusColor}
          emissiveIntensity={isUnknown || hasMismatchedWorldChargers ? 0.45 : selected ? 2.2 : 1.1}
        />
      </mesh>
      <SpriteBadge
        position={[0, 3.95, 0]}
        title={displayTitle}
        subtitle={subtitle}
        accentColor={selected ? "#F59E0B" : statusColor}
        scale={[5.0, 1.85, 1]}
      />
    </group>
  );
}

function attachSceneEnvironment(
  scene: THREE.Scene,
  env: THREE.Texture | null,
  intensity: number,
): void {
  scene.environment = env;
  scene.environmentIntensity = intensity;
}

/** Offline procedural IBL environment map via Three.js RoomEnvironment + PMREMGenerator (zero external HDR). */
function LocalEnvironmentIBL({ enabled }: { enabled: boolean }) {
  const scene = useThree((s) => s.scene);
  const gl = useThree((s) => s.gl);
  const ibl = useMemo(() => {
    if (!enabled || !gl || typeof THREE.PMREMGenerator !== "function") {
      return null;
    }
    try {
      const pmrem = new THREE.PMREMGenerator(gl);
      const roomEnv = new RoomEnvironment();
      const rt = pmrem.fromScene(roomEnv, 0.04);
      return { pmrem, roomEnv, rt, intensity: 0.52 };
    } catch {
      return null;
    }
  }, [enabled, gl]);

  useEffect(() => {
    if (!ibl) {
      return;
    }
    const prevEnv = scene.environment;
    const prevIntensity = scene.environmentIntensity;
    attachSceneEnvironment(scene, ibl.rt.texture, ibl.intensity);
    return () => {
      attachSceneEnvironment(scene, prevEnv, prevIntensity);
      ibl.rt.dispose();
      ibl.roomEnv.dispose();
      ibl.pmrem.dispose();
    };
  }, [ibl, scene]);

  return null;
}

function PortEnvironment({
  layout,
  selectedChargerId,
  onSelectCharger,
  onReady,
  onContextAliveChange,
}: {
  layout: PortLayout3D;
  selectedChargerId?: string | null;
  onSelectCharger?: (chargerId: string | null) => void;
  onReady?: () => void;
  onContextAliveChange?: (alive: boolean) => void;
}) {
  const quality = useQuality();
  useContextAlive(onReady, onContextAliveChange);

  const layoutChargerIds = useMemo(
    () => new Set(layout.chargers.map((c) => c.chargerId)),
    [layout.chargers],
  );
  const roadGeo = useMemo(() => buildRoadNetworkGeometry(layout), [layout]);
  const yardBerthGeo = useMemo(() => buildYardAndBerthGeometry(layout), [layout]);
  const chargerGeo = useMemo(() => buildChargerStationGeometry(), []);
  const markings = useMemo(() => buildRoadMarkings(layout), [layout]);
  const containers = useMemo(() => buildYardContainerInstances(layout), [layout]);
  const textures = useMemo(() => createSceneTextures(), []);
  const roadMaterial = useMemo(() => {
    const mat = ROAD_MAT.clone();
    mat.bumpMap = textures.roadGrain;
    mat.bumpScale = 0.025;
    return mat;
  }, [textures.roadGrain]);

  useEffect(() => {
    return () => {
      roadMaterial.dispose();
      disposeSceneTextures(textures);
    };
  }, [roadMaterial, textures]);

  useEffect(() => {
    return () => {
      roadGeo.dispose();
      yardBerthGeo.dispose();
    };
  }, [roadGeo, yardBerthGeo]);

  useEffect(() => () => chargerGeo.dispose(), [chargerGeo]);

  return (
    <group>
      <LocalEnvironmentIBL enabled={quality >= 1} />
      <hemisphereLight args={["#EEF4FA", "#C4C0B4", 0.85]} />
      <directionalLight
        position={[26, 42, 24]}
        intensity={2.15}
        color="#FFF1DC"
        castShadow={quality >= 1}
        shadow-mapSize={quality >= 2 ? [1024, 1024] : [512, 512]}
        shadow-camera-left={-34}
        shadow-camera-right={34}
        shadow-camera-top={28}
        shadow-camera-bottom={-28}
        shadow-camera-near={10}
        shadow-camera-far={115}
        shadow-bias={-0.0004}
        shadow-normalBias={0.035}
      />
      <directionalLight position={[-24, 20, -18]} intensity={0.42} color="#D6EAFF" />

      {/* Base table & harbor water */}
      <mesh rotation-x={-Math.PI / 2} position={[0, -0.5, 0]} receiveShadow>
        <planeGeometry args={[260, 260]} />
        <meshLambertMaterial color={SCENE_COLORS.table} />
      </mesh>
      <mesh rotation-x={-Math.PI / 2} position={[0, -0.18, -32]}>
        <planeGeometry args={[140, 26]} />
        <meshStandardMaterial
          map={textures.water ?? undefined}
          color={textures.water ? "#FFFFFF" : SCENE_COLORS.water}
          roughness={0.32}
          metalness={0.14}
        />
      </mesh>
      <mesh position={[0, -0.25, 0]} receiveShadow>
        <boxGeometry args={[72, 0.5, 46]} />
        <meshStandardMaterial
          map={textures.paving ?? undefined}
          color={textures.paving ? "#FFFFFF" : SCENE_COLORS.land}
          roughness={0.9}
          metalness={0.02}
        />
      </mesh>

      {/* Road network + berth + yard cranes */}
      <mesh geometry={roadGeo} material={roadMaterial} receiveShadow />
      <mesh geometry={yardBerthGeo} material={METAL_MAT} castShadow={quality >= 1} receiveShadow />

      {/* Instanced dashed lane lines & decorative yard container stacks */}
      <InstancedProps items={markings}>
        <boxGeometry args={[1, 1, 1]} />
        <meshLambertMaterial color={SCENE_COLORS.marking} />
      </InstancedProps>
      <InstancedProps items={containers} castShadow={quality >= 1}>
        <boxGeometry args={[1, 1, 1]} />
        <meshStandardMaterial
          map={textures.containerCorrugation ?? undefined}
          roughness={0.56}
          metalness={0.14}
        />
      </InstancedProps>

      {/* 3 EV Charging Stations */}
      {layout.chargers.map((charger) => (
        <ChargingStationMesh
          key={charger.chargerId}
          charger={charger}
          layoutChargerIds={layoutChargerIds}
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
          scale={[2.6, 1.05, 1]}
        />
      ))}
    </group>
  );
}

export default function PortSceneCanvas({
  layout,
  focusPreset,
  focusResetNonce,
  toolbarTopPx,
  selectedChargerId,
  selectedVehicleId,
  followSelected = false,
  onSelectCharger,
  onSelectVehicle,
  onReady,
  onContextAliveChange,
  children,
}: PortSceneCanvasProps) {
  const initialDpr = dprForQuality(
    getSceneViewState().quality,
    typeof window !== "undefined" ? window.devicePixelRatio : 1,
  );

  return (
    <Canvas
      shadows="percentage"
      dpr={[1, Math.min(MAX_DPR, initialDpr)]}
      gl={{ antialias: true, powerPreference: "high-performance" }}
      onPointerMissed={() => {
        onSelectCharger?.(null);
        onSelectVehicle?.(null);
      }}
    >
      <color attach="background" args={[SCENE_COLORS.table]} />
      <QualityController />
      <Rig
        layout={layout}
        focusPreset={focusPreset}
        focusResetNonce={focusResetNonce}
        toolbarTopPx={toolbarTopPx}
        selectedVehicleId={selectedVehicleId}
        followSelected={followSelected}
      />
      <PortEnvironment
        layout={layout}
        selectedChargerId={selectedChargerId}
        onSelectCharger={onSelectCharger}
        onReady={onReady}
        onContextAliveChange={onContextAliveChange}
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
