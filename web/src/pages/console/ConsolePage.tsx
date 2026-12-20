import Trace from "../Trace";
import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Card, Segmented, Space, Tag, Typography } from "antd";
import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useNavigate } from "react-router";

import { ActionReceiptBar } from "@/features/dispatch/ActionReceiptBar";
import type { ActionReceiptEntry } from "@/features/dispatch/ActionReceiptBar";
import { AuditTrailPanel } from "@/features/dispatch/AuditTrailPanel";
import type { CommandSubmission } from "@/features/dispatch/DisturbancePanel";
import { DecisionRationalePanel } from "@/features/dispatch/DecisionRationalePanel";
import { DisturbancePanel } from "@/features/dispatch/DisturbancePanel";
import { PlanApprovalPanel } from "@/features/dispatch/PlanApprovalModal";
import { RunControlBar } from "@/features/dispatch/RunControlBar";
import { YardCanvas2D } from "@/features/dispatch/YardCanvas2D";
import { KpiStrip } from "@/features/kpi/KpiStrip";
import { createCachedReplayFetcher } from "@/features/replay";
import { PortSceneView, type ScenarioLayoutInput } from "@/features/scene3d";
import {
  buildHydrateContextFromScenario,
  createWorldWsBridge,
  useWorldSelect,
  worldStore,
} from "@/features/world";
import {
  advanceRun,
  ApiError,
  type Command,
  createRun,
  decideRunPlan,
  listRuns,
  listScenarios,
  openSession,
  proposeRunPlan,
  readCapabilities,
  readCommand,
  readJob,
  readRun,
  readRunAudit,
  readRunDecisions,
  readRunKpi,
  readRunPlans,
  readScenario,
  retryJob,
  sendCommand,
  snapshotRun,
} from "@/shared/api/client";
import type { SimEvent } from "@/shared/api/generated/sim-event.v1";
import { COMMAND_ACTION_LABEL, formatUserError } from "@/shared/labels";
import { usePageTitle } from "@/shared/usePageTitle";

const DISTURBANCE_TYPE_ZH: Record<string, string> = {
  charger_outage: "充电桩停运",
  travel_time_surge: "道路通行变慢",
  urgent_task_surge: "紧急任务集中到达",
  vehicle_delay: "车辆临时延误",
};

const QUALITY_FAULT_ZH: Record<string, string> = {
  missing_soc: "电量缺失隔离",
  soc_outlier: "电量异常跳变",
  stale_charger_status: "充电桩状态过期",
  duplicate_task: "重复任务去重",
};

type ScopedReceiptEntry = ActionReceiptEntry & { runId?: string };

// Below-the-fold ECharts panels load on demand so cold `/` never downloads ~580 KB of ECharts/ZRender up front.
const LazyBaselineComparisonPanel = lazy(() =>
  import("@/features/kpi/BaselineComparisonPanel").then((m) => ({
    default: m.BaselineComparisonPanel,
  })),
);
const LazyResourceGanttTabs = lazy(() =>
  import("@/features/dispatch/ResourceGanttTabs").then((m) => ({ default: m.ResourceGanttTabs })),
);

