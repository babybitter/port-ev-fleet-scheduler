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

  return (
    <Card
      size="small"
      data-testid="baseline-comparison-card"
      title={
        <Space wrap>
          <span>基线对比与负荷分组指标</span>
          <Tag color="geekblue">
            {LOAD_REGIME_LABELS[kpi.summary.load_regime] ?? kpi.summary.load_regime}
          </Tag>
          <Tag color="blue">{POLICY_LABELS[kpi.summary.policy] ?? kpi.summary.policy}</Tag>
        </Space>
      }
    >
      <div style={{ display: "grid", gridTemplateColumns: "minmax(260px, 1fr) 1.4fr", gap: 14 }}>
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
