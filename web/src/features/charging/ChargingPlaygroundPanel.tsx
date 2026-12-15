import {
  CheckCircleOutlined,
  CloseCircleOutlined,
  PlayCircleOutlined,
  PushpinOutlined,
  ReloadOutlined,
  SwapOutlined,
  WarningOutlined,
} from "@ant-design/icons";
import { useQuery } from "@tanstack/react-query";
import {
  Alert,
  Button,
  Card,
  Checkbox,
  Col,
  Input,
  InputNumber,
  Row,
  Select,
  Space,
  Table,
  Tag,
  Typography,
} from "antd";
import { useMemo, useState } from "react";

import {
  type ChargingPlanOutput,
  type ChargingValidateResponse,
  listChargingAlgorithms,
  listRuns,
  listScenarios,
  optimizeCharging,
  readChargingJob,
  readRun,
  readRunState,
  readScenario,
  validateChargingPlan,
} from "@/shared/api/client";
import { EChartPanel } from "@/shared/components/EChartPanel";
import type { ChargingProblem } from "@/shared/api/generated/charging-problem.v1";

import type { ChargingConfigDraft } from "./configValidation";
import {
  buildProblemFromRunState,
  buildProblemFromScenario,
  createSampleChargingProblem,
  diffChargingPlans,
  formatShiftClock,
  PERIOD_TYPE_META,
  statusLabelZh,
  statusTagColor,
  TARIFF_TEMPLATES,
  type SessionDiffKind,
} from "./playgroundHelpers";

export interface ChargingPlaygroundPanelProps {
  draft: ChargingConfigDraft;
  runWithSession: <T>(fn: () => Promise<T>) => Promise<T>;
}

interface AlgorithmCompareRow {
  algorithm: string;
  status: ChargingPlanOutput["status"];
  fallbackFrom: string | null;
  energyCost: number;
  peakPowerKw: number;
  totalWaitMin: number;
  servedCount: number;
  rejectedCount: number;
  wallTimeMs: number | null;
  valid: boolean;
}

const ALGO_OPTIONS: Array<{ value: "auto" | "heuristic" | "milp_pulp" | "cpsat"; label: string }> =
  [
    { value: "auto", label: "自动回退链 (auto)" },
    { value: "heuristic", label: "启发式 (heuristic)" },
    { value: "milp_pulp", label: "MILP PuLP (milp_pulp)" },
    { value: "cpsat", label: "OR-Tools CP-SAT (cpsat)" },
  ];

const DIFF_ROW_BG: Record<SessionDiffKind, string> = {
  added: "#f6ffed",
  removed: "#fff2f0",
  changed: "#fffbe6",
  unchanged: "transparent",
};

const DIFF_TAG: Record<SessionDiffKind, { color: string; label: string }> = {
  added: { color: "green", label: "新增" },
  removed: { color: "red", label: "移除" },
  changed: { color: "orange", label: "变更" },
  unchanged: { color: "default", label: "不变" },
};

