import {
  CameraOutlined,
  FastForwardOutlined,
  PlusOutlined,
  RedoOutlined,
  ReloadOutlined,
  StepForwardOutlined,
  StopOutlined,
} from "@ant-design/icons";
import { Button, Card, Input, InputNumber, Select, Space, Tag, Tooltip, Typography } from "antd";
import { useState } from "react";

import {
  JOB_OP_LABEL,
  JOB_STATUS_LABEL,
  loadRegimeLabel,
  POLICY_LABEL_MAP,
  RUN_STATUS_LABEL,
} from "@/shared/labels";
import type { Capabilities, Run, ScenarioSummary } from "@/shared/api/client";

export interface RunControlBarProps {
  scenarios: readonly ScenarioSummary[];
  capabilities: Capabilities | null;
  runs: readonly Run[];
  selectedRunId: string | null;
  selectedRun: Run | null;
  busy: boolean;
  onSelectRun: (runId: string) => void;
  onRefresh: () => void;
  onCreateRun: (params: {
    scenario_id: string;
    policy: "fcfs_baseline" | "rolling_heuristic" | "joint_rolling" | "cpsat_rolling" | "rl_policy";
    seed: number;
    config_version_id: string | null;
  }) => void;
  onStep: () => void;
  onAdvanceSlice: () => void;
  onAdvanceFull: () => void;
  onSnapshot: () => void;
  onCancel: () => void;
  onRetryJob: (jobId: string) => void;
}

const DEFAULT_POLICIES: Array<
  "fcfs_baseline" | "rolling_heuristic" | "joint_rolling" | "cpsat_rolling" | "rl_policy"
> = ["fcfs_baseline", "rolling_heuristic", "joint_rolling", "cpsat_rolling", "rl_policy"];

const STATUS_COLOR: Record<string, string> = {
  created: "default",
  running: "processing",
  paused: "warning",
  finished: "success",
  cancelled: "default",
  failed: "error",
};

