import { Card, Descriptions, Space, Tag, Typography } from "antd";
import { useMemo } from "react";

import type { RunKpiResponse } from "@/shared/api/client";
import { EChartPanel } from "@/shared/components/EChartPanel";

import { buildBaselineChartOption, LOAD_REGIME_LABELS, POLICY_LABELS } from "./kpiTrace";

export interface BaselineComparisonPanelProps {
  kpi: RunKpiResponse;
}

export function BaselineComparisonPanel({ kpi }: BaselineComparisonPanelProps) {
  const chartOption = useMemo(
    () => buildBaselineChartOption(kpi.summary, kpi.baseline),
    [kpi.summary, kpi.baseline],
  );
  const b = kpi.baseline;
  const s = kpi.summary;

  return (
    <Card
      size="small"
      data-testid="baseline-comparison-card"
      title={
        <Space wrap>
          <span>基线对比与负荷分组指标</span>
          <Tag color="geekblue">{LOAD_REGIME_LABELS[s.load_regime] ?? s.load_regime}</Tag>
          <Tag color="blue">{POLICY_LABELS[s.policy] ?? s.policy}</Tag>
          {b && <Tag color="default">参考基线：{POLICY_LABELS[b.policy] ?? b.policy}</Tag>}
        </Space>
      }
    >
      <Typography.Text
        type="secondary"
        data-testid="baseline-scale-legend"
        style={{ display: "block", fontSize: 11, marginBottom: 10 }}
      >
        比较口径：百分率（%）、时长（min）与单任务能耗（kWh）按独立纵轴分图展示，避免跨量纲误读；
        准时/完成率越高越优（差值以百分点 pp 计，分母 {s.task_count}{" "}
        项任务），逾期/排队/能耗越低越优 （充电排队均时分母 {s.charging_sessions}{" "}
        次会话，单任务能耗分母 {s.completed_tasks} 项已完成任务）。
      </Typography.Text>
      <div className="baseline-compare-grid">
        <Descriptions size="small" bordered column={1}>
          <Descriptions.Item label="准时完成率">
            <Typography.Text strong>
              {kpi.summary.on_time_completion_rate_pct.toFixed(1)}%
            </Typography.Text>
            {b && (
              <Typography.Text type="secondary">
                {" "}
                （基线 {b.on_time_completion_rate_pct.toFixed(1)}%）
              </Typography.Text>
            )}
          </Descriptions.Item>
          <Descriptions.Item label="平均逾期时长">
            {kpi.summary.mean_tardiness_min.toFixed(2)}m
            {b && (
              <Typography.Text type="secondary">
                {" "}
                （基线 {b.mean_tardiness_min.toFixed(2)}m）
              </Typography.Text>
            )}
          </Descriptions.Item>
          <Descriptions.Item label="单任务能耗">
            {kpi.summary.energy_per_completed_task_kwh.toFixed(3)} kWh
            {b && (
              <Typography.Text type="secondary">
                {" "}
                （基线 {b.energy_per_completed_task_kwh.toFixed(3)} kWh）
              </Typography.Text>
            )}
          </Descriptions.Item>
          <Descriptions.Item label="总充电排队 / 电费">
            {kpi.summary.total_charge_queue_min.toFixed(1)}m / ¥{kpi.summary.energy_cost.toFixed(1)}
          </Descriptions.Item>
          <Descriptions.Item label="车辆利用率 / 峰值功率">
            {kpi.summary.vehicle_utilization_pct.toFixed(1)}% /{" "}
            {kpi.summary.peak_charge_power_kw.toFixed(0)} kW
          </Descriptions.Item>
        </Descriptions>
        <EChartPanel option={chartOption} height={220} testId="baseline-comparison-chart" />
      </div>
    </Card>
  );
}
