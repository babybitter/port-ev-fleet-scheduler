import { Button, Space, Spin, Tag } from "antd";
import { lazy, type ReactNode, Suspense, useCallback, useMemo, useState } from "react";

import { ErrorBoundary } from "@/app/ErrorBoundary";
import { useWorldSelect } from "@/features/world";

import {
  buildCameraPresets,
  buildPortLayout,
  DEFAULT_SCENARIO_LAYOUT,
  type ScenarioLayoutInput,
} from "./layout";
import { QUALITY_LABELS, useQuality } from "./quality";

const LazyPortSceneCanvas = lazy(() => import("./PortSceneCanvas"));

export interface PortSceneViewProps {
  scenarioLayout?: ScenarioLayoutInput;
  selectedVehicleId?: string | null;
  onSelectVehicle?: (vehicleId: string | null) => void;
  height?: number;
  overlay?: ReactNode;
}

export function PortSceneView({
  scenarioLayout = DEFAULT_SCENARIO_LAYOUT,
  selectedVehicleId,
  onSelectVehicle,
  height = 460,
  overlay,
}: PortSceneViewProps) {
  const layout = useMemo(() => buildPortLayout(scenarioLayout), [scenarioLayout]);
  const vehicles = useWorldSelect((s) => s.vehicles);
  const quality = useQuality();

  const [internalSelectedVehicleId, setInternalSelectedVehicleId] = useState<string | null>(null);
  const effectiveSelectedVehicleId =
    selectedVehicleId !== undefined ? selectedVehicleId : internalSelectedVehicleId;

  const presets = useMemo(
    () => buildCameraPresets(layout, vehicles, effectiveSelectedVehicleId),
    [layout, vehicles, effectiveSelectedVehicleId],
  );

  const [focusKey, setFocusKey] = useState("overview");
  const [selectedChargerId, setSelectedChargerId] = useState<string | null>(null);
  const [sceneReady, setSceneReady] = useState(false);

  const activePreset = useMemo(
    () => presets.find((p) => p.key === focusKey) ?? presets[0]!,
    [presets, focusKey],
  );

  const handleSelectCharger = useCallback((chargerId: string | null) => {
    setSelectedChargerId(chargerId);
    if (chargerId) {
      setFocusKey(`charger:${chargerId}`);
    }
  }, []);

  const handleSelectVehicle = useCallback(
    (vehicleId: string | null) => {
      if (selectedVehicleId === undefined) {
        setInternalSelectedVehicleId(vehicleId);
      }
      onSelectVehicle?.(vehicleId);
      if (vehicleId) {
        setFocusKey(`vehicle:${vehicleId}`);
      }
    },
    [onSelectVehicle, selectedVehicleId],
  );

  const handleSceneReady = useCallback(() => {
    setSceneReady(true);
  }, []);

  return (
    <div
      data-testid="port-scene-3d"
      data-scene-ready={sceneReady ? "true" : "false"}
      data-vehicle-count={Object.keys(vehicles).length}
      style={{
        position: "relative",
        width: "100%",
        height,
        borderRadius: 8,
        overflow: "hidden",
        border: "1px solid #e2e8f0",
        background: "#F4F1EA",
      }}
    >
      <div
        style={{
          position: "absolute",
          top: 10,
          left: 10,
          right: 10,
          zIndex: 10,
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          pointerEvents: "none",
          flexWrap: "wrap",
          gap: 8,
        }}
      >
        <Space size={6} wrap style={{ pointerEvents: "auto" }}>
          {presets.map((preset) => (
            <Button
              key={preset.key}
              size="small"
              type={activePreset.key === preset.key ? "primary" : "default"}
              onClick={() => setFocusKey(preset.key)}
            >
              {preset.label}
            </Button>
          ))}
        </Space>
        <Space size={6} style={{ pointerEvents: "auto" }}>
          <Tag color="blue">
            {layout.nodes.length} 节点 · {layout.edges.length} 边 · {layout.chargers.length} 充电位
          </Tag>
          <Tag color={quality === 2 ? "green" : quality === 1 ? "gold" : "default"}>
            {QUALITY_LABELS[quality]}
          </Tag>
        </Space>
      </div>

      {overlay}

      <ErrorBoundary
        fallback={(error, reset) => (
          <div
            data-testid="scene3d-fallback"
            style={{
              height: "100%",
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              justifyContent: "center",
              gap: 8,
              padding: 24,
              color: "#475569",
            }}
          >
            <div>三维视图初始化失败：{error instanceof Error ? error.message : String(error)}</div>
            <Button size="small" onClick={reset}>
              重试渲染
            </Button>
          </div>
        )}
      >
        <Suspense
          fallback={
            <div
              data-testid="scene3d-loading"
              style={{
                height: "100%",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                gap: 8,
                color: "#475569",
              }}
            >
              <Spin size="small" />
              <span>正在按需加载三维港区场景…</span>
            </div>
          }
        >
          <LazyPortSceneCanvas
            layout={layout}
            focusPreset={activePreset}
            selectedChargerId={selectedChargerId}
            selectedVehicleId={effectiveSelectedVehicleId}
            onSelectCharger={handleSelectCharger}
            onSelectVehicle={handleSelectVehicle}
            onReady={handleSceneReady}
          />
        </Suspense>
      </ErrorBoundary>
    </div>
  );
}