export function ConsolePage() {
  usePageTitle("调度台");
  const navigate = useNavigate();
  // Subscribe only to coarse structural keys and freeze Gantt/table updates during active 60x replay playback
  // so the 3D fleet animates at steady 60 FPS with zero >50ms main-thread long tasks.
  const worldRunId = useWorldSelect((s) => s.runId);
  const worldLastSeq = useWorldSelect((s) => s.lastSeq);
  const wsConnected = useWorldSelect((_s, store) => store.connected);
  const isPlayingReplay = useWorldSelect(
    (_s, store) => store.mode === "replay" && !store.clock.paused,
  );

  const [selectedRunId, setSelectedRunId] = useState<string | null>(() => {
    if (typeof window === "undefined") return null;
    const id = new URLSearchParams(window.location.search).get("run_id")?.trim();
    return id && !/^S\d{3}-BASELINE$/.test(id) ? id : null;
  });
  const [viewMode, setViewMode] = useState<"2d" | "3d">("3d");
  const [selectedVehicleId, setSelectedVehicleId] = useState<string | null>(null);
  const [actionBusy, setActionBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [worldSyncError, setWorldSyncError] = useState<string | null>(null);
  const [worldSyncing, setWorldSyncing] = useState(false);
  const [receipts, setReceipts] = useState<ScopedReceiptEntry[]>([]);

  const syncGenRef = useRef(0);
  const activeRunIdRef = useRef<string | null>(null);
  const mountedRef = useRef(true);
  const actionSeqRef = useRef(0);
  const bridgeRef = useRef<ReturnType<typeof createWorldWsBridge> | null>(null);
  const pollingTimerRef = useRef<number | null>(null);
  const fetcher = useMemo(() => createCachedReplayFetcher(), []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const scenariosQuery = useQuery({
    queryKey: ["scenarios"],
    queryFn: () => listScenarios(),
    staleTime: 60_000,
  });
  const capsQuery = useQuery({
    queryKey: ["capabilities"],
    queryFn: () => readCapabilities(),
    staleTime: 60_000,
  });
  const runsQuery = useQuery({
    queryKey: ["runs", "console"],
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
  const scenarios = useMemo(
    () => (Array.isArray(scenariosQuery.data) ? scenariosQuery.data : []),
    [scenariosQuery.data],
  );
  const capabilities = useMemo(
    () => (capsQuery.data && Array.isArray(capsQuery.data.policies) ? capsQuery.data : null),
    [capsQuery.data],
  );
  const effectiveRunId = selectedRunId;
  const listedRun = useMemo(
    () => runs.find((r) => r.run_id === effectiveRunId) ?? null,
    [runs, effectiveRunId],
  );

  const fallback = useQuery({
    queryKey: ["run", "console-fallback", effectiveRunId],
    queryFn: () => readRun(effectiveRunId!),
    enabled: Boolean(effectiveRunId) && runsQuery.isSuccess && !listedRun,
    retry: false,
  });
  const selectedRun =
    listedRun ?? (fallback.data?.run_id === effectiveRunId ? fallback.data : null);

  useLayoutEffect(() => {
    activeRunIdRef.current = effectiveRunId;
  }, [effectiveRunId]);

  const visibleReceipts = useMemo(
    () =>
      receipts
        .filter((r) => !r.runId || r.runId === effectiveRunId)
        .map((r) => ({
          id: r.id,
          kind: r.kind,
          title: r.title,
          status: r.status,
          detail: r.detail,
          error: r.error,
          revision: r.revision,
        })),
    [receipts, effectiveRunId],
  );

  // Query scenario master data whenever a run is selected or user picks 2D topology view.
  const activeScenarioId = selectedRun?.scenario_id ?? (viewMode === "2d" ? "S001" : null);
  const scenarioDetailQuery = useQuery({
    queryKey: ["scenario", activeScenarioId],
    queryFn: () => readScenario(activeScenarioId!),
    enabled: Boolean(activeScenarioId),
    staleTime: 60_000,
  });

  const kpiQuery = useQuery({
    queryKey: ["run-kpi", effectiveRunId, selectedRun?.last_event_seq],
    queryFn: () => readRunKpi(effectiveRunId!),
    enabled: Boolean(effectiveRunId),
    refetchInterval: (query) => {
      const st = query.state.data?.status;
      return st === "running" || st === "created" ? 2000 : false;
    },
  });

  const decisionsQuery = useQuery({
    queryKey: ["run-decisions", effectiveRunId, selectedRun?.last_event_seq],
    queryFn: () => readRunDecisions(effectiveRunId!, { limit: 100, order: "desc" }),
    enabled: Boolean(effectiveRunId),
  });

  const plansQuery = useQuery({
    queryKey: ["run-plans", effectiveRunId, selectedRun?.revision],
    queryFn: () => readRunPlans(effectiveRunId!),
    enabled: Boolean(effectiveRunId),
  });

  const auditQuery = useQuery({
    queryKey: ["run-audit", effectiveRunId, selectedRun?.revision],
    queryFn: () => readRunAudit(effectiveRunId!),
    enabled: Boolean(effectiveRunId),
  });

  const kpi = useMemo(
    () => (kpiQuery.data && kpiQuery.data.summary ? kpiQuery.data : null),
    [kpiQuery.data],
  );
  const decisions = useMemo(
    () =>
      decisionsQuery.data && Array.isArray(decisionsQuery.data.items) ? decisionsQuery.data : null,
    [decisionsQuery.data],
  );
  const plans = useMemo(
    () => (plansQuery.data && Array.isArray(plansQuery.data.items) ? plansQuery.data : null),
    [plansQuery.data],
  );
  const audit = useMemo(
    () => (auditQuery.data && Array.isArray(auditQuery.data.commands) ? auditQuery.data : null),
    [auditQuery.data],
  );
  const scenarioDetail = useMemo(
    () =>
      scenarioDetailQuery.data && Array.isArray(scenarioDetailQuery.data.nodes)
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

  useEffect(() => {
    if (scenarioDetail) {
      worldStore.setHydrateContext(buildHydrateContextFromScenario(scenarioDetail));
    }
  }, [scenarioDetail]);

  const stopActivePolling = useCallback(() => {
    if (pollingTimerRef.current !== null) {
      window.clearInterval(pollingTimerRef.current);
      pollingTimerRef.current = null;
    }
  }, []);

  const stopActiveBridge = useCallback(() => {
    bridgeRef.current?.stop();
    bridgeRef.current = null;
  }, []);

  const refreshRunQueries = useCallback(async () => {
    const targetRun = activeRunIdRef.current;
    const targetGen = syncGenRef.current;
    if (!mountedRef.current || !targetRun || targetGen !== syncGenRef.current) {
      return;
    }
    await Promise.all([
      kpiQuery.refetch(),
      decisionsQuery.refetch(),
      plansQuery.refetch(),
      auditQuery.refetch(),
      ...(!listedRun ? [fallback.refetch()] : []),
    ]);
  }, [kpiQuery, decisionsQuery, plansQuery, auditQuery, listedRun, fallback]);

  const refreshAll = useCallback(async () => {
    await runsQuery.refetch();
    await refreshRunQueries();
  }, [runsQuery, refreshRunQueries]);

  const pushReceipt = useCallback((entry: ScopedReceiptEntry) => {
    setReceipts((prev) => [entry, ...prev.filter((item) => item.id !== entry.id)]);
  }, []);

  const syncRunEvents = useCallback(
    async (runId: string, gen: number): Promise<boolean> => {
      const page = await fetcher.readRunEvents(runId, 0, 2000);
      // Guard against stale out-of-order responses (A->B and A->B->A) before mutating global store.
      if (gen !== syncGenRef.current || activeRunIdRef.current !== runId) {
        return false;
      }
      const events = page.events as unknown as SimEvent[];
      worldStore.reset(runId);
      worldStore.goLive();
      worldStore.ingestEvents(events, { immediate: true });
      return true;
    },
    [fetcher],
  );

  const startWorldSync = useCallback(
    (runId: string, gen: number, isCancelled: () => boolean) => {
      stopActiveBridge();
      setWorldSyncError(null);
      setWorldSyncing(true);

      const runSync = async () => {
        try {
          const applied = await syncRunEvents(runId, gen);
          if (!applied || isCancelled() || gen !== syncGenRef.current) {
            return;
          }
          setWorldSyncError(null);
          setWorldSyncing(false);
          const bridge = createWorldWsBridge(worldStore);
          bridgeRef.current = bridge;
          void bridge.followRun(runId, { catchup: false }).catch(() => undefined);
        } catch (err) {
          if (isCancelled() || gen !== syncGenRef.current) {
            return;
          }
          setWorldSyncing(false);
          setWorldSyncError(formatUserError(err, "读取实时运行事件失败，请点击重新同步。"));
        }
      };
      void runSync();
    },
    [stopActiveBridge, syncRunEvents],
  );

  // Synchronize WorldStore from query params (?run_id=&speed=&t=) or selected run events.
  useEffect(() => {
    if (!effectiveRunId) return;
    const gen = ++syncGenRef.current;
    let cancelled = false;
    const isCancelled = () => cancelled || gen !== syncGenRef.current;

    const params =
      typeof window !== "undefined" ? new URLSearchParams(window.location.search) : null;
    const queryRun = params?.get("run_id");
    const rawSpeed = Number(params?.get("speed") ?? "1");
    const speed = Number.isFinite(rawSpeed) && rawSpeed > 0 ? Math.min(60, rawSpeed) : 1;
    const rawAt = Number(params?.get("t") ?? "0");
    const atMin = Number.isFinite(rawAt) && rawAt >= 0 ? rawAt : 0;

    if (queryRun && queryRun === effectiveRunId && params?.has("speed")) {
      stopActiveBridge();
      stopActivePolling();
      worldStore.reset(effectiveRunId);
      worldStore.setReplayClock({ speed, paused: false, t: atMin });
      void worldStore.seek(effectiveRunId, atMin, fetcher).catch(() => undefined);
      return () => {
        cancelled = true;
        worldStore.setReplayClock({ paused: true });
      };
    }

    // Skip re-syncing when hydrating the run that was just created and is being polled.
    if (worldStore.state.runId === effectiveRunId && pollingTimerRef.current !== null) {
      return () => {
        cancelled = true;
      };
    }

    stopActivePolling();
    worldStore.reset(effectiveRunId);
    worldStore.goLive();
    startWorldSync(effectiveRunId, gen, isCancelled);

    return () => {
      cancelled = true;
      stopActiveBridge();
    };
  }, [effectiveRunId, fetcher, startWorldSync, stopActiveBridge, stopActivePolling]);

  // Clean up any active job polling timer and WS bridge on unmount.
  useEffect(() => {
    const syncGen = syncGenRef;
    const actionSeq = actionSeqRef;
    return () => {
      syncGen.current++;
      actionSeq.current++;
      stopActivePolling();
      stopActiveBridge();
    };
  }, [stopActiveBridge, stopActivePolling]);

  const runWithSession = useCallback(async <T,>(fn: () => Promise<T>): Promise<T> => {
    try {
      return await fn();
    } catch (err) {
      if (err instanceof ApiError && err.needsSession) {
        await openSession();
        return await fn();
      }
      throw err;
    }
  }, []);

  const pollJobUntilSettled = useCallback(
    (runId: string, jobId: string) => {
      stopActivePolling();
      const id = window.setInterval(() => {
        if (!mountedRef.current || activeRunIdRef.current !== runId) {
          window.clearInterval(id);
          if (pollingTimerRef.current === id) {
            pollingTimerRef.current = null;
          }
          return;
        }
        void readJob(jobId)
          .then(async (job) => {
            if (
              !mountedRef.current ||
              activeRunIdRef.current !== runId ||
              pollingTimerRef.current !== id
            ) {
              window.clearInterval(id);
              if (pollingTimerRef.current === id) {
                pollingTimerRef.current = null;
              }
              return;
            }
            if (
              job.status === "completed" ||
              job.status === "failed" ||
              job.status === "cancelled"
            ) {
              window.clearInterval(id);
              if (pollingTimerRef.current === id) {
                pollingTimerRef.current = null;
              }
              fetcher.clear(runId);
              const gen = ++syncGenRef.current;
              await syncRunEvents(runId, gen).catch(() => undefined);
              if (
                mountedRef.current &&
                activeRunIdRef.current === runId &&
                gen === syncGenRef.current
              ) {
                await refreshAll();
              }
            }
          })
          .catch(() => {
            window.clearInterval(id);
            if (pollingTimerRef.current === id) {
              pollingTimerRef.current = null;
            }
          });
      }, 250);
      pollingTimerRef.current = id;
    },
    [fetcher, refreshAll, stopActivePolling, syncRunEvents],
  );

  const handleMutation = useCallback(
    async (
      action: () => Promise<{ runId: string; jobId?: string }>,
      options?: { selectCreatedRun?: boolean },
    ) => {
      const actionSeq = ++actionSeqRef.current;
      const originRunId = activeRunIdRef.current;
      const originGen = syncGenRef.current;
      setActionBusy(true);
      setActionError(null);
      try {
        const res = await runWithSession(action);
        if (!mountedRef.current) {
          return;
        }
        fetcher.clear(res.runId);
        const contextUnchanged =
          originGen === syncGenRef.current && activeRunIdRef.current === originRunId;
        const shouldSwitch =
          options?.selectCreatedRun === true
            ? originGen === syncGenRef.current
            : contextUnchanged && res.runId !== originRunId;
        if (shouldSwitch) {
          stopActivePolling();
          stopActiveBridge();
          syncGenRef.current++;
          activeRunIdRef.current = res.runId;
          worldStore.reset(res.runId);
          setSelectedRunId(res.runId);
        }
        await runsQuery.refetch();
        if (!mountedRef.current) {
          return;
        }
        if (res.jobId) {
          if (activeRunIdRef.current === res.runId && (contextUnchanged || shouldSwitch)) {
            pollJobUntilSettled(res.runId, res.jobId);
          }
        } else if (activeRunIdRef.current === res.runId && (contextUnchanged || shouldSwitch)) {
          await refreshRunQueries();
        }
      } catch (err) {
        if (mountedRef.current && actionSeq === actionSeqRef.current) {
          setActionError(formatUserError(err, "操作未能完成，请检查当前运行状态后重试。"));
        }
      } finally {
        if (mountedRef.current && actionSeq === actionSeqRef.current) {
          setActionBusy(false);
        }
      }
    },
    [
      fetcher,
      pollJobUntilSettled,
      refreshRunQueries,
      runWithSession,
      runsQuery,
      stopActiveBridge,
      stopActivePolling,
    ],
  );

  const handleCommandSubmission = useCallback(
    async (submission: CommandSubmission): Promise<Command> => {
      if (!effectiveRunId) {
        throw new Error("请先选择模拟运行");
      }
      const targetRunId = effectiveRunId;
      let receipt = await runWithSession(() => sendCommand(targetRunId, submission));
      const eventKey = String(submission.args.event_type ?? submission.args.fault_type ?? "");
      const title =
        submission.action === "disturbance.inject"
          ? `突发情况指令 · ${DISTURBANCE_TYPE_ZH[eventKey] ?? eventKey} (${submission.command_id})`
          : `异常数据指令 · ${QUALITY_FAULT_ZH[eventKey] ?? eventKey} (${submission.command_id})`;

      const formatDetail = (cmd: Command) =>
        cmd.status === "acknowledged"
          ? `指令已受理（当前状态版本 v${cmd.revision ?? cmd.expected_revision}），实际执行结果请查看下方操作与执行记录`
          : `提交时基于状态版本 v${cmd.expected_revision}`;

      const recordIfActive = (cmd: Command) => {
        if (activeRunIdRef.current !== targetRunId) {
          return;
        }
        pushReceipt({
          id: cmd.command_id,
          runId: targetRunId,
          kind: "command",
          title,
          status: cmd.status,
          detail: formatDetail(cmd),
          error: cmd.error ?? null,
          revision: cmd.revision,
        });
      };

      recordIfActive(receipt);

      // Poll queued receipt briefly until settled, stopping updates if user switches run.
      for (let attempt = 0; attempt < 15 && receipt.status === "queued"; attempt++) {
        await new Promise((resolve) => window.setTimeout(resolve, 150));
        receipt = await readCommand(receipt.command_id);
        recordIfActive(receipt);
      }
      if (activeRunIdRef.current === targetRunId) {
        void refreshRunQueries();
      }
      return receipt;
    },
    [effectiveRunId, pushReceipt, refreshRunQueries, runWithSession],
  );

  const handleSelectRun = useCallback(
    (id: string) => {
      actionSeqRef.current++;
      setActionBusy(false);
      stopActivePolling();
      stopActiveBridge();
      syncGenRef.current++;
      setSelectedVehicleId(null);
      setActionError(null);
      setWorldSyncError(null);
      fetcher.clear(id);
      setSelectedRunId(id);
    },
    [fetcher, stopActiveBridge, stopActivePolling],
  );

  const eventLog = useMemo(
    () => worldStore.getEventLog(),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [worldRunId, isPlayingReplay ? 0 : worldLastSeq],
  );
  const shiftLengthMin =
    selectedRun?.shift_length_min ?? scenarioDetailQuery.data?.shift_length_min ?? 480;

  const chargerIds = useMemo(
    () => scenarioDetail?.chargers.map((c) => c.charger_id),
    [scenarioDetail],
  );
  const vehicleIds = useMemo(
    () => scenarioDetail?.vehicles.map((v) => v.vehicle_id),
    [scenarioDetail],
  );
  const taskIds = useMemo(() => scenarioDetail?.tasks.map((t) => t.task_id), [scenarioDetail]);

  const queryFailureMessage = scenariosQuery.isError
    ? `场景列表加载失败：${formatUserError(scenariosQuery.error, "请稍后重试。")}`
    : capsQuery.isError
      ? `调度策略列表读取失败：${formatUserError(capsQuery.error, "请点击重试。")}`
      : runsQuery.isError
        ? `模拟运行列表加载失败：${formatUserError(runsQuery.error, "请稍后重试。")}`
        : scenarioDetailQuery.isError
          ? `场景基础信息加载失败：${formatUserError(scenarioDetailQuery.error, "三维与平面视图将暂时使用默认港区布局。")}`
          : kpiQuery.isError
            ? `核心指标读取失败：${formatUserError(kpiQuery.error, "请点击重试。")}`
            : decisionsQuery.isError || plansQuery.isError || auditQuery.isError
              ? "部分调度决策、审批或执行记录读取失败，请点击重试刷新。"
              : null;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div className="page-header-row">
        <Space wrap align="center" size={10}>
          <Typography.Title level={2}>调度台</Typography.Title>
          {effectiveRunId && (
            <Tag color={worldSyncError ? "error" : wsConnected ? "green" : "default"}>
              {worldSyncError
                ? "实时同步失败"
                : worldSyncing
                  ? "正在同步运行数据…"
                  : wsConnected
                    ? "实时连接正常"
                    : "定时刷新模式"}
            </Tag>
          )}
        </Space>
        <Segmented
          value={viewMode}
          onChange={(v) => setViewMode(v as "2d" | "3d")}
          options={[
            { label: "3D 数字孪生", value: "3d" },
            { label: "2D 平面图", value: "2d" },
          ]}
        />
      </div>

      <div
        data-testid="workflow-guide-bar"
        style={{
          display: "flex",
          flexWrap: "wrap",
          alignItems: "center",
          gap: "6px 12px",
          padding: "8px 12px",
          borderRadius: 6,
          background: "#FFFFFF",
          border: "1px solid #E2E8F0",
          fontSize: 12,
          color: "#475569",
        }}
      >
        <Typography.Text strong style={{ fontSize: 12, color: "#0F172A" }}>
          新手操作指引：
        </Typography.Text>
        <Tag color="teal" style={{ marginInlineEnd: 0 }}>
          ① 调度台：创建并运行班次模拟
        </Tag>
        <span>→</span>
        <Tag style={{ marginInlineEnd: 0 }}>② 回放台：回看过程与电量变化</Tag>
        <span>→</span>
        <Tag style={{ marginInlineEnd: 0 }}>③ 充电配置：设置充电桩、电价与试算</Tag>
        <span>→</span>
        <Tag style={{ marginInlineEnd: 0 }}>④ 评估实验室：批量对比不同调度方案</Tag>
      </div>

      {queryFailureMessage && (
        <Alert
          type="error"
          showIcon
          data-testid="console-query-error"
          title="数据读取异常"
          description={queryFailureMessage}
          action={
            <Button
              size="small"
              onClick={() => {
                void refreshAll();
                if (scenariosQuery.isError) void scenariosQuery.refetch();
                if (capsQuery.isError) void capsQuery.refetch();
                if (scenarioDetailQuery.isError) void scenarioDetailQuery.refetch();
              }}
            >
              重试加载
            </Button>
          }
        />
      )}

      {worldSyncError && effectiveRunId && (
        <Alert
          type="error"
          showIcon
          data-testid="world-sync-error"
          title="运行数据同步失败"
          description={`无法读取运行 ${effectiveRunId} 的最新动态：${worldSyncError} 重试仅恢复画面同步，不会重复提交调度指令。`}
          action={
            <Button
              size="small"
              data-testid="retry-world-sync-btn"
              onClick={() => {
                const gen = ++syncGenRef.current;
                const cancelled = false;
                startWorldSync(effectiveRunId, gen, () => cancelled || gen !== syncGenRef.current);
              }}
            >
              重新同步数据
            </Button>
          }
        />
      )}

      {actionError && (
        <Alert
          type="error"
          showIcon
          title="操作失败"
          description={actionError}
          closable={{ onClose: () => setActionError(null) }}
        />
      )}

      {!effectiveRunId && <ActionReceiptBar receipts={visibleReceipts} />}

      <RunControlBar
        scenarios={scenarios}
        capabilities={capabilities}
        runs={runs}
        selectedRunId={effectiveRunId}
        selectedRun={selectedRun}
        busy={actionBusy}
        onSelectRun={handleSelectRun}
        onRefresh={() => {
          void refreshAll();
          if (effectiveRunId) {
            const gen = ++syncGenRef.current;
            const cancelled = false;
            startWorldSync(effectiveRunId, gen, () => cancelled || gen !== syncGenRef.current);
          }
        }}
        onCreateRun={(params) =>
          void handleMutation(
            async () => {
              const acc = await createRun(params);
              return { runId: acc.run_id, jobId: acc.job_id };
            },
            { selectCreatedRun: true },
          )
        }
        onStep={() =>
          effectiveRunId &&
          void handleMutation(async () => {
            const acc = await advanceRun(effectiveRunId, {});
            return { runId: acc.run_id, jobId: acc.job_id };
          })
        }
        onAdvanceSlice={() =>
          effectiveRunId &&
          void handleMutation(async () => {
            const cur = selectedRun?.sim_time_min ?? 0;
            const acc = await advanceRun(effectiveRunId, {
              to_min: Math.min(shiftLengthMin, cur + 60),
            });
            return { runId: acc.run_id, jobId: acc.job_id };
          })
        }
        onAdvanceFull={() =>
          effectiveRunId &&
          void handleMutation(async () => {
            const acc = await advanceRun(effectiveRunId, { to_min: shiftLengthMin });
            return { runId: acc.run_id, jobId: acc.job_id };
          })
        }
        onSnapshot={() =>
          effectiveRunId &&
          void handleMutation(async () => {
            const acc = await snapshotRun(effectiveRunId);
            return { runId: acc.run_id, jobId: acc.job_id };
          })
        }
        onCancel={() =>
          effectiveRunId &&
          selectedRun &&
          void handleMutation(async () => {
            await sendCommand(effectiveRunId, {
              command_id: `CANCEL-${effectiveRunId}-${Date.now()}`,
              expected_revision: selectedRun.revision,
              action: "run.cancel",
              args: {},
            });
            return { runId: effectiveRunId };
          })
        }
        onRetryJob={(jobId) =>
          effectiveRunId &&
          void handleMutation(async () => {
            const acc = await retryJob(jobId);
            return { runId: acc.run_id, jobId: acc.job_id };
          })
        }
      />

      <KpiStrip
        unselected={!effectiveRunId}
        kpi={kpi}
        loading={kpiQuery.isLoading}
        error={
          kpiQuery.isError
            ? formatUserError(kpiQuery.error, "核心指标读取失败，请点击重试。")
            : null
        }
        onRetry={() => void kpiQuery.refetch()}
        onJumpToEvent={(seq, tMin) => {
          if (effectiveRunId) {
            void navigate(
              `/replay?run_id=${encodeURIComponent(effectiveRunId)}&t=${encodeURIComponent(String(tMin))}&seq=${seq}`,
            );
          }
        }}
      />

      <div className="console-main-grid">
        <Card
          size="small"
          title={
            <Space>
              <span>
                {viewMode === "3d"
                  ? "港区三维实景监控（12 节点 · 17 路段 · 3 充电位）"
                  : "港区二维平面分布图（12 节点 · 17 路段 · 3 充电位）"}
              </span>
              {selectedRun && <Tag>{selectedRun.scenario_id}</Tag>}
            </Space>
          }
        >
          {viewMode === "3d" ? (
            <PortSceneView
              scenarioLayout={scenarioLayout}
              canSwitchTo2D
              onSwitchTo2D={() => setViewMode("2d")}
              height={480}
              selectedVehicleId={selectedVehicleId}
              onSelectVehicle={setSelectedVehicleId}
            />
          ) : (
            <YardCanvas2D
              scenario={scenarioDetail}
              height={480}
              selectedVehicleId={selectedVehicleId}
              onSelectVehicle={setSelectedVehicleId}
            />
          )}
        </Card>

        <DecisionRationalePanel
          policy={selectedRun?.policy}
          page={decisions}
          loading={decisionsQuery.isLoading}
        />
      </div>

      {effectiveRunId && (
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          <ActionReceiptBar receipts={visibleReceipts} />
          {worldRunId === effectiveRunId && (
            <Trace
              key={effectiveRunId}
              events={eventLog.filter((e) => e.seq <= worldLastSeq)}
              decisions={decisions?.run_id === effectiveRunId ? decisions : null}
              rolling={selectedRun?.policy === "rolling_heuristic"}
            />
          )}
          <div className="console-ops-grid">
            <DisturbancePanel
              disabled={Boolean(
                selectedRun && ["finished", "cancelled", "failed"].includes(selectedRun.status),
              )}
              currentRevision={selectedRun?.revision ?? 0}
              currentSimTimeMin={selectedRun?.sim_time_min ?? 0}
              scenarioId={selectedRun?.scenario_id ?? null}
              chargerIds={chargerIds}
              vehicleIds={vehicleIds}
              taskIds={taskIds}
              onSubmitCommand={handleCommandSubmission}
            />
            <PlanApprovalPanel
              plans={plans}
              loading={plansQuery.isLoading}
              canPropose={Boolean(
                selectedRun && !["finished", "cancelled", "failed"].includes(selectedRun.status),
              )}
              onPropose={async () => {
                const proposed = await runWithSession(() => proposeRunPlan(effectiveRunId));
                pushReceipt({
                  id: `PROP-${proposed.plan_id}`,
                  runId: effectiveRunId,
                  kind: "plan_decision",
                  title: `已生成待审批方案 · ${proposed.plan_id}`,
                  status: "queued",
                  detail: `基于状态版本 v${proposed.base_revision}，请点击「审批确认」完成处理`,
                  revision: proposed.base_revision,
                });
                await refreshAll();
              }}
              onDecide={async (planId, body) => {
                const res = await runWithSession(() => decideRunPlan(effectiveRunId, planId, body));
                pushReceipt({
                  id: res.action_id,
                  runId: effectiveRunId,
                  kind: "plan_decision",
                  title: `方案审批 · ${COMMAND_ACTION_LABEL[res.action] ?? res.action} (${res.plan_id})`,
                  status: res.plan_status,
                  detail: res.reason ?? `审批人：${res.actor}`,
                  revision: res.revision,
                });
                await refreshAll();
              }}
            />
          </div>
        </div>
      )}

      {kpi && (
        <Suspense fallback={<Card size="small" loading />}>
          <LazyBaselineComparisonPanel kpi={kpi} />
        </Suspense>
      )}

      <Suspense fallback={<Card size="small" loading />}>
        <LazyResourceGanttTabs
          events={eventLog}
          world={worldStore.getState()}
          shiftLengthMin={shiftLengthMin}
        />
      </Suspense>

      {effectiveRunId && <AuditTrailPanel audit={audit} loading={auditQuery.isLoading} />}
    </div>
  );
}