export function ChargingPlaygroundPanel({ draft, runWithSession }: ChargingPlaygroundPanelProps) {
  const [algorithm, setAlgorithm] = useState<"auto" | "heuristic" | "milp_pulp" | "cpsat">("auto");
  const [timeLimitMs, setTimeLimitMs] = useState<number>(1500);
  const [asyncMode, setAsyncMode] = useState<boolean>(false);
  const seed = 2026;

  const [sourceMode, setSourceMode] = useState<"sample" | "scenario" | "run">("sample");
  const [selectedScenarioId, setSelectedScenarioId] = useState<string>("S003");
  const [selectedRunId, setSelectedRunId] = useState<string>("");
  const [manualJson, setManualJson] = useState<{
    tariff: unknown;
    weights: unknown;
    text: string;
  } | null>(null);
  const [jsonError, setJsonError] = useState<string | null>(null);
  const [showJsonEditor, setShowJsonEditor] = useState<boolean>(false);

  const [solving, setSolving] = useState(false);
  const [comparing, setComparing] = useState(false);
  const [solveError, setSolveError] = useState<string | null>(null);
  const [asyncJobId, setAsyncJobId] = useState<string | null>(null);

  const [currentPlan, setCurrentPlan] = useState<ChargingPlanOutput | null>(null);
  const [baselinePlan, setBaselinePlan] = useState<ChargingPlanOutput | null>(null);
  const [validation, setValidation] = useState<ChargingValidateResponse | null>(null);
  const [compareRows, setCompareRows] = useState<AlgorithmCompareRow[]>([]);

  const algosQuery = useQuery({
    queryKey: ["charging-algorithms"],
    queryFn: listChargingAlgorithms,
    retry: 1,
  });

  const scenariosQuery = useQuery({
    queryKey: ["playground-scenarios"],
    queryFn: () => listScenarios(),
    retry: 1,
  });

  const runsQuery = useQuery({
    queryKey: ["playground-runs"],
    queryFn: () => listRuns({ limit: 20 }),
    retry: 1,
  });

  const buildOptions = useMemo(
    () => ({
      algorithm,
      timeLimitMs,
      seed,
      slotMin: 5,
    }),
    [algorithm, timeLimitMs, seed],
  );

  // Reset manual JSON override automatically whenever draft tariff or weights change.
  const jsonOverride =
    manualJson && manualJson.tariff === draft.tariff && manualJson.weights === draft.weights
      ? manualJson.text
      : null;

  const activeProblemJson = useMemo(() => {
    if (jsonOverride !== null) {
      return jsonOverride;
    }
    const fallbackTariff = draft.tariff.length > 0 ? draft.tariff : TARIFF_TEMPLATES[0]!.periods;
    const sample = createSampleChargingProblem(
      { tariff: fallbackTariff, weights: draft.weights },
      buildOptions,
    );
    return JSON.stringify(sample, null, 2);
  }, [jsonOverride, draft.tariff, draft.weights, buildOptions]);

  const parseActiveProblem = (): ChargingProblem | null => {
    try {
      const parsed = JSON.parse(activeProblemJson) as ChargingProblem;
      setJsonError(null);
      return parsed;
    } catch (err) {
      setJsonError(err instanceof Error ? err.message : String(err));
      return null;
    }
  };

  const handleLoadFromScenario = async () => {
    setSolveError(null);
    try {
      const scenario = await readScenario(selectedScenarioId);
      const problem = buildProblemFromScenario(scenario, draft, buildOptions);
      setManualJson({
        tariff: draft.tariff,
        weights: draft.weights,
        text: JSON.stringify(problem, null, 2),
      });
      setSourceMode("scenario");
    } catch (err) {
      setSolveError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleLoadFromRun = async () => {
    const targetRunId = selectedRunId || runsQuery.data?.[0]?.run_id;
    if (!targetRunId) {
      setSolveError("当前没有可用的历史或实时运行，请先在调度台创建运行或使用场景装配。");
      return;
    }
    setSolveError(null);
    try {
      const run = await readRun(targetRunId);
      const [scenario, state] = await Promise.all([
        readScenario(run.scenario_id),
        readRunState(targetRunId),
      ]);
      const problem = buildProblemFromRunState(scenario, targetRunId, state, draft, buildOptions);
      setManualJson({
        tariff: draft.tariff,
        weights: draft.weights,
        text: JSON.stringify(problem, null, 2),
      });
      setSelectedRunId(targetRunId);
      setSourceMode("run");
    } catch (err) {
      setSolveError(err instanceof Error ? err.message : String(err));
    }
  };

  const pollAsyncJob = async (jobId: string): Promise<ChargingPlanOutput> => {
    for (let attempt = 0; attempt < 30; attempt++) {
      const job = await readChargingJob(jobId);
      if (job.status === "completed" && job.plan) {
        return job.plan;
      }
      if (job.status === "failed") {
        throw new Error(job.error?.message ?? "异步充电优化作业失败");
      }
      await new Promise((resolve) => setTimeout(resolve, 200));
    }
    throw new Error(`异步作业 ${jobId} 轮询超时`);
  };

  const handleSolve = async () => {
    const problem = parseActiveProblem();
    if (!problem) return;

    setSolving(true);
    setSolveError(null);
    setAsyncJobId(null);
    try {
      const res = await runWithSession(() => optimizeCharging(problem, { asyncMode }));
      let plan: ChargingPlanOutput;
      if (res.kind === "accepted") {
        setAsyncJobId(res.accepted.job_id);
        plan = await pollAsyncJob(res.accepted.job_id);
      } else {
        plan = res.plan;
      }

      const check = await runWithSession(() => validateChargingPlan(problem, plan));
      if (currentPlan) {
        setBaselinePlan(currentPlan);
      }
      setCurrentPlan(plan);
      setValidation(check);
    } catch (err) {
      setSolveError(err instanceof Error ? err.message : String(err));
    } finally {
      setSolving(false);
    }
  };

  const handleCompareAlgorithms = async () => {
    const base = parseActiveProblem();
    if (!base) return;

    setComparing(true);
    setSolveError(null);
    const candidates: Array<"heuristic" | "milp_pulp" | "cpsat"> = [
      "heuristic",
      "milp_pulp",
      "cpsat",
    ];
    const rows: AlgorithmCompareRow[] = [];
    try {
      for (const algo of candidates) {
        const prob: ChargingProblem = {
          ...base,
          request_id: `${base.request_id}-${algo}`,
          options: { ...base.options, algorithm: algo, time_limit_ms: timeLimitMs },
        };
        const res = await runWithSession(() => optimizeCharging(prob));
        let plan: ChargingPlanOutput;
        if (res.kind === "accepted") {
          plan = await pollAsyncJob(res.accepted.job_id);
        } else {
          plan = res.plan;
        }
        const check = await runWithSession(() => validateChargingPlan(prob, plan));
        rows.push({
          algorithm: algo,
          status: plan.status,
          fallbackFrom: plan.algorithm.fallback_from ?? null,
          energyCost: plan.metrics.energy_cost,
          peakPowerKw: plan.metrics.peak_power_kw,
          totalWaitMin: plan.metrics.total_wait_min,
          servedCount: plan.sessions.length,
          rejectedCount: plan.rejected.length,
          wallTimeMs: plan.solver?.wall_time_ms ?? null,
          valid: check.valid,
        });
      }
      setCompareRows(rows);
    } catch (err) {
      setSolveError(err instanceof Error ? err.message : String(err));
    } finally {
      setComparing(false);
    }
  };

  const diffSummary = useMemo(
    () => (currentPlan ? diffChargingPlans(baselinePlan, currentPlan) : null),
    [baselinePlan, currentPlan],
  );

  const powerChartOption = useMemo(() => {
    if (!currentPlan || currentPlan.station_load.length === 0) return null;
    const loads = currentPlan.station_load;
    const xLabels = loads.map((l) => formatShiftClock(l.start_min));
    const powerValues = loads.map((l) => Number(l.power_kw.toFixed(2)));
    const priceValues = loads.map((l) => {
      const matched = draft.tariff.find(
        (p) => l.start_min >= p.start_min && l.start_min < p.end_min,
      );
      return matched ? matched.price_per_kwh : 0.75;
    });

    return {
      tooltip: { trigger: "axis" as const },
      legend: { top: 4 },
      grid: { left: 48, right: 48, top: 34, bottom: 28 },
      xAxis: { type: "category" as const, data: xLabels, name: "时刻" },
      yAxis: [
        { type: "value" as const, name: "功率 (kW)", min: 0 },
        { type: "value" as const, name: "元/kWh", min: 0 },
      ],
      series: [
        {
          name: "站充电功率",
          type: "bar" as const,
          data: powerValues,
          itemStyle: { color: "#1677ff" },
          markLine: {
            silent: true,
            symbol: "none",
            lineStyle: { type: "dashed" as const, color: "#cf1322" },
            data: [{ yAxis: 180, name: "站上限" }],
          },
        },
        {
          name: "分时电价",
          type: "line" as const,
          yAxisIndex: 1,
          step: "end" as const,
          symbol: "none",
          lineStyle: { color: "#fa8c16", width: 2 },
          data: priceValues,
        },
      ],
    };
  }, [currentPlan, draft.tariff]);

  return (
    <Card
      size="small"
      data-testid="charging-playground-card"
      title="在线充电试算与方案差异对比（实时调用 /api/v1/charging/*）"
      extra={
        algosQuery.data?.fallback_chain ? (
          <Space wrap size={4}>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              回退链：
            </Typography.Text>
            {algosQuery.data.fallback_chain.map((name) => (
              <Tag key={name} color="geekblue">
                {name}
              </Tag>
            ))}
          </Space>
        ) : undefined
      }
    >
      <Space orientation="vertical" size={14} style={{ width: "100%" }}>
        {algosQuery.data?.algorithms && (
          <Space wrap size={6} data-testid="registered-algorithms-bar">
            <Typography.Text strong style={{ fontSize: 12 }}>
              已注册充电插件：
            </Typography.Text>
            {algosQuery.data.algorithms.map((a) => (
              <Tag key={a.name} color="cyan">
                {a.name} v{a.version} ({a.capabilities.join(", ")})
              </Tag>
            ))}
          </Space>
        )}

        {/* Problem assembly & solver controls */}
        <Space wrap size={10} align="center">
          <Select
            size="small"
            aria-label="试算装配来源"
            data-testid="playground-source-select"
            style={{ width: 150 }}
            value={sourceMode}
            options={[
              { value: "sample", label: "内置 S003 样例" },
              { value: "scenario", label: "从场景装配" },
              { value: "run", label: "从运行状态装配" },
            ]}
            onChange={(val: "sample" | "scenario" | "run") => {
              setSourceMode(val);
              if (val === "sample") {
                setManualJson(null);
              }
            }}
          />
          {sourceMode === "scenario" && (
            <>
              <Select
                size="small"
                showSearch
                aria-label="选择试算场景"
                data-testid="playground-scenario-select"
                style={{ width: 170 }}
                value={selectedScenarioId}
                options={(scenariosQuery.data ?? []).map((s) => ({
                  value: s.scenario_id,
                  label: `${s.scenario_id} (${s.load_regime})`,
                }))}
                onChange={setSelectedScenarioId}
              />
              <Button
                size="small"
                icon={<ReloadOutlined />}
                data-testid="load-scenario-problem-btn"
                onClick={() => void handleLoadFromScenario()}
              >
                装配场景问题
              </Button>
            </>
          )}
          {sourceMode === "run" && (
            <>
              <Select
                size="small"
                showSearch
                aria-label="选择试算运行"
                data-testid="playground-run-select"
                style={{ width: 220 }}
                placeholder="选择已有运行"
                value={selectedRunId || undefined}
                options={(runsQuery.data ?? []).map((r) => ({
                  value: r.run_id,
                  label: `${r.run_id} (${r.scenario_id} · ${r.sim_time_min}m)`,
                }))}
                onChange={setSelectedRunId}
              />
              <Button
                size="small"
                icon={<ReloadOutlined />}
                data-testid="load-run-problem-btn"
                onClick={() => void handleLoadFromRun()}
              >
                装配运行状态
              </Button>
            </>
          )}

          <Select
            size="small"
            aria-label="试算算法"
            data-testid="playground-algo-select"
            style={{ width: 185 }}
            value={algorithm}
            options={ALGO_OPTIONS}
            onChange={(val: "auto" | "heuristic" | "milp_pulp" | "cpsat") => {
              setAlgorithm(val);
              setManualJson(null);
            }}
          />
          <InputNumber
            size="small"
            aria-label="时限毫秒"
            style={{ width: 95 }}
            min={100}
            max={10000}
            step={100}
            value={timeLimitMs}
            addonAfter="ms"
            onChange={(val) => {
              setTimeLimitMs(typeof val === "number" ? val : 1500);
              setManualJson(null);
            }}
          />
          <Checkbox
            checked={asyncMode}
            data-testid="async-mode-checkbox"
            onChange={(e) => setAsyncMode(e.target.checked)}
          >
            202 异步作业
          </Checkbox>
          <Button
            size="small"
            type="primary"
            icon={<PlayCircleOutlined />}
            loading={solving}
            data-testid="run-optimize-btn"
            onClick={() => void handleSolve()}
          >
            运行在线试算
          </Button>
          <Button
            size="small"
            icon={<SwapOutlined />}
            loading={comparing}
            data-testid="compare-algos-btn"
            onClick={() => void handleCompareAlgorithms()}
          >
            多算法横向对比
          </Button>
          <Button
            size="small"
            onClick={() => setShowJsonEditor((prev) => !prev)}
            data-testid="toggle-json-editor-btn"
          >
            {showJsonEditor ? "收起 Problem JSON" : "编辑 Problem JSON"}
          </Button>
        </Space>

        {showJsonEditor && (
          <Input.TextArea
            rows={6}
            aria-label="ChargingProblem JSON"
            data-testid="problem-json-textarea"
            value={activeProblemJson}
            onChange={(e) =>
              setManualJson({ tariff: draft.tariff, weights: draft.weights, text: e.target.value })
            }
          />
        )}

        {jsonError && (
          <Alert
            type="error"
            showIcon
            title="ChargingProblem JSON 解析失败"
            description={jsonError}
          />
        )}
        {solveError && (
          <Alert type="error" showIcon title="在线试算失败" description={solveError} />
        )}
        {asyncJobId && (
          <Alert
            type="info"
            showIcon
            data-testid="async-job-banner"
            title={`已通过 202 异步作业模式完成求解（Job ID: ${asyncJobId}）`}
          />
        )}

        {currentPlan && validation && diffSummary && (
          <>
            {/* Status, fallback_from, and independent hard-constraint validation banner */}
            <Alert
              type={
                currentPlan.status === "fallback" ||
                currentPlan.status === "timeout" ||
                !validation.valid
                  ? "warning"
                  : "success"
              }
              showIcon
              data-testid="optimize-status-banner"
              title={
                <Space wrap size={8}>
                  <Tag color={statusTagColor(currentPlan.status)} data-testid="plan-status-tag">
                    {statusLabelZh(currentPlan.status)}
                  </Tag>
                  <Typography.Text strong>
                    算法：{currentPlan.algorithm.name} v{currentPlan.algorithm.version}
                  </Typography.Text>
                  {currentPlan.algorithm.fallback_from && (
                    <Tag color="orange" data-testid="plan-fallback-tag">
                      回退自：{currentPlan.algorithm.fallback_from}
                    </Tag>
                  )}
                  {currentPlan.solver?.wall_time_ms !== null &&
                    currentPlan.solver?.wall_time_ms !== undefined && (
                      <Typography.Text type="secondary">
                        耗时 {currentPlan.solver.wall_time_ms.toFixed(1)} ms
                      </Typography.Text>
                    )}
                  <Tag
                    color={validation.valid ? "success" : "error"}
                    icon={validation.valid ? <CheckCircleOutlined /> : <CloseCircleOutlined />}
                    data-testid="plan-validate-tag"
                  >
                    {validation.valid
                      ? "独立硬约束校验通过（0 余量违规）"
                      : `独立校验失败 (${validation.violations.length} 项违规)`}
                  </Tag>
                  <Button
                    size="small"
                    icon={<PushpinOutlined />}
                    data-testid="pin-baseline-btn"
                    onClick={() => setBaselinePlan(currentPlan)}
                  >
                    存为对比基线
                  </Button>
                </Space>
              }
              description={
                (currentPlan.warnings && currentPlan.warnings.length > 0) ||
                validation.violations.length > 0 ? (
                  <Space orientation="vertical" size={2}>
                    {currentPlan.warnings?.map((w) => (
                      <Typography.Text key={w} type="warning">
                        <WarningOutlined /> {w}
                      </Typography.Text>
                    ))}
                    {validation.violations.map((v) => (
                      <Typography.Text key={v} type="danger">
                        • {v}
                      </Typography.Text>
                    ))}
                  </Space>
                ) : undefined
              }
            />

            {/* Metric diffs */}
            <Row gutter={[10, 10]} data-testid="plan-diff-section">
              {diffSummary.metrics.map((m) => {
                const tagColor =
                  m.trend === "improved" ? "green" : m.trend === "worsened" ? "red" : "default";
                const prefix = m.delta > 0 ? "+" : "";
                return (
                  <Col xs={12} md={6} key={m.key}>
                    <div
                      style={{
                        border: "1px solid #f0f0f0",
                        borderRadius: 6,
                        padding: "8px 10px",
                      }}
                    >
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        {m.label}
                      </Typography.Text>
                      <div style={{ fontSize: 18, fontWeight: 600, marginTop: 2 }}>
                        {m.after.toFixed(1)} {m.unit}
                      </div>
                      <Space size={6} style={{ marginTop: 2 }}>
                        {diffSummary.hasBaseline ? (
                          <>
                            <Tag color={tagColor} style={{ marginInlineEnd: 0 }}>
                              {prefix}
                              {m.delta.toFixed(1)} {m.unit}
                            </Tag>
                            <Typography.Text type="secondary" style={{ fontSize: 11 }}>
                              对比基线 {m.before.toFixed(1)}
                            </Typography.Text>
                          </>
                        ) : (
                          <Typography.Text type="secondary" style={{ fontSize: 11 }}>
                            首次试算（再次试算自动高亮差异）
                          </Typography.Text>
                        )}
                      </Space>
                    </div>
                  </Col>
                );
              })}
            </Row>

            <Row gutter={[14, 14]}>
              {/* Power curve chart */}
              <Col xs={24} lg={11}>
                <Typography.Text strong>
                  方案站级功率曲线与分时电价叠加（{currentPlan.sessions.length} 辆车已排充 ·{" "}
                  {currentPlan.rejected.length} 辆被拒）
                </Typography.Text>
                {powerChartOption ? (
                  <div aria-label="充电方案功率曲线">
                    <EChartPanel option={powerChartOption} height={260} testId="plan-power-chart" />
                  </div>
                ) : (
                  <Alert
                    type="info"
                    showIcon
                    style={{ marginTop: 8 }}
                    title="当前方案无站级功率输出（可能超时或无可行时段）。"
                  />
                )}
              </Col>

              {/* Session diff table */}
              <Col xs={24} lg={13}>
                <Space style={{ justifyContent: "space-between", width: "100%", marginBottom: 6 }}>
                  <Typography.Text strong>
                    车辆充电会话与差异高亮 ({diffSummary.sessions.length} 辆)
                  </Typography.Text>
                  {diffSummary.hasBaseline && (
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      绿=新增 · 橙=变更 · 红=移除
                    </Typography.Text>
                  )}
                </Space>
                <Table
                  rowKey="vehicleId"
                  size="small"
                  pagination={false}
                  data-testid="plan-sessions-diff-table"
                  dataSource={diffSummary.sessions}
                  onRow={(record) => ({
                    style: { background: DIFF_ROW_BG[record.kind] },
                  })}
                  columns={[
                    {
                      title: "车辆",
                      dataIndex: "vehicleId",
                      width: 96,
                      render: (vid: string, r) => (
                        <Space size={4}>
                          <Typography.Text strong delete={r.kind === "removed"}>
                            {vid}
                          </Typography.Text>
                          {diffSummary.hasBaseline && (
                            <Tag color={DIFF_TAG[r.kind].color} style={{ marginInlineEnd: 0 }}>
                              {DIFF_TAG[r.kind].label}
                            </Tag>
                          )}
                        </Space>
                      ),
                    },
                    {
                      title: "充电桩",
                      width: 92,
                      render: (_v, r) => r.after?.charger_id ?? r.before?.charger_id ?? "-",
                    },
                    {
                      title: "充电窗口",
                      width: 112,
                      render: (_v, r) => {
                        const s = r.after ?? r.before;
                        return s
                          ? `${formatShiftClock(s.start_min)}–${formatShiftClock(s.end_min)}`
                          : "-";
                      },
                    },
                    {
                      title: "SOC / 电量",
                      render: (_v, r) => {
                        const s = r.after ?? r.before;
                        if (!s) return "-";
                        return `${s.soc_before_pct.toFixed(0)}% → ${s.soc_after_pct.toFixed(0)}% (${s.energy_kwh.toFixed(1)} kWh)`;
                      },
                    },
                    {
                      title: "差异说明",
                      render: (_v, r) =>
                        r.changes.length > 0 ? r.changes.join("；") : "与基线一致",
                    },
                  ]}
                />
                {currentPlan.rejected.length > 0 && (
                  <div style={{ marginTop: 8 }}>
                    <Typography.Text type="danger" strong style={{ fontSize: 12 }}>
                      被拒车辆：
                    </Typography.Text>
                    {currentPlan.rejected.map((rej) => (
                      <Tag key={rej.vehicle_id} color="red" style={{ marginLeft: 4 }}>
                        {rej.vehicle_id} ({rej.reason})
                      </Tag>
                    ))}
                  </div>
                )}
              </Col>
            </Row>
          </>
        )}

        {compareRows.length > 0 && (
          <div data-testid="algo-compare-section">
            <Typography.Text strong>
              多算法横向对比（同问题 · 同时限 {timeLimitMs} ms）
            </Typography.Text>
            <Table<AlgorithmCompareRow>
              rowKey="algorithm"
              size="small"
              pagination={false}
              style={{ marginTop: 6 }}
              dataSource={compareRows}
              columns={[
                { title: "算法", dataIndex: "algorithm", width: 110 },
                {
                  title: "状态 / 回退",
                  render: (_v, r) => (
                    <Space size={4}>
                      <Tag color={statusTagColor(r.status)}>{statusLabelZh(r.status)}</Tag>
                      {r.fallbackFrom && <Tag color="orange">回退自 {r.fallbackFrom}</Tag>}
                    </Space>
                  ),
                },
                {
                  title: "电费 (元)",
                  dataIndex: "energyCost",
                  render: (v: number) => v.toFixed(2),
                },
                {
                  title: "峰值 (kW)",
                  dataIndex: "peakPowerKw",
                  render: (v: number) => v.toFixed(1),
                },
                {
                  title: "排队 (m)",
                  dataIndex: "totalWaitMin",
                  render: (v: number) => v.toFixed(1),
                },
                {
                  title: "排充 / 拒绝",
                  render: (_v, r) => `${r.servedCount} / ${r.rejectedCount}`,
                },
                {
                  title: "校验",
                  render: (_v, r) => (
                    <Tag color={r.valid ? "success" : "error"}>{r.valid ? "通过" : "违规"}</Tag>
                  ),
                },
              ]}
            />
          </div>
        )}

        {/* Helper summary of active tariff periods for quick reference */}
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          当前联动电价：
          {draft.tariff
            .map(
              (t) =>
                `${formatShiftClock(t.start_min)}–${formatShiftClock(t.end_min)} ${PERIOD_TYPE_META[t.period_type].label} ${t.price_per_kwh.toFixed(2)}元`,
            )
            .join(" · ") || "未配置"}
        </Typography.Text>
      </Space>
    </Card>
  );
}
