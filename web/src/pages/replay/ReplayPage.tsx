import { EyeOutlined } from "@ant-design/icons";
import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Card, Empty, Space, Tag, Typography } from "antd";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useInRouterContext, useLocation } from "react-router";

import {
  createCachedReplayFetcher,
  EntityInspectorDrawer,
  EventLedgerPanel,
  inferEntityKind,
  type SelectedEntity,
  TimeBar,
} from "@/features/replay";
import { PortSceneView, type ScenarioLayoutInput, shortChargerLabel } from "@/features/scene3d";
import {
  buildHydrateContextFromScenario,
  createWorldWsBridge,
  useWorldSelect,
  worldStore,
} from "@/features/world";
import { listRuns, readRun, readScenario } from "@/shared/api/client";
import type { Run } from "@/shared/api/generated/run.v1";
import { formatUserError } from "@/shared/labels";
import { usePageTitle } from "@/shared/usePageTitle";

interface ReplayQueryTarget {
  runId: string | null;
  hasT: boolean;
  tMin: number;
  seq: number | null;
  entity: string | null;
  signature: string;
}

function parseReplaySearch(search: string): ReplayQueryTarget {
  const params = new URLSearchParams(search);
  const runIdParam = params.get("run_id");
  const id = runIdParam?.trim();
  const runId = id && !/^S\d{3}-BASELINE$/.test(id) ? id : null;
  const rawT = params.get("t");
  const parsedT = rawT !== null && rawT.trim() !== "" ? Number(rawT) : Number.NaN;
  const hasT = Number.isFinite(parsedT) && parsedT >= 0;
  const rawSeq = params.get("seq");
  const parsedSeq = rawSeq !== null && rawSeq.trim() !== "" ? Number(rawSeq) : Number.NaN;
  const entityParam = params.get("entity");
  const entity = entityParam && entityParam.trim() !== "" ? entityParam.trim() : null;
  const tMin = hasT ? parsedT : 0;
  const seq = Number.isInteger(parsedSeq) && parsedSeq > 0 ? parsedSeq : null;
  return {
    runId,
    hasT,
    tMin,
    seq,
    entity,
    signature: `${runId ?? ""}|${hasT ? tMin : "default"}|${seq ?? ""}|${entity ?? ""}`,
  };
}

