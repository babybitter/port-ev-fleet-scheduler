import { useQuery } from "@tanstack/react-query";
import { Alert, Card, Segmented, Space, Typography } from "antd";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router";

import {
  DecisionRationalePanel,
  ResourceGanttTabs,
  RunControlBar,
  YardCanvas2D,
} from "@/features/dispatch";
import { BaselineComparisonPanel, KpiStrip } from "@/features/kpi";
import { createCachedReplayFetcher } from "@/features/replay";
import { PortSceneView } from "@/features/scene3d";
import { createWorldWsBridge, useWorldSelect, worldStore } from "@/features/world";
import type { SimEvent } from "@/shared/api/generated/sim-event.v1";
import {
  advanceRun,
  ApiError,
  createRun,
  listRuns,
  listScenarios,
  openSession,
  readCapabilities,
  readJob,
  readRunDecisions,
  readRunKpi,
  readScenario,
  retryJob,
  sendCommand,
  snapshotRun,
} from "@/shared/api/client";
import { usePageTitle } from "@/shared/usePageTitle";

export function ConsolePage() {
  usePageTitle("调度台");
  const navigate = useNavigate();
  // Subscribe only to coarse structural keys and freeze Gantt/table updates during active 60x replay playback
  // so the 3D fleet animates at steady 60 FPS with zero >50ms main-thread long tasks.
  const worldRunId = useWorldSelect((s) => s.runId);
  const worldLastSeq = useWorldSelect((s) => s.lastSeq);
  const isPlayingReplay = useWorldSelect(
    (_s, store) => store.mode === "replay" && !store.clock.paused,
  );

  const [selectedRunId, setSelectedRunId] = useState<string | null>(() => {
    if (typeof window === "undefined") return null;
    return new URLSearchParams(window.location.search).get("run_id");
  });
  const [viewMode, setViewMode] = useState<"2d" | "3d">("3d");
  const [selectedVehicleId, setSelectedVehicleId] = useState<string | null>(null);
  const [actionBusy, setActionBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const fetcher = useMemo(() => createCachedReplayFetcher(), []);
  const bridgeRef = useRef<ReturnType<typeof createWorldWsBridge> | null>(null);
  const pollingTimerRef = useRef<number | null>(null);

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
    () => (Array.isArray(runsQuery.data) ? runsQuery.data : []),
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
  const effectiveRunId = selectedRunId ?? runs[0]?.run_id ?? null;
  const selectedRun = useMemo(
    () => runs.find((r) => r.run_id === effectiveRunId) ?? null,
    [runs, effectiveRunId],
  );

  // Only query scenario master data when a run is selected or user picks 2D topology view.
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
    // Poll KPI while a run is actively executing so live counters stay current.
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

  const kpi = useMemo(
    () => (kpiQuery.data && kpiQuery.data.summary ? kpiQuery.data : null),
    [kpiQuery.data],
  );
  const decisions = useMemo(
    () =>
      decisionsQuery.data && Array.isArray(decisionsQuery.data.items) ? decisionsQuery.data : null,
    [decisionsQuery.data],
  );
  const scenarioDetail = useMemo(
    () =>
      scenarioDetailQuery.data && Array.isArray(scenarioDetailQuery.data.nodes)
        ? scenarioDetailQuery.data
        : null,
    [scenarioDetailQuery.data],
  );

  const refreshAll = useCallback(async () => {
    await runsQuery.refetch();
    if (effectiveRunId) {
      await Promise.all([kpiQuery.refetch(), decisionsQuery.refetch()]);
    }
  }, [effectiveRunId, runsQuery, kpiQuery, decisionsQuery]);

  const syncRunEvents = useCallback(
    async (runId: string) => {
      const page = await fetcher.readRunEvents(runId, 0, 2000);
      const events = page.events as unknown as SimEvent[];
      worldStore.reset(runId);
      worldStore.goLive();
      worldStore.ingestEvents(events, { immediate: true });
    },
    [fetcher],
  );

  // Synchronize WorldStore from query params (?run_id=&speed=&t=) or selected run events.
  useEffect(() => {
    if (!effectiveRunId) return;
    const params =
      typeof window !== "undefined" ? new URLSearchParams(window.location.search) : null;
    const queryRun = params?.get("run_id");
    const rawSpeed = Number(params?.get("speed") ?? "1");
    const speed = Number.isFinite(rawSpeed) && rawSpeed > 0 ? Math.min(60, rawSpeed) : 1;
    const rawAt = Number(params?.get("t") ?? "0");
    const atMin = Number.isFinite(rawAt) && rawAt >= 0 ? rawAt : 0;

    if (queryRun && queryRun === effectiveRunId && params?.has("speed")) {
      worldStore.reset(effectiveRunId);
      worldStore.setReplayClock({ speed, paused: false, t: atMin });
      void worldStore.seek(effectiveRunId, atMin, fetcher).catch(() => undefined);
      return () => {
        worldStore.setReplayClock({ paused: true });
      };
    }

    // Skip re-syncing when hydrating the run that was just created and is being polled.
    if (worldStore.state.runId === effectiveRunId && pollingTimerRef.current !== null) {
      return;
    }

    let cancelled = false;
    worldStore.reset(effectiveRunId);
    worldStore.goLive();
    const bridge = createWorldWsBridge(worldStore);
    bridgeRef.current = bridge;

    const loadInitialAndConnect = async () => {
      try {
        await syncRunEvents(effectiveRunId);
        if (!cancelled) {
          void bridge.followRun(effectiveRunId, { catchup: false }).catch(() => undefined);
        }
      } catch {
        // Offline or transient error; WS catchup recovers cleanly when active.
      }
    };
    void loadInitialAndConnect();

    return () => {
      cancelled = true;
      bridge.stop();
      bridgeRef.current = null;
    };
  }, [effectiveRunId, fetcher, syncRunEvents]);

  // Clean up any active job polling timer on unmount.
  useEffect(() => {
    return () => {
      if (pollingTimerRef.current !== null) {
        window.clearInterval(pollingTimerRef.current);
      }
    };
  }, []);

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
      if (pollingTimerRef.current !== null) {
        window.clearInterval(pollingTimerRef.current);
      }
      const id = window.setInterval(() => {
        void readJob(jobId)
          .then(async (job) => {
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
              await syncRunEvents(runId);
              await refreshAll();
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
    [fetcher, refreshAll, syncRunEvents],
  );

  const handleMutation = useCallback(
    async (action: () => Promise<{ runId: string; jobId?: string }>) => {
      setActionBusy(true);
      setActionError(null);
      try {
        const res = await runWithSession(action);
        fetcher.clear(res.runId);
        if (res.runId !== selectedRunId) {
          worldStore.reset(res.runId);
          setSelectedRunId(res.runId);
        }
        await runsQuery.refetch();
        if (res.jobId) {
          pollJobUntilSettled(res.runId, res.jobId);
        } else {
          await refreshAll();
        }
      } catch (err) {
        setActionError(err instanceof Error ? err.message : String(err));
      } finally {
        setActionBusy(false);
      }
    },
    [fetcher, pollJobUntilSettled, refreshAll, runWithSession, runsQuery, selectedRunId],
  );

  const eventLog = useMemo(
    () => worldStore.getEventLog(),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [worldRunId, isPlayingReplay ? 0 : worldLastSeq],
  );
  const shiftLengthMin =
    selectedRun?.shift_length_min ?? scenarioDetailQuery.data?.shift_length_min ?? 480;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div
        style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}
      >
        <Typography.Title level={2} style={{ margin: 0 }}>
          调度台
        </Typography.Title>
        <Segmented
          value={viewMode}
          onChange={(v) => setViewMode(v as "2d" | "3d")}
          options={[
            { label: "3D 数字孪生", value: "3d" },
            { label: "2D 态势图", value: "2d" },
          ]}
        />
      </div>

      {actionError && (
        <Alert
          type="error"
          showIcon
          title="操作失败"
          description={actionError}
          closable={{ onClose: () => setActionError(null) }}
        />
      )}

      <RunControlBar
        scenarios={scenarios}
        capabilities={capabilities}
        runs={runs}
        selectedRunId={effectiveRunId}
        selectedRun={selectedRun}
        busy={actionBusy}
        onSelectRun={(id) => {
          fetcher.clear(id);
          setSelectedRunId(id);
        }}
        onRefresh={() => void refreshAll()}
        onCreateRun={(params) =>
          void handleMutation(async () => {
            const acc = await createRun(params);
            return { runId: acc.run_id, jobId: acc.job_id };
          })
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
        kpi={kpi}
        loading={kpiQuery.isLoading}
        onJumpToEvent={(_seq, tMin) => {
          if (effectiveRunId) {
            void navigate(
              `/replay?run_id=${encodeURIComponent(effectiveRunId)}&t=${tMin.toFixed(1)}`,
            );
          }
        }}
      />

      <div
        style={{
          display: "grid",
          gridTemplateColumns: "minmax(420px, 1.35fr) minmax(340px, 1fr)",
          gap: 14,
        }}
      >
        <Card
          size="small"
          title={
            <Space>
              <span>
                {viewMode === "3d"
                  ? "港区三维数字孪生（12 节点 · 17 边 · 3 充电位）"
                  : "港区二维态势拓扑图（12 节点 · 17 边 · 3 充电位）"}
              </span>
            </Space>
          }
        >
          {viewMode === "3d" ? (
            <PortSceneView
              height={400}
              selectedVehicleId={selectedVehicleId}
              onSelectVehicle={setSelectedVehicleId}
            />
          ) : (
            <YardCanvas2D
              scenario={scenarioDetail}
              height={400}
              selectedVehicleId={selectedVehicleId}
              onSelectVehicle={setSelectedVehicleId}
            />
          )}
        </Card>

        <DecisionRationalePanel page={decisions} loading={decisionsQuery.isLoading} />
      </div>

      {kpi && <BaselineComparisonPanel kpi={kpi} />}

      <ResourceGanttTabs
        events={eventLog}
        world={worldStore.getState()}
        shiftLengthMin={shiftLengthMin}
      />
    </div>
  );
}
