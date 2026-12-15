import {
  CameraOutlined,
  FastForwardOutlined,
  PlusOutlined,
  RedoOutlined,
  ReloadOutlined,
  StepForwardOutlined,
  StopOutlined,
} from "@ant-design/icons";
import { Button, Card, Input, InputNumber, Select, Space, Tag, Typography } from "antd";
import { useState } from "react";

import { POLICY_LABELS } from "@/features/kpi";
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
          <Typography.Text strong>新建仿真运行：</Typography.Text>
          <Select
            aria-label="场景选择"
            data-testid="scenario-select"
            size="small"
            showSearch
            style={{ width: 210 }}
            value={scenarioId}
            onChange={setScenarioId}
            options={scenarios.map((s) => ({
              value: s.scenario_id,
              label: `${s.scenario_id} · ${s.load_regime} (${s.task_count}任务)`,
            }))}
          />
          <Select
            aria-label="调度策略选择"
            data-testid="policy-select"
            size="small"
            style={{ width: 170 }}
            value={policy}
            onChange={setPolicy}
            options={availablePolicies.map((name) => ({
              value: name,
              label: POLICY_LABELS[name] ?? name,
            }))}
          />
          <Input
            aria-label="配置版本"
            size="small"
            style={{ width: 145 }}
            placeholder="配置版本(可选)"
            value={configVersionId}
            onChange={(e) => setConfigVersionId(e.target.value)}
          />
          <InputNumber
            aria-label="随机种子"
            size="small"
            min={0}
            style={{ width: 92 }}
            value={seed}
            onChange={(val) => setSeed(typeof val === "number" ? val : 42)}
          />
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
            创建运行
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
          <Space wrap size={8} align="center">
            <Typography.Text strong>当前运行：</Typography.Text>
            <Select
              aria-label="切换运行"
              data-testid="console-run-select"
              size="small"
              showSearch
              style={{ minWidth: 320 }}
              placeholder="选择历史或运行中实例"
              value={selectedRunId ?? undefined}
              onChange={onSelectRun}
              options={runs.map((r) => ({
                value: r.run_id,
                label: `${r.run_id} · ${r.scenario_id} · ${r.policy} (${r.sim_time_min.toFixed(0)}/${r.shift_length_min.toFixed(0)}m)`,
              }))}
            />
            <Button
              size="small"
              icon={<ReloadOutlined />}
              aria-label="刷新控制台"
              onClick={onRefresh}
            />
            {selectedRun && (
              <>
                <Tag color={STATUS_COLOR[selectedRun.status] ?? "default"}>
                  {selectedRun.status}
                </Tag>
                <Tag>rev {selectedRun.revision}</Tag>
                <Tag>
                  进度 {selectedRun.sim_time_min.toFixed(1)} /{" "}
                  {selectedRun.shift_length_min.toFixed(0)}m
                </Tag>
                {selectedRun.job && (
                  <Tag color={selectedRun.job.status === "failed" ? "red" : "cyan"}>
                    作业 {selectedRun.job.op}: {selectedRun.job.status}
                  </Tag>
                )}
              </>
            )}
          </Space>

          <Space wrap size={6}>
            <Button
              size="small"
              icon={<StepForwardOutlined />}
              disabled={!selectedRunId || isEnded || busy}
              onClick={onStep}
            >
              单步决策
            </Button>
            <Button
              size="small"
              icon={<FastForwardOutlined />}
              disabled={!selectedRunId || isEnded || busy}
              onClick={onAdvanceSlice}
            >
              推进 +60m
            </Button>
            <Button
              size="small"
              type="primary"
              ghost
              icon={<FastForwardOutlined />}
              disabled={!selectedRunId || isEnded || busy}
              data-testid="advance-full-btn"
              onClick={onAdvanceFull}
            >
              运行整班
            </Button>
            <Button
              size="small"
              icon={<CameraOutlined />}
              disabled={!selectedRunId || isEnded || busy}
              onClick={onSnapshot}
            >
              生成快照
            </Button>
            <Button
              size="small"
              danger
              icon={<StopOutlined />}
              disabled={!selectedRunId || isEnded || busy}
              onClick={onCancel}
            >
              取消运行
            </Button>
            {failedJobId && (
              <Button
                size="small"
                type="primary"
                danger
                icon={<RedoOutlined />}
                disabled={busy}
                onClick={() => onRetryJob(failedJobId)}
              >
                重试失败作业
              </Button>
            )}
          </Space>
        </div>
      </div>
    </Card>
  );
}