function ReplayPageContent({ search }: { search: string }) {
  usePageTitle("回放台");

  const queryTarget = useMemo(() => parseReplaySearch(search), [search]);

  // Subscribe only to structural keys & immutable event log so 60x playback never re-renders this page at 10 Hz.
  const vehicleKeyList = useWorldSelect((s) => Object.keys(s.vehicles).sort().join(","));
  const chargerKeyList = useWorldSelect((s) => Object.keys(s.chargers).sort().join(","));
  const simTimeMin = useWorldSelect((s) => s.simTimeMin);
  const hasUnknownSoc = useWorldSelect((s) => Object.values(s.vehicles).some((v) => v.socUnknown));
  const eventLog = useWorldSelect((_s, store) => store.getEventLog());
  const [manualRunOverride, setManualRunOverride] = useState<{
    forQuerySignature: string;
    runId: string;
  } | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [selectedEntity, setSelectedEntity] = useState<SelectedEntity | null>(null);
  const [seekLatencyMs, setSeekLatencyMs] = useState<number | null>(null);
  const [seekError, setSeekError] = useState<string | null>(null);
  // Bind jump highlight strictly to the run where the initial URL seek succeeded so switching runs never bleeds highlight.
  const [appliedJump, setAppliedJump] = useState<{
    runId: string;
    tMin: number;
    seq: number | null;
    entity: string | null;
  } | null>(null);

  const fetcher = useMemo(() => createCachedReplayFetcher(), []);
  const bridgeRef = useRef<ReturnType<typeof createWorldWsBridge> | null>(null);
  const consumedQuerySigRef = useRef<string | null>(null);
  const lastCompletedSeekKeyRef = useRef<string | null>(null);
  const effectiveRunIdRef = useRef<string | null>(null);
  const seekGenRef = useRef(0);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    const seekGen = seekGenRef;
    return () => {
      mountedRef.current = false;
      seekGen.current++;
      worldStore.invalidatePendingSeeks();
    };
  }, []);

  const runsQuery = useQuery<Run[]>({
    queryKey: ["runs", "replay"],
    queryFn: () => listRuns({ limit: 50 }),
    retry: 1,
  });

  const runs = useMemo(
    () =>
      Array.isArray(runsQuery.data)
        ? runsQuery.data.filter((run) => run.run_id !== `${run.scenario_id}-BASELINE`)
        : [],
    [runsQuery.data],
  );
  const selectedRunId =
    manualRunOverride && manualRunOverride.forQuerySignature === queryTarget.signature
      ? manualRunOverride.runId
      : queryTarget.runId;
  const effectiveRunId = selectedRunId ?? runs[0]?.run_id ?? null;

  useLayoutEffect(() => {
    effectiveRunIdRef.current = effectiveRunId;
  }, [effectiveRunId]);

  const runFromList = useMemo(
    () => runs.find((r) => r.run_id === effectiveRunId) ?? null,
    [runs, effectiveRunId],
  );

  // Fallback for runs outside the recent 50-run list so scenario metadata & layout stay accurate.
  const fallbackRunQuery = useQuery<Run>({
    queryKey: ["run", "replay-fallback", effectiveRunId],
    queryFn: () => readRun(effectiveRunId!),
    enabled: Boolean(effectiveRunId) && runsQuery.isSuccess && runFromList === null,
    staleTime: 60_000,
    retry: 0,
  });

  const selectedRun = runFromList ?? fallbackRunQuery.data ?? null;

  const scenarioDetailQuery = useQuery({
    queryKey: ["scenario", "replay", selectedRun?.scenario_id],
    queryFn: () => readScenario(selectedRun!.scenario_id),
    enabled: Boolean(selectedRun?.scenario_id),
    staleTime: 60_000,
    retry: 0,
  });

  const scenarioDetail = useMemo(
    () =>
      scenarioDetailQuery.data &&
      Array.isArray(scenarioDetailQuery.data.nodes) &&
      Array.isArray(scenarioDetailQuery.data.vehicles) &&
      Array.isArray(scenarioDetailQuery.data.chargers)
        ? scenarioDetailQuery.data
        : null,
    [scenarioDetailQuery.data],
  );

  const scenarioLayout = useMemo<ScenarioLayoutInput | undefined>(() => {
    if (
      !scenarioDetail ||
      scenarioDetail.nodes.length === 0 ||
      scenarioDetail.chargers.length === 0
    ) {
      return undefined;
    }
    return {
      scenarioId: scenarioDetail.scenario_id,
      nodes: scenarioDetail.nodes,
      edges: scenarioDetail.edges,
      chargers: scenarioDetail.chargers,
    };
  }, [scenarioDetail]);

  const hydrateContext = useMemo(
    () => (scenarioDetail ? buildHydrateContextFromScenario(scenarioDetail) : undefined),
    [scenarioDetail],
  );
  const hydrateContextForActiveRun =
    hydrateContext &&
    (!selectedRun?.scenario_id || scenarioDetail?.scenario_id === selectedRun.scenario_id)
      ? hydrateContext
      : undefined;

  useEffect(() => {
    if (hydrateContextForActiveRun) {
      worldStore.setHydrateContext(hydrateContextForActiveRun);
    }
  }, [hydrateContextForActiveRun]);

  const performSeek = useCallback(
    async (runId: string, tMin: number) => {
      const myGen = ++seekGenRef.current;
      bridgeRef.current?.stop();
      bridgeRef.current = null;
      const t0 = performance.now();
      try {
        const applied = await worldStore.seek(runId, tMin, fetcher, hydrateContext);
        if (
          applied &&
          mountedRef.current &&
          myGen === seekGenRef.current &&
          effectiveRunIdRef.current === runId
        ) {
          setSeekError(null);
          setSeekLatencyMs(performance.now() - t0);
        }
      } catch (err) {
        if (
          mountedRef.current &&
          myGen === seekGenRef.current &&
          effectiveRunIdRef.current === runId
        ) {
          setSeekError(formatUserError(err, "加载回放进度失败，请稍后重试。"));
        }
      }
    },
    [fetcher, hydrateContext],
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
      seekGenRef.current++;
      setManualRunOverride({ forQuerySignature: queryTarget.signature, runId });
      setSelectedEntity(null);
      setDrawerOpen(false);
      setAppliedJump(null);
      setSeekLatencyMs(null);
      consumedQuerySigRef.current = null;
      lastCompletedSeekKeyRef.current = null;
      fetcher.clear(runId);
      if (runId === effectiveRunId) {
        worldStore.reset(runId);
        worldStore.setReplayClock({ speed: 1, paused: true, t: 0 });
        void runSeek(runId, 0);
      }
    },
    [effectiveRunId, fetcher, queryTarget.signature, runSeek],
  );

  // Initial and URL-driven seek: re-runs only when `effectiveRunId` or URL query target changes.
  // `worldStore.reset` clears any prior run's hydrateContext on run switch; when `scenarioDetail`
  // arrives, `worldStore.setHydrateContext` and the unknown-SOC effect below restore exact SOC%
  // without cancelling an in-flight seek or resetting the clock.
  useEffect(() => {
    const seekGen = seekGenRef;
    if (!effectiveRunId) {
      return;
    }
    const matchesQueryRun =
      queryTarget.hasT && (!queryTarget.runId || queryTarget.runId === effectiveRunId);
    const needsQuerySeek = matchesQueryRun && consumedQuerySigRef.current !== queryTarget.signature;
    const targetT = needsQuerySeek ? queryTarget.tMin : 0;
    const seekKey = `${effectiveRunId}:${targetT}:${needsQuerySeek ? queryTarget.signature : ""}`;

    const storeMismatch = worldStore.state.runId !== effectiveRunId || worldStore.mode !== "replay";
    const seekIncomplete = lastCompletedSeekKeyRef.current !== seekKey;

    if (storeMismatch || needsQuerySeek || seekIncomplete) {
      if (worldStore.state.runId !== effectiveRunId) {
        worldStore.reset(effectiveRunId);
      }
      if (hydrateContextForActiveRun) {
        worldStore.setHydrateContext(hydrateContextForActiveRun);
      }
      worldStore.setReplayClock({ speed: 1, paused: true, t: targetT });
      const t0 = performance.now();
      void worldStore.seek(effectiveRunId, targetT, fetcher, hydrateContextForActiveRun).then(
        (applied) => {
          if (applied && effectiveRunIdRef.current === effectiveRunId) {
            lastCompletedSeekKeyRef.current = seekKey;
            if (needsQuerySeek) {
              consumedQuerySigRef.current = queryTarget.signature;
              setAppliedJump({
                runId: effectiveRunId,
                tMin: queryTarget.tMin,
                seq: queryTarget.seq,
                entity: queryTarget.entity,
              });
            }
            setSeekError(null);
            setSeekLatencyMs(performance.now() - t0);
          }
        },
        (err: unknown) => {
          if (effectiveRunIdRef.current === effectiveRunId) {
            setSeekError(formatUserError(err, "加载回放进度失败，请稍后重试。"));
          }
        },
      );
    }
    return () => {
      seekGen.current++;
      bridgeRef.current?.stop();
      bridgeRef.current = null;
    };
    // Only trigger a new initial/URL seek when the active run or URL query signature changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [effectiveRunId, fetcher, queryTarget.signature]);

  // Re-hydrate at the CURRENT replay timestamp once scenario battery capacities arrive if any vehicle used unknown SOC.
  useEffect(() => {
    if (
      !effectiveRunId ||
      !hydrateContextForActiveRun ||
      !hasUnknownSoc ||
      worldStore.mode !== "replay" ||
      worldStore.state.runId !== effectiveRunId
    ) {
      return;
    }
    const currentT = worldStore.simNow();
    void worldStore
      .seek(effectiveRunId, currentT, fetcher, hydrateContextForActiveRun)
      .catch(() => undefined);
  }, [effectiveRunId, fetcher, hydrateContextForActiveRun, hasUnknownSoc]);

  const handleGoLive = useCallback(() => {
    if (!effectiveRunId) return;
    const liveRunId = effectiveRunId;
    fetcher.clear(liveRunId);
    worldStore.goLive();
    bridgeRef.current?.stop();
    const bridge = createWorldWsBridge(worldStore);
    bridgeRef.current = bridge;
    void bridge.followRun(liveRunId, { catchup: true }).catch((err) => {
      if (mountedRef.current && effectiveRunIdRef.current === liveRunId) {
        setSeekError(formatUserError(err, "连接实时数据流失败，请稍后重试。"));
      }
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

  const activeJumpForCurrentRun =
    appliedJump && appliedJump.runId === effectiveRunId ? appliedJump : null;

  const vehicleIds = useMemo(() => vehicleKeyList.split(",").filter(Boolean), [vehicleKeyList]);
  const chargerIds = useMemo(() => chargerKeyList.split(",").filter(Boolean), [chargerKeyList]);
  const state = worldStore.getState();
  const world =
    drawerOpen || worldStore.clock.paused
      ? state
      : {
          ...state,
          vehicles: Object.fromEntries(
            Object.entries(state.vehicles).map(([k, v]) => [k, { ...v, moveT0: null }]),
          ),
        };
  const effectiveSimTimeMin = drawerOpen ? simTimeMin : Math.floor(simTimeMin);

  useEffect(() => {
    return () => {
      fetcher.clear();
    };
  }, [fetcher]);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div className="page-header-row">
        <Space wrap align="center" size={10}>
          <Typography.Title level={2}>回放台</Typography.Title>
          {activeJumpForCurrentRun && (
            <Tag color="cyan" data-testid="replay-jump-tag">
              定位时刻 {activeJumpForCurrentRun.tMin.toFixed(3).replace(/\.?0+$/, "")}m
              {activeJumpForCurrentRun.seq ? ` · 事件 #${activeJumpForCurrentRun.seq}` : ""}
            </Tag>
          )}
        </Space>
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

      {runsQuery.isError && (
        <Alert
          type="error"
          showIcon
          title="模拟运行列表读取失败"
          description={formatUserError(
            runsQuery.error,
            "无法读取历史或进行中的模拟运行列表，请检查后台服务后重试。",
          )}
          action={
            <Button size="small" onClick={() => void runsQuery.refetch()}>
              重试
            </Button>
          }
        />
      )}

      {fallbackRunQuery.isError && !runFromList && effectiveRunId && (
        <Alert
          type="warning"
          showIcon
          data-testid="replay-fallback-run-error"
          title="历史运行详情读取失败"
          description={`运行 ${effectiveRunId} 不在最近 50 条列表中，且单条详情读取失败，暂无法获取车辆电池容量与充电桩布局。`}
          action={
            <Button size="small" onClick={() => void fallbackRunQuery.refetch()}>
              重试
            </Button>
          }
        />
      )}

      {scenarioDetailQuery.isError && (
        <Alert
          type="warning"
          showIcon
          data-testid="replay-scenario-error"
          title="场景基础信息读取失败"
          description="暂无法加载该运行的车辆电池容量与完整充电桩布局，部分车辆电量与充电桩状态可能显示为未知。"
          action={
            <Button size="small" onClick={() => void scenarioDetailQuery.refetch()}>
              重试
            </Button>
          }
        />
      )}

      {hasUnknownSoc && (
        <Alert
          type="warning"
          showIcon
          data-testid="replay-unknown-soc-alert"
          title="部分车辆电量尚待场景容量校验"
          description="当前进度快照缺少对应车辆的电池容量信息，暂无法换算精确剩余电量百分比（不将占位值作为实测电量）。"
        />
      )}

      {seekError && (
        <Alert
          type="error"
          showIcon
          title="回放加载失败"
          description={seekError}
          closable={{ onClose: () => setSeekError(null) }}
        />
      )}

      {!effectiveRunId && !runsQuery.isLoading && !runsQuery.isError ? (
        <>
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
          <Card size="small">
            <Empty description="暂无模拟运行记录，请先前往「调度台」创建并运行班次后再来回放查看。" />
          </Card>
        </>
      ) : (
        <>
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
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

            <Card
              size="small"
              title="三维回放画面（点击集卡或下方快捷按钮查看车辆、充电桩与任务详情）"
              styles={{ header: { flexWrap: "wrap", gap: 8 } }}
              extra={
                <Space wrap size={4} style={{ maxWidth: "100%" }}>
                  {vehicleIds.slice(0, 5).map((vid) => (
                    <Button
                      key={vid}
                      size="small"
                      title={`完整编号：${vid}`}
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
                  {vehicleIds.length > 5 && (
                    <Typography.Text
                      type="secondary"
                      data-testid="replay-quick-vehicles-scope"
                      style={{ fontSize: 11 }}
                    >
                      快捷展示前 5 / 共 {vehicleIds.length} 辆
                    </Typography.Text>
                  )}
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
                      title={cid}
                    >
                      {shortChargerLabel(cid)}
                    </Button>
                  ))}
                </Space>
              }
            >
              <PortSceneView
                scenarioLayout={scenarioLayout}
                canSwitchTo2D={false}
                height={480}
                selectedVehicleId={selectedEntity?.kind === "vehicle" ? selectedEntity.id : null}
                onSelectVehicle={(vid) => {
                  if (vid) {
                    setSelectedEntity({ kind: "vehicle", id: vid });
                    setDrawerOpen(true);
                  }
                }}
              />
            </Card>
          </div>

          <EventLedgerPanel
            events={eventLog}
            simTimeMin={effectiveSimTimeMin}
            highlightSeq={activeJumpForCurrentRun?.seq ?? null}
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
        simTimeMin={effectiveSimTimeMin}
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

function RoutedReplayPage() {
  const location = useLocation();
  return <ReplayPageContent search={location.search} />;
}

export function ReplayPage() {
  const inRouter = useInRouterContext();
  if (inRouter) {
    return <RoutedReplayPage />;
  }
  return <ReplayPageContent search={typeof window !== "undefined" ? window.location.search : ""} />;
}
