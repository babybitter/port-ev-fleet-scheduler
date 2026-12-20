import {
  CheckCircleOutlined,
  DownloadOutlined,
  ExperimentOutlined,
  PlayCircleOutlined,
  ReloadOutlined,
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
  Progress,
  Row,
  Select,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import { useMemo, useState } from "react";
import { ReportDashboard } from "./ReportDashboard";

import {
  ApiError,
  createEvaluation,
  evaluationExportUrl,
  listEvaluations,
  listScenarios,
  openSession,
  readEvaluation,
  type EvaluationDetailResponse,
  type EvaluationJobSummary,
} from "@/shared/api/client";
import { EChartPanel } from "@/shared/components/EChartPanel";
import { formatUserError, JOB_STATUS_LABEL, policyLabel } from "@/shared/labels";

import {
  buildRegimeComparisonOption,
  EVALUATION_POLICIES,
  extractPairedDeltaRows,
  regimeLabelZh,
  scenariosForRegime,
} from "./evaluationHelpers";

const REGIME_BUTTONS: Array<{ id: "all" | "normal" | "peak" | "stress"; label: string }> = [
  { id: "normal", label: "选常规负荷组" },
  { id: "peak", label: "选高峰负荷组" },
  { id: "stress", label: "选压力负荷组" },
  { id: "all", label: "全选 30 场景" },
];

const EXPORT_FORMAT_LABELS: Record<"json" | "csv" | "csv_zh" | "trials_csv" | "markdown", string> =
  {
    json: "导出 JSON",
    csv: "导出汇总 CSV",
    csv_zh: "中文汇总 CSV",
    trials_csv: "导出试验明细 CSV",
    markdown: "导出 Markdown",
  };

const STATUS_COLOR: Record<string, string> = {
  queued: "default",
  running: "processing",
  completed: "success",
  failed: "error",
  cancelled: "warning",
};

const POLICY_LABEL_LOOKUP = Object.fromEntries(
  EVALUATION_POLICIES.map((p) => [p.id, policyLabel(p.id)]),
);

export function EvaluationWorkbench() {
  const [suite, setSuite] = useState("web-eval");
  const [selectedScenarios, setSelectedScenarios] = useState<string[]>(["S001", "S003"]);
  const [selectedPolicies, setSelectedPolicies] = useState<string[]>([
    "fcfs_baseline",
    "rolling_heuristic",
  ]);
  const [baseline, setBaseline] = useState<string>("fcfs_baseline");
  const [seedMode, setSeedMode] = useState<"scenario" | "custom">("scenario");
  const [customSeed, setCustomSeed] = useState<number>(42);
  const [workers, setWorkers] = useState<number>(2);
  const [metricKey, setMetricKey] = useState<string>("on_time_completion_rate_pct");

  const [activeEvalId, setActiveEvalId] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const scenariosQuery = useQuery({
    queryKey: ["eval-scenarios"],
    queryFn: () => listScenarios(),
    retry: 1,
  });

  const jobsQuery = useQuery({
    queryKey: ["evaluations"],
    queryFn: () => listEvaluations(30),
    refetchInterval: (query) => {
      const list = query.state.data;
      const hasActive =
        Array.isArray(list) && list.some((j) => j.status === "queued" || j.status === "running");
      return hasActive ? 1000 : false;
    },
    retry: 1,
  });

  const effectiveEvalId = activeEvalId ?? jobsQuery.data?.[0]?.job_id ?? null;

  const detailQuery = useQuery<EvaluationDetailResponse>({
    queryKey: ["evaluation-detail", effectiveEvalId],
    queryFn: () => readEvaluation(effectiveEvalId!),
    enabled: effectiveEvalId !== null,
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === "queued" || status === "running" ? 300 : false;
    },
    retry: 1,
  });

  const scenarios = useMemo(
    () => (Array.isArray(scenariosQuery.data) ? scenariosQuery.data : []),
    [scenariosQuery.data],
  );
  const jobs = useMemo(
    () => (Array.isArray(jobsQuery.data) ? jobsQuery.data : []),
    [jobsQuery.data],
  );
  const detail = detailQuery.data ?? null;
  const report = detail?.report ?? null;

  const pairedRows = useMemo(() => {
    const pd = report?.paired_delta as Record<string, unknown> | undefined;
    return extractPairedDeltaRows(pd);
  }, [report]);

  const policyLabelOf = (pol: string) => POLICY_LABEL_LOOKUP[pol] ?? policyLabel(pol);
  const formatPairLabel = (pair: string) =>
    pair
      .split("-vs-")
      .map((part) => policyLabelOf(part))
      .join(" 对比 ");

  const onTimeOption = useMemo(() => {
    if (!report) return null;
    const groups = report.groups as Record<
      string,
      { scenarios: number; metrics: Record<string, Record<string, number>> }
    >;
    const policies = (report.policies as string[]) ?? [];
    const label =
      metricKey === "on_time_completion_rate_pct"
        ? "准时完成率 (%)"
        : metricKey === "energy_per_completed_task_kwh"
          ? "单任务耗电量 (kWh)"
          : "平均逾期时长 (分钟)";
    return buildRegimeComparisonOption(groups, policies, metricKey, label);
  }, [report, metricKey]);

  const handleLaunch = async () => {
    setSubmitting(true);
    setSubmitError(null);
    try {
      const payload = {
        suite: suite.trim() || "web-eval",
        scenario_ids: selectedScenarios,
        policies: selectedPolicies,
        baseline: selectedPolicies.includes(baseline) ? baseline : selectedPolicies[0],
        seeds: seedMode === "custom" ? [customSeed] : [],
        workers,
      };
      let accepted;
      try {
        accepted = await createEvaluation(payload);
      } catch (err) {
        if (err instanceof ApiError && err.needsSession) {
          await openSession();
          accepted = await createEvaluation(payload);
        } else {
          throw err;
        }
      }
      setActiveEvalId(accepted.job_id);
      void jobsQuery.refetch();
    } catch (err) {
      setSubmitError(formatUserError(err, "发起批量评估失败，请检查所选场景与策略后重试。"));
    } finally {
      setSubmitting(false);
    }
  };

  const selectRegime = (regime: "all" | "normal" | "peak" | "stress") => {
    const ids = scenariosForRegime(scenarios, regime);
    setSelectedScenarios(ids);
  };

  const reportObj = report as Record<string, unknown> | null;
  const actualBaseline = String(reportObj?.baseline ?? "");
  const fingerprint = reportObj?.fingerprint as
    { code?: string; inputs?: string; deps?: string } | undefined;
  const latencyMs = reportObj?.latency_ms as
    | Record<string, { p50: number | null; p95: number | null; max: number | null; count: number }>
    | undefined;
  const groupsData = reportObj?.groups as
    | Record<string, { scenarios: number; metrics: Record<string, Record<string, number>> }>
    | undefined;

  return (
    <Space orientation="vertical" size={14} style={{ width: "100%" }}>
      {/* 1. Launch new batch evaluation */}
      <Card
        size="small"
        data-testid="eval-launch-card"
        title="发起批量策略对比评估（自动模拟多个场景并对比不同调度策略）"
      >
        <Space orientation="vertical" size={12} style={{ width: "100%" }}>
          <Row gutter={[12, 10]}>
            <Col xs={24} md={6}>
              <Typography.Text strong style={{ display: "block", marginBottom: 4 }}>
                评估任务名称
              </Typography.Text>
              <Input
                aria-label="评估套件名称"
                data-testid="eval-suite-input"
                value={suite}
                onChange={(e) => setSuite(e.target.value)}
              />
            </Col>
            <Col xs={24} md={6}>
              <Typography.Text strong style={{ display: "block", marginBottom: 4 }}>
                快捷负荷组选择
              </Typography.Text>
              <Space wrap size={4}>
                {REGIME_BUTTONS.map((btn) => (
                  <Button
                    key={btn.id}
                    size="small"
                    data-testid={`eval-regime-${btn.id}`}
                    onClick={() => selectRegime(btn.id)}
                  >
                    {btn.label}
                  </Button>
                ))}
              </Space>
            </Col>
            <Col xs={24} md={6}>
              <Typography.Text strong style={{ display: "block", marginBottom: 4 }}>
                并行计算数与随机种子
              </Typography.Text>
              <Space wrap size={6}>
                <InputNumber
                  size="small"
                  aria-label="并发工作数"
                  min={1}
                  max={8}
                  value={workers}
                  onChange={(v) => setWorkers(typeof v === "number" ? v : 2)}
                />
                <Select
                  size="small"
                  aria-label="种子模式"
                  style={{ minWidth: 0, width: "100%", maxWidth: 120 }}
                  value={seedMode}
                  options={[
                    { value: "scenario", label: "场景默认种子" },
                    { value: "custom", label: "自定义种子" },
                  ]}
                  onChange={(v: "scenario" | "custom") => setSeedMode(v)}
                />
                {seedMode === "custom" && (
                  <InputNumber
                    size="small"
                    aria-label="自定义种子"
                    data-testid="eval-custom-seed-input"
                    min={0}
                    value={customSeed}
                    onChange={(v) => setCustomSeed(typeof v === "number" ? v : 42)}
                  />
                )}
              </Space>
            </Col>
            <Col xs={24} md={6}>
              <Typography.Text strong style={{ display: "block", marginBottom: 4 }}>
                对比基准策略
              </Typography.Text>
              <Select
                size="small"
                aria-label="基线策略"
                data-testid="eval-baseline-select"
                style={{ width: "100%" }}
                value={baseline}
                options={EVALUATION_POLICIES.map((p) => ({ value: p.id, label: p.label }))}
                onChange={setBaseline}
              />
            </Col>
          </Row>

          <Row gutter={[12, 10]}>
            <Col xs={24} lg={13}>
              <Typography.Text strong style={{ display: "block", marginBottom: 4 }}>
                参与评估场景（已选 {selectedScenarios.length} 个）
              </Typography.Text>
              <Select
                mode="multiple"
                size="small"
                showSearch
                aria-label="评估场景多选"
                data-testid="eval-scenarios-select"
                style={{ width: "100%" }}
                placeholder="选择 1 至 30 个场景"
                value={selectedScenarios}
                onChange={setSelectedScenarios}
                options={scenarios.map((s) => ({
                  value: s.scenario_id,
                  label: `${s.scenario_id}（${s.load_regime === "normal" ? "常规负荷" : s.load_regime === "peak" ? "高峰负荷" : s.load_regime === "stress" ? "压力负荷" : s.load_regime}）`,
                }))}
                maxTagCount={8}
              />
            </Col>
            <Col xs={24} lg={11}>
              <Typography.Text strong style={{ display: "block", marginBottom: 4 }}>
                参与对比策略（5 档策略多选）
              </Typography.Text>
              <Checkbox.Group
                data-testid="eval-policies-group"
                value={selectedPolicies}
                onChange={(vals) => setSelectedPolicies(vals as string[])}
              >
                <Space wrap size={8}>
                  {EVALUATION_POLICIES.map((p) => (
                    <Checkbox key={p.id} value={p.id}>
                      {p.label}
                    </Checkbox>
                  ))}
                </Space>
              </Checkbox.Group>
            </Col>
          </Row>

          <Space wrap>
            <Button
              type="primary"
              icon={<PlayCircleOutlined />}
              loading={submitting}
              disabled={selectedScenarios.length === 0 || selectedPolicies.length === 0}
              data-testid="eval-launch-btn"
              onClick={() => void handleLaunch()}
            >
              发起批量评估 ({selectedScenarios.length * selectedPolicies.length} 试验)
            </Button>
            <Button
              icon={<ReloadOutlined />}
              onClick={() => {
                void jobsQuery.refetch();
                if (effectiveEvalId) void detailQuery.refetch();
              }}
            >
              刷新作业状态
            </Button>
          </Space>

          {submitError && (
            <Alert type="error" showIcon title="发起评估失败" description={submitError} />
          )}
          {(scenariosQuery.isError || jobsQuery.isError) && (
            <Alert
              type="error"
              showIcon
              title="评估基础数据加载失败"
              description="场景列表或评估任务历史读取异常，请检查后台服务后重试。"
              action={
                <Button
                  size="small"
                  onClick={() => {
                    void scenariosQuery.refetch();
                    void jobsQuery.refetch();
                  }}
                >
                  重试
                </Button>
              }
            />
          )}
        </Space>
      </Card>

      {/* 2. Evaluation job list & active detail */}
      <Row gutter={[14, 14]}>
        <Col xs={24} lg={8}>
          <Card size="small" data-testid="eval-jobs-card" title={`评估任务历史 (${jobs.length})`}>
            <Table<EvaluationJobSummary>
              rowKey="job_id"
              size="small"
              pagination={{ pageSize: 6, size: "small", showSizeChanger: false }}
              dataSource={jobs}
              onRow={(rec) => ({
                onClick: () => setActiveEvalId(rec.job_id),
                style: {
                  cursor: "pointer",
                  background: rec.job_id === effectiveEvalId ? "#e6f4ff" : undefined,
                },
              })}
              columns={[
                {
                  title: "任务 / 名称",
                  render: (_v, r) => (
                    <Space orientation="vertical" size={0}>
                      <Typography.Text strong code>
                        {r.job_id}
                      </Typography.Text>
                      <Typography.Text type="secondary" style={{ fontSize: 11 }}>
                        {r.suite}
                      </Typography.Text>
                    </Space>
                  ),
                },
                {
                  title: "状态",
                  width: 96,
                  render: (_v, r) => (
                    <Tag color={STATUS_COLOR[r.status] ?? "default"}>
                      {JOB_STATUS_LABEL[r.status] ?? r.status}
                    </Tag>
                  ),
                },
                {
                  title: "进度",
                  width: 70,
                  render: (_v, r) => `${r.progress.progress_pct.toFixed(0)}%`,
                },
              ]}
            />
          </Card>
        </Col>

        <Col xs={24} lg={16}>
          <Card
            size="small"
            data-testid="eval-detail-card"
            title={
              detail
                ? `评估详情：${detail.job_id} (${detail.suite})`
                : "评估详情（请选择左侧任务或发起新评估）"
            }
            extra={
              detail &&
              detail.status === "completed" && (
                <Space wrap size={6}>
                  {(["json", "csv", "csv_zh", "trials_csv", "markdown"] as const).map((fmt) => (
                    <Button
                      key={fmt}
                      size="small"
                      icon={<DownloadOutlined />}
                      href={evaluationExportUrl(detail.job_id, fmt)}
                      download
                      data-testid={`eval-export-${fmt}`}
                    >
                      {EXPORT_FORMAT_LABELS[fmt]}
                    </Button>
                  ))}
                </Space>
              )
            }
          >
            {detailQuery.isLoading ? (
              <Card size="small" loading data-testid="eval-detail-loading" />
            ) : detailQuery.isError ? (
              <Alert
                type="error"
                showIcon
                title="评估详情读取失败"
                description={formatUserError(
                  detailQuery.error,
                  "无法读取选中评估任务的报告详情，请点击重试。",
                )}
                action={
                  <Button size="small" onClick={() => void detailQuery.refetch()}>
                    重试
                  </Button>
                }
              />
            ) : !detail ? (
              <Alert
                type="info"
                showIcon
                icon={<ExperimentOutlined />}
                title="暂无评估记录，请在上方选择场景与策略后发起批量评估。"
              />
            ) : (
              <Space orientation="vertical" size={14} style={{ width: "100%" }}>
                {/* Progress & Lease */}
                <div data-testid="eval-progress-section">
                  <Space wrap style={{ justifyContent: "space-between", width: "100%" }}>
                    <Space wrap size={8}>
                      <Tag
                        color={STATUS_COLOR[detail.status] ?? "default"}
                        data-testid="eval-status-tag"
                      >
                        {JOB_STATUS_LABEL[detail.status] ?? detail.status}
                      </Tag>
                      <Typography.Text strong>
                        进度：{detail.progress.completed_trials} / {detail.progress.total_trials}{" "}
                        试验
                      </Typography.Text>
                      <Tooltip title="后台计算期间通过租约维持任务心跳，避免多个节点重复执行同一评估任务">
                        <Typography.Text type="secondary" data-testid="eval-lease-text">
                          后台任务锁：
                          {detail.lease_until
                            ? `后台计算中（续期至 ${new Date(detail.lease_until).toLocaleTimeString()}）`
                            : "无活动租约"}
                        </Typography.Text>
                      </Tooltip>
                    </Space>
                    {detail.status === "completed" && (
                      <Tag color="success" icon={<CheckCircleOutlined />}>
                        评估报告已就绪
                      </Tag>
                    )}
                  </Space>
                  <Progress
                    percent={Math.round(detail.progress.progress_pct)}
                    status={detail.status === "failed" ? "exception" : "active"}
                    style={{ marginTop: 6 }}
                  />
                </div>

                {/* Fingerprints */}
                {fingerprint && (
                  <div data-testid="eval-fingerprints">
                    <Typography.Text strong style={{ display: "block", marginBottom: 4 }}>
                      结果复现校验指纹（用于核对代码、输入数据与运行环境一致）：
                    </Typography.Text>
                    <Space wrap size={6}>
                      <Tag>代码版本：{fingerprint.code?.slice(0, 16)}</Tag>
                      <Tag>输入数据：{fingerprint.inputs?.slice(0, 16)}</Tag>
                      <Tag>依赖环境：{fingerprint.deps}</Tag>
                    </Space>
                  </div>
                )}

                {/* Report charts, paired deltas, unfavorable, latency */}
                {reportObj && (
                  <>
                    <Space wrap align="center" data-testid="eval-report-scope-bar">
                      <Tag color="blue" style={{ marginInlineEnd: 0 }}>
                        实际基准：{actualBaseline ? policyLabelOf(actualBaseline) : "-"}
                      </Tag>
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        评估范围：{detail.scenario_ids.length} 场景 × {detail.policies.length} 策略
                        · {detail.seeds.length} 个不同种子（共 {detail.progress.total_trials} 试验）
                      </Typography.Text>
                      <Select
                        size="small"
                        aria-label="图表指标"
                        style={{ width: 200 }}
                        value={metricKey}
                        options={[
                          { value: "on_time_completion_rate_pct", label: "准时完成率 (%)" },
                          { value: "energy_per_completed_task_kwh", label: "单任务耗电量 (kWh)" },
                          { value: "mean_tardiness_min", label: "平均逾期时长 (分钟)" },
                        ]}
                        onChange={setMetricKey}
                      />
                    </Space>

                    {detail.status === "completed" && (
                      <ReportDashboard
                        key={detail.job_id}
                        job={detail}
                        rows={pairedRows}
                        baseline={actualBaseline}
                      />
                    )}
                    {groupsData && (
                      <Space wrap size={6} data-testid="eval-group-sample-counts">
                        {(["normal", "peak", "stress", "all"] as const).map((grp) => {
                          const cnt = groupsData[grp]?.scenarios ?? 0;
                          return (
                            <Tag
                              key={grp}
                              color={cnt > 0 ? "default" : "warning"}
                              style={{ marginInlineEnd: 0 }}
                            >
                              {regimeLabelZh(grp)}：{cnt > 0 ? `${cnt} 场景` : "未参与 (n=0)"}
                            </Tag>
                          );
                        })}
                      </Space>
                    )}

                    {onTimeOption && (
                      <div aria-label="负荷分组策略对比图">
                        <EChartPanel
                          option={onTimeOption}
                          height={250}
                          testId="eval-regime-chart"
                        />
                      </div>
                    )}

                    <div data-testid="eval-paired-delta-section">
                      <Typography.Text strong style={{ display: "block", marginBottom: 4 }}>
                        同场景策略差值对比表（实际基准：
                        {actualBaseline ? policyLabelOf(actualBaseline) : "-"} · 含 P90 与样本量 n）
                      </Typography.Text>
                      <Typography.Text
                        type="secondary"
                        style={{ display: "block", fontSize: 11, marginBottom: 6 }}
                      >
                        计算口径：差值 Δ = 候选策略 − 基准策略；准时完成率越高越好（差值单位为百分点
                        pp），逾期 / 耗电量 / 排队越低越好；P90 为 90% 分位差值，n
                        为有效配对场景数。
                      </Typography.Text>
                      <Table
                        rowKey={(r) => `${r.pair}-${r.group}-${r.metric}`}
                        size="small"
                        pagination={{ pageSize: 6, size: "small", showSizeChanger: false }}
                        dataSource={pairedRows}
                        columns={[
                          {
                            title: "策略对比",
                            dataIndex: "pair",
                            width: 220,
                            render: (pair: string) => formatPairLabel(pair),
                          },
                          {
                            title: "分组",
                            dataIndex: "group",
                            width: 72,
                            render: (g: string) => regimeLabelZh(g),
                          },
                          { title: "指标", dataIndex: "label", width: 96 },
                          {
                            title: "均值 Δ",
                            render: (_v, r) => {
                              const deltaUnit = r.unit === "%" ? "pp" : r.unit;
                              const isTie = Math.abs(r.mean) < 1e-9;
                              return (
                                <Space size={4}>
                                  <Tag
                                    color={isTie ? "default" : r.unfavorable ? "error" : "success"}
                                    style={{ marginInlineEnd: 0 }}
                                  >
                                    {isTie ? "持平" : r.unfavorable ? "劣" : "优"}
                                  </Tag>
                                  <span>
                                    {r.mean >= 0 ? "+" : ""}
                                    {r.mean.toFixed(3)} {deltaUnit}
                                  </span>
                                </Space>
                              );
                            },
                          },
                          {
                            title: "P90",
                            render: (_v, r) => `${r.p90 >= 0 ? "+" : ""}${r.p90.toFixed(3)}`,
                          },
                          { title: "样本 n", dataIndex: "n", width: 64 },
                        ]}
                      />
                    </div>

                    <div data-testid="eval-latency-section">
                      <Typography.Text strong style={{ display: "block", marginBottom: 6 }}>
                        单次调度计算用时统计 (ms)
                      </Typography.Text>
                      <Space wrap size={8}>
                        {Object.entries(latencyMs ?? {}).map(([pol, lat]) => (
                          <Tag
                            key={pol}
                            color={lat.p95 !== null && lat.p95 <= 2000 ? "green" : "orange"}
                          >
                            {policyLabelOf(pol)}: P50={lat.p50 ?? "-"}ms · P95={lat.p95 ?? "-"}ms
                            (n={lat.count})
                          </Tag>
                        ))}
                      </Space>
                    </div>

                    {Object.values(
                      (reportObj.paired_delta ?? {}) as Record<
                        string,
                        { unfavorable?: Record<string, unknown[]> }
                      >,
                    ).some((p) => p.unfavorable && Object.keys(p.unfavorable).length > 0) && (
                      <Alert
                        type="warning"
                        showIcon
                        icon={<WarningOutlined />}
                        data-testid="eval-unfavorable-alert"
                        title="部分场景或指标存在劣于基准策略的差值项（系统已如实保留），详见导出报告。"
                      />
                    )}
                  </>
                )}
              </Space>
            )}
          </Card>
        </Col>
      </Row>
    </Space>
  );
}
