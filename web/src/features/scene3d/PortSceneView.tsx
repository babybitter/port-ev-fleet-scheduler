import { Alert, Button, Space, Spin, Tag } from "antd";
import {
  lazy,
  type ReactNode,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import { ErrorBoundary } from "@/app/ErrorBoundary";
import { useWorldSelect } from "@/features/world";

import {
  buildCameraPresets,
  buildPortLayout,
  DEFAULT_SCENARIO_LAYOUT,
  type ScenarioLayoutInput,
} from "./layout";
import { QUALITY_LABELS, useQuality } from "./quality";
import { clearAllVehiclePoses, getLiveVehiclePose } from "./vehiclePoses";

const LazyPortSceneCanvas = lazy(() => import("./PortSceneCanvas"));

export interface PortSceneViewProps {
  scenarioLayout?: ScenarioLayoutInput;
  selectedVehicleId?: string | null;
  onSelectVehicle?: (vehicleId: string | null) => void;
  height?: number;
  overlay?: ReactNode;
  canSwitchTo2D?: boolean;
  onSwitchTo2D?: () => void;
}

export function PortSceneView({
  scenarioLayout = DEFAULT_SCENARIO_LAYOUT,
  selectedVehicleId,
  onSelectVehicle,
  height = 480,
  overlay,
  canSwitchTo2D = false,
  onSwitchTo2D,
}: PortSceneViewProps) {
  const layout = useMemo(() => buildPortLayout(scenarioLayout), [scenarioLayout]);
  // Subscribe only to structural keys (vehicle membership, selected vehicle node) so per-frame
  // 60x motion never re-renders this shell; the fleet animates entirely inside useFrame.
  const vehicleKeyList = useWorldSelect((s) => Object.keys(s.vehicles).sort().join(","));
  const vehicleCount = useMemo(
    () => vehicleKeyList.split(",").filter(Boolean).length,
    [vehicleKeyList],
  );
  const quality = useQuality();

  const [internalSelectedVehicleId, setInternalSelectedVehicleId] = useState<string | null>(null);
  const effectiveSelectedVehicleId =
    selectedVehicleId !== undefined ? selectedVehicleId : internalSelectedVehicleId;
  const selectedVehicleNodeId = useWorldSelect((s) =>
    effectiveSelectedVehicleId ? (s.vehicles[effectiveSelectedVehicleId]?.nodeId ?? null) : null,
  );
  const selectedVehicle = useMemo(
    () =>
      effectiveSelectedVehicleId && selectedVehicleNodeId !== null
        ? { vehicleId: effectiveSelectedVehicleId, nodeId: selectedVehicleNodeId }
        : null,
    [effectiveSelectedVehicleId, selectedVehicleNodeId],
  );

  const presets = useMemo(
    () => buildCameraPresets(layout, selectedVehicle),
    [layout, selectedVehicle],
  );

  const [focusKey, setFocusKey] = useState("overview");
  const [focusResetNonce, setFocusResetNonce] = useState(0);
  const [followSelected, setFollowSelected] = useState(false);
  const [selectedChargerId, setSelectedChargerId] = useState<string | null>(null);
  const [hoverInfo, setHoverInfo] = useState<{
    x: number;
    y: number;
    title: string;
    detail: string;
  } | null>(null);
  const [sceneReady, setSceneReady] = useState(false);
  const [contextLost, setContextLost] = useState(false);
  const [toolbarTopPx, setToolbarTopPx] = useState(48);
  const toolbarRoRef = useRef<ResizeObserver | null>(null);

  const toolbarRefCallback = useCallback((el: HTMLDivElement | null) => {
    toolbarRoRef.current?.disconnect();
    toolbarRoRef.current = null;
    if (!el) return;
    const updateHeight = () => {
      const nextH = Math.max(40, Math.ceil(el.getBoundingClientRect().height) + 14);
      setToolbarTopPx((prev) => (Math.abs(prev - nextH) >= 4 ? nextH : prev));
    };
    updateHeight();
    if (typeof ResizeObserver !== "undefined") {
      const ro = new ResizeObserver(updateHeight);
      ro.observe(el);
      toolbarRoRef.current = ro;
    }
  }, []);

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
      } else {
        setFollowSelected(false);
      }
    },
    [onSelectVehicle, selectedVehicleId],
  );

  useEffect(() => {
    return () => {
      clearAllVehiclePoses();
    };
  }, []);

  const handleSceneReady = useCallback(() => {
    setSceneReady(true);
  }, []);

  const handleContextAliveChange = useCallback((alive: boolean) => {
    setContextLost(!alive);
  }, []);

  return (
    <div
      data-testid="port-scene-3d"
      data-scene-ready={sceneReady && !contextLost ? "true" : "false"}
      data-quality-tier={quality}
      data-vehicle-count={vehicleCount}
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
        ref={toolbarRefCallback}
        style={{
          position: "absolute",
          top: 8,
          left: 8,
          right: 8,
          zIndex: 10,
          display: "flex",
          justifyContent: "space-between",
          alignItems: "flex-start",
          pointerEvents: "none",
          flexWrap: "wrap",
          gap: 6,
        }}
      >
        <Space size={4} wrap style={{ pointerEvents: "auto" }}>
          {presets.map((preset) => (
            <Button
              key={preset.key}
              size="small"
              type={activePreset.key === preset.key ? "primary" : "default"}
              onClick={() => {
                setFocusKey(preset.key);
                setFocusResetNonce((n) => n + 1);
              }}
            >
              {preset.label}
            </Button>
          ))}
          {effectiveSelectedVehicleId && (
            <Button
              size="small"
              type={followSelected ? "primary" : "default"}
              data-testid="scene3d-follow-toggle"
              onClick={() => {
                setFocusKey(`vehicle:${effectiveSelectedVehicleId}`);
                setFocusResetNonce((n) => n + 1);
                setFollowSelected((prev) => !prev);
              }}
            >
              {followSelected ? "退出跟随" : "跟随选中车"}
            </Button>
          )}
        </Space>
        <Space size={4} wrap style={{ pointerEvents: "auto" }}>
          <Tag color="blue" style={{ marginInlineEnd: 0 }}>
            {layout.nodes.length} 节点 · {layout.edges.length} 边 · {layout.chargers.length} 充电位
          </Tag>
          <Tag
            color={quality === 2 ? "green" : quality === 1 ? "gold" : "default"}
            style={{ marginInlineEnd: 0 }}
          >
            {QUALITY_LABELS[quality]}
          </Tag>
        </Space>
      </div>

      {contextLost && (
        <div
          data-testid="scene3d-context-lost"
          style={{
            position: "absolute",
            inset: 0,
            zIndex: 15,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            padding: 24,
            background: "rgba(248, 250, 252, 0.9)",
          }}
        >
          <Alert
            type="warning"
            showIcon
            title="三维图形画面暂时中断"
            description={
              canSwitchTo2D
                ? "当前浏览器的三维渲染（WebGL）暂不可用，正在等待恢复；也可先切换「2D 平面图」继续查看调度状态。"
                : "当前浏览器的三维渲染（WebGL）暂不可用，正在等待恢复；时间轴、下方事件账本及实体检视抽屉仍可正常使用。"
            }
            action={
              canSwitchTo2D && onSwitchTo2D ? (
                <Button size="small" onClick={onSwitchTo2D}>
                  切换 2D 平面图
                </Button>
              ) : undefined
            }
          />
        </div>
      )}

      {overlay}

      <div
        style={{ width: "100%", height: "100%" }}
        onPointerMove={(e) => {
          const vid = effectiveSelectedVehicleId;
          if (!vid) {
            setHoverInfo(null);
            return;
          }
          const rect = e.currentTarget.getBoundingClientRect();
          const pose = getLiveVehiclePose(vid);
          setHoverInfo({
            x: e.clientX - rect.left,
            y: e.clientY - rect.top,
            title: vid,
            detail: pose
              ? `实时位置 (${pose.x.toFixed(1)}, ${pose.z.toFixed(1)})`
              : "点击左侧视角按钮可聚焦并跟随",
          });
        }}
        onPointerLeave={() => setHoverInfo(null)}
      >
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
              <div>
                三维视图加载失败，请重试渲染：
                {error instanceof Error ? error.message : String(error)}
              </div>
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
                <span>正在按需加载三维港区画面…</span>
              </div>
            }
          >
            <LazyPortSceneCanvas
              layout={layout}
              focusPreset={activePreset}
              focusResetNonce={focusResetNonce}
              toolbarTopPx={toolbarTopPx}
              selectedChargerId={selectedChargerId}
              selectedVehicleId={effectiveSelectedVehicleId}
              followSelected={followSelected}
              onSelectCharger={handleSelectCharger}
              onSelectVehicle={handleSelectVehicle}
              onReady={handleSceneReady}
              onContextAliveChange={handleContextAliveChange}
            />
          </Suspense>
        </ErrorBoundary>
      </div>

      {hoverInfo && (
        <div
          data-testid="scene3d-hover-tooltip"
          style={{
            position: "absolute",
            left: Math.min(hoverInfo.x + 12, 280),
            top: Math.max(52, hoverInfo.y - 34),
            zIndex: 12,
            pointerEvents: "none",
            background: "rgba(15, 23, 42, 0.88)",
            color: "#F8FAFC",
            padding: "4px 8px",
            borderRadius: 6,
            fontSize: 11,
            lineHeight: 1.4,
            whiteSpace: "nowrap",
          }}
        >
          <strong>{hoverInfo.title}</strong> · {hoverInfo.detail}
        </div>
      )}
    </div>
  );
}
