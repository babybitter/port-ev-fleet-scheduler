import { EyeOutlined } from "@ant-design/icons";
import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Card, Empty, Space, Typography } from "antd";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  createCachedReplayFetcher,
  EntityInspectorDrawer,
  EventLedgerPanel,
  inferEntityKind,
  type SelectedEntity,
  TimeBar,
} from "@/features/replay";
import { PortSceneView } from "@/features/scene3d";
import { createWorldWsBridge, useWorldState, worldStore } from "@/features/world";
import { listRuns } from "@/shared/api/client";
import type { Run } from "@/shared/api/generated/run.v1";
import { usePageTitle } from "@/shared/usePageTitle";

export function ReplayPage() {
  usePageTitle("回放台");

  const world = useWorldState();
  const [selectedRunId, setSelectedRunId] = useState<string | null>(() => {
    if (typeof window === "undefined") return null;
    return new URLSearchParams(window.location.search).get("run_id");
  });
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [selectedEntity, setSelectedEntity] = useState<SelectedEntity | null>(null);
  const [seekLatencyMs, setSeekLatencyMs] = useState<number | null>(null);
  const [seekError, setSeekError] = useState<string | null>(null);

  const fetcher = useMemo(() => createCachedReplayFetcher(), []);

  const bridgeRef = useRef<ReturnType<typeof createWorldWsBridge> | null>(null);

  const runsQuery = useQuery<Run[]>({
    queryKey: ["runs", "replay"],
    queryFn: () => listRuns({ limit: 50 }),
    retry: 1,
  });

  const runs = useMemo(
    () => (Array.isArray(runsQuery.data) ? runsQuery.data : []),
    [runsQuery.data],
  );
  const effectiveRunId = selectedRunId ?? runs[0]?.run_id ?? null;
  const selectedRun = useMemo(
    () => runs.find((r) => r.run_id === effectiveRunId) ?? null,
    [runs, effectiveRunId],
  );

  const performSeek = useCallback(
    async (runId: string, tMin: number) => {
      bridgeRef.current?.stop();
      bridgeRef.current = null;
      const t0 = performance.now();
      try {
        const applied = await worldStore.seek(runId, tMin, fetcher);
        if (applied) {
          setSeekError(null);
          setSeekLatencyMs(performance.now() - t0);
        }
      } catch (err) {
        setSeekError(err instanceof Error ? err.message : String(err));
      }
    },
    [fetcher],
  );

  const runSeek = useCallback(
    async (runId: string, tMin: number) => {
      setSeekError(null);
      await performSeek(runId, tMin);
    },
    [performSeek],
  );

  const handleSelectRun = useCallback(
    (runId: string) => {
      setSelectedRunId(runId);
      setSelectedEntity(null);
      fetcher.clear(runId);
      worldStore.reset(runId);
      worldStore.setReplayClock({ speed: 1, paused: true, t: 0 });
      void runSeek(runId, 0);
    },
    [fetcher, runSeek],
  );

  // Initial load once run list returns or query string selects a run
  useEffect(() => {
    if (!effectiveRunId) {
      return;
    }
    let cancelled = false;
    if (worldStore.state.runId !== effectiveRunId) {
      worldStore.reset(effectiveRunId);
      worldStore.setReplayClock({ speed: 1, paused: true, t: 0 });
      const t0 = performance.now();
      void worldStore.seek(effectiveRunId, 0, fetcher).then(
        (applied) => {
          if (!cancelled && applied) {
            setSeekError(null);
            setSeekLatencyMs(performance.now() - t0);
          }
        },
        (err: unknown) => {
          if (!cancelled) {
            setSeekError(err instanceof Error ? err.message : String(err));
          }
        },
      );
    }
    return () => {
      cancelled = true;
      worldStore.setReplayClock({ paused: true });
      bridgeRef.current?.stop();
      bridgeRef.current = null;
    };
  }, [effectiveRunId, fetcher]);

  const handleGoLive = useCallback(() => {
    if (!effectiveRunId) return;
    fetcher.clear(effectiveRunId);
    worldStore.goLive();
    bridgeRef.current?.stop();
    const bridge = createWorldWsBridge(worldStore);
    bridgeRef.current = bridge;
    void bridge.followRun(effectiveRunId, { catchup: true }).catch((err) => {
      setSeekError(err instanceof Error ? err.message : String(err));
    });
  }, [effectiveRunId, fetcher]);

  const handleTogglePlay = useCallback(() => {
    if (!effectiveRunId) return;
    if (worldStore.mode === "live") {
      void runSeek(effectiveRunId, worldStore.simNow());
      worldStore.setReplayClock({ paused: false });
      return;
    }
    worldStore.setReplayClock({ paused: !worldStore.clock.paused });
  }, [effectiveRunId, runSeek]);

  const handleChangeSpeed = useCallback((speed: number) => {
    worldStore.setReplayClock({ speed });
  }, []);

  const handleInspectById = useCallback((entityId: string) => {
    const kind = inferEntityKind(entityId, worldStore.getState());
    if (kind) {
      setSelectedEntity({ kind, id: entityId });
      setDrawerOpen(true);
    }
  }, []);

  const eventLog = worldStore.getEventLog();
  const vehicleIds = useMemo(() => Object.keys(world.vehicles).sort(), [world.vehicles]);
  const chargerIds = useMemo(() => Object.keys(world.chargers).sort(), [world.chargers]);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div
        style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}
      >
        <Typography.Title level={2} style={{ margin: 0 }}>
          回放台
        </Typography.Title>
        <Button
          icon={<EyeOutlined />}
          disabled={!effectiveRunId}
          onClick={() => {
            if (!selectedEntity && vehicleIds[0]) {
              setSelectedEntity({ kind: "vehicle", id: vehicleIds[0] });
            }
            setDrawerOpen(true);
          }}
        >
          实体检视抽屉
        </Button>
      </div>

      {seekError && (
        <Alert
          type="error"
          showIcon
          title="回放加载失败"
          description={seekError}
          closable={{ onClose: () => setSeekError(null) }}
        />
      )}

      <TimeBar
        runs={runs}
        runsLoading={runsQuery.isLoading}
        selectedRunId={effectiveRunId}
        selectedRun={selectedRun}
        seekLatencyMs={seekLatencyMs}
        onSelectRun={handleSelectRun}
        onRefreshRuns={() => void runsQuery.refetch()}
        onSeek={(tMin) => {
          if (effectiveRunId) {
            void runSeek(effectiveRunId, tMin);
          }
        }}
        onGoLive={handleGoLive}
        onTogglePlay={handleTogglePlay}
        onChangeSpeed={handleChangeSpeed}
      />

      {!effectiveRunId && !runsQuery.isLoading ? (
        <Card size="small">
          <Empty description="暂无仿真运行记录，请先从 API 或调度台发起运行后再进行回放。" />
        </Card>
      ) : (
        <>
          <Card
            size="small"
            title="三维回放态势（点击集卡或下方实体标签打开检视抽屉）"
            extra={
              <Space wrap size={4}>
                {vehicleIds.slice(0, 5).map((vid) => (
                  <Button
                    key={vid}
                    size="small"
                    type={
                      selectedEntity?.kind === "vehicle" && selectedEntity.id === vid
                        ? "primary"
                        : "default"
                    }
                    onClick={() => handleInspectById(vid)}
                  >
                    {vid}
                  </Button>
                ))}
                {chargerIds.map((cid) => (
                  <Button
                    key={cid}
                    size="small"
                    type={
                      selectedEntity?.kind === "charger" && selectedEntity.id === cid
                        ? "primary"
                        : "default"
                    }
                    onClick={() => handleInspectById(cid)}
                  >
                    {cid}
                  </Button>
                ))}
              </Space>
            }
          >
            <PortSceneView
              height={400}
              selectedVehicleId={selectedEntity?.kind === "vehicle" ? selectedEntity.id : null}
              onSelectVehicle={(vid) => {
                if (vid) {
                  setSelectedEntity({ kind: "vehicle", id: vid });
                  setDrawerOpen(true);
                }
              }}
            />
          </Card>

          <EventLedgerPanel
            events={eventLog}
            simTimeMin={world.simTimeMin}
            onSeek={(tMin) => {
              if (effectiveRunId) {
                void runSeek(effectiveRunId, tMin);
              }
            }}
            onInspectEntity={handleInspectById}
          />
        </>
      )}

      <EntityInspectorDrawer
        open={drawerOpen}
        selected={selectedEntity}
        state={world}
        events={eventLog}
        simTimeMin={world.simTimeMin}
        onClose={() => setDrawerOpen(false)}
        onSelectEntity={setSelectedEntity}
        onSeek={(tMin) => {
          if (effectiveRunId) {
            void runSeek(effectiveRunId, tMin);
          }
        }}
      />
    </div>
  );
}