export function RunControlBar({
  scenarios,
  capabilities,
  runs,
  selectedRunId,
  selectedRun,
  busy,
  onSelectRun,
  onRefresh,
  onCreateRun,
  onStep,
  onAdvanceSlice,
  onAdvanceFull,
  onSnapshot,
  onCancel,
  onRetryJob,
}: RunControlBarProps) {
  const [scenarioId, setScenarioId] = useState("S001");
  const [policy, setPolicy] = useState<
    "fcfs_baseline" | "rolling_heuristic" | "joint_rolling" | "cpsat_rolling" | "rl_policy"
  >("rolling_heuristic");
  const [seed, setSeed] = useState<number>(42);
  const [configVersionId, setConfigVersionId] = useState<string>("");

  const availablePolicies = capabilities?.policies.length
    ? capabilities.policies.map((p) => p.name)
    : DEFAULT_POLICIES;

  const isEnded =
    selectedRun !== null && ["finished", "cancelled", "failed"].includes(selectedRun.status);
  const failedJobId = selectedRun?.job?.status === "failed" ? selectedRun.job.job_id : null;

  return (
    <Card size="small" data-testid="run-control-bar">
      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        <Space wrap size={8} align="center">
          <Typography.Text strong>新建模拟运行：</Typography.Text>
          <Select
            aria-label="场景选择"
            data-testid="scenario-select"
            size="small"
            showSearch
            style={{ flex: "1 1 180px", maxWidth: 230, minWidth: 0 }}
            value={scenarioId}
            onChange={setScenarioId}
            options={scenarios.map((s) => ({
              value: s.scenario_id,
              label: `${s.scenario_id} · ${loadRegimeLabel(s.load_regime)} (${s.task_count} 项任务)`,
            }))}
          />
          <Select
            aria-label="调度策略选择"
            data-testid="policy-select"
            size="small"
            style={{ width: 215 }}
            value={policy}
            onChange={setPolicy}
            options={availablePolicies.map((name) => ({
              value: name,
              label: POLICY_LABEL_MAP[name] ?? name,
            }))}
          />
          <Tooltip title="选填：在「充电配置」保存版本后，可在此填入版本号以应用自定义充电桩与电价">
            <Input
              aria-label="配置版本"
              size="small"
              style={{ width: 155 }}
              placeholder="配置版本号（选填）"
              value={configVersionId}
              onChange={(e) => setConfigVersionId(e.target.value)}
            />
          </Tooltip>
          <Tooltip title="随机种子（相同数值可复现一致的模拟结果，便于对比策略）">
            <InputNumber
              aria-label="随机种子"
              size="small"
              min={0}
              style={{ width: 92 }}
              value={seed}
              onChange={(val) => setSeed(typeof val === "number" ? val : 42)}
            />
          </Tooltip>
          <Button
            type="primary"
            size="small"
            icon={<PlusOutlined />}
            loading={busy}
            data-testid="create-run-btn"
            onClick={() =>
              onCreateRun({
                scenario_id: scenarioId,
                policy,
                seed,
                config_version_id: configVersionId.trim() ? configVersionId.trim() : null,
              })
            }
          >
            创建模拟运行
          </Button>
        </Space>

        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 8,
          }}
        >
          <Space wrap size={8} align="center" style={{ width: "100%" }}>
            <Typography.Text strong>当前运行：</Typography.Text>
            <Select
              aria-label="切换运行"
              data-testid="console-run-select"
              size="small"
              showSearch
              style={{ width: "min(380px, 100%)", minWidth: 0 }}
              placeholder="选择已有或进行中的模拟运行"
              value={selectedRunId ?? undefined}
              onChange={onSelectRun}
              options={runs.map((r) => ({
                value: r.run_id,
                label: `${r.run_id} · ${r.scenario_id} · ${POLICY_LABEL_MAP[r.policy] ?? r.policy} (${r.sim_time_min.toFixed(0)}/${r.shift_length_min.toFixed(0)} 分钟)`,
              }))}
            />
            <Tooltip title="刷新当前运行数据">
              <Button
                size="small"
                icon={<ReloadOutlined />}
                aria-label="刷新控制台"
                onClick={onRefresh}
              />
            </Tooltip>
            {selectedRun ? (
              <>
                <Tag color={STATUS_COLOR[selectedRun.status] ?? "default"}>
                  {RUN_STATUS_LABEL[selectedRun.status] ?? selectedRun.status}
                </Tag>
                <Tooltip title="每次调度或变更后状态版本号自动递增，用于防止并发覆盖">
                  <Tag>状态版本 v{selectedRun.revision}</Tag>
                </Tooltip>
                <Tag>
                  班次进度 {selectedRun.sim_time_min.toFixed(1)} /{" "}
                  {selectedRun.shift_length_min.toFixed(0)} 分钟
                </Tag>
                {selectedRun.job && (
                  <Tag color={selectedRun.job.status === "failed" ? "red" : "cyan"}>
                    后台任务（{JOB_OP_LABEL[selectedRun.job.op] ?? selectedRun.job.op}）：
                    {JOB_STATUS_LABEL[selectedRun.job.status] ?? selectedRun.job.status}
                  </Tag>
                )}
              </>
            ) : (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                尚未选中模拟运行，请从左侧选择已有运行，或点击上方「创建模拟运行」。
              </Typography.Text>
            )}
          </Space>

          <Space wrap size={6}>
            <Tooltip title="推进到下一个调度决策点，观察系统如何派单与安排充电">
              <Button
                size="small"
                icon={<StepForwardOutlined />}
                disabled={!selectedRunId || isEnded || busy}
                onClick={onStep}
              >
                推进下一步
              </Button>
            </Tooltip>
            <Tooltip title="向后连续模拟 60 分钟的作业与充电过程">
              <Button
                size="small"
                icon={<FastForwardOutlined />}
                disabled={!selectedRunId || isEnded || busy}
                onClick={onAdvanceSlice}
              >
                推进 60 分钟
              </Button>
            </Tooltip>
            <Tooltip title="一次运行至当前班次结束，生成完整的调度统计结果">
              <Button
                size="small"
                type="primary"
                ghost
                icon={<FastForwardOutlined />}
                disabled={!selectedRunId || isEnded || busy}
                data-testid="advance-full-btn"
                onClick={onAdvanceFull}
              >
                运行完整班次
              </Button>
            </Tooltip>
            <Tooltip title="保存当前模拟进度，用于后续回放或异常恢复">
              <Button
                size="small"
                icon={<CameraOutlined />}
                disabled={!selectedRunId || isEnded || busy}
                onClick={onSnapshot}
              >
                保存进度快照
              </Button>
            </Tooltip>
            <Tooltip title="提前终止当前模拟运行（终止后不可继续推进）">
              <Button
                size="small"
                danger
                icon={<StopOutlined />}
                disabled={!selectedRunId || isEnded || busy}
                onClick={onCancel}
              >
                取消运行
              </Button>
            </Tooltip>
            {failedJobId && (
              <Button
                size="small"
                type="primary"
                danger
                icon={<RedoOutlined />}
                disabled={busy}
                onClick={() => onRetryJob(failedJobId)}
              >
                重试失败任务
              </Button>
            )}
          </Space>
        </div>
      </div>
    </Card>
  );
}
