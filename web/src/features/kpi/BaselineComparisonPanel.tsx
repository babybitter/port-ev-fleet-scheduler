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
          <span>与基础方案对比分析</span>
          <Tag color="geekblue">{LOAD_REGIME_LABELS[s.load_regime] ?? s.load_regime}</Tag>
          <Tag color="blue">{POLICY_LABELS[s.policy] ?? s.policy}</Tag>
          {b && <Tag color="default">对比基准：{POLICY_LABELS[b.policy] ?? b.policy}</Tag>}
        </Space>
      }
    >
      <Typography.Text
        type="secondary"
        data-testid="baseline-scale-legend"
        style={{ display: "block", fontSize: 11, marginBottom: 10 }}
      >
        统计口径：百分率（%）、时长（分钟）与单任务耗电量（kWh，即度）按独立纵轴分图展示，避免跨单位误读；
        准时完成率与任务完成率越高越好（差值以百分点 pp 计，分母 {s.task_count}{" "}
        项任务），平均逾期、充电排队与单任务耗电量越低越好（充电排队均时分母 {s.charging_sessions}{" "}
        次充电，单任务耗电分母 {s.completed_tasks}{" "}
        项已完成任务，车辆利用率按班次有效作业时间占比核算）。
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
                （基础方案 {b.on_time_completion_rate_pct.toFixed(1)}%）
              </Typography.Text>
            )}
          </Descriptions.Item>
          <Descriptions.Item label="平均逾期时长">
            {kpi.summary.mean_tardiness_min.toFixed(2)} 分钟
            {b && (
              <Typography.Text type="secondary">
                {" "}
                （基础方案 {b.mean_tardiness_min.toFixed(2)} 分钟）
              </Typography.Text>
            )}
          </Descriptions.Item>
          <Descriptions.Item label="单任务耗电量">
            {kpi.summary.energy_per_completed_task_kwh.toFixed(3)} kWh
            {b && (
              <Typography.Text type="secondary">
                {" "}
                （基础方案 {b.energy_per_completed_task_kwh.toFixed(3)} kWh）
              </Typography.Text>
            )}
          </Descriptions.Item>
          <Descriptions.Item label="累计排队 / 总电费">
            {kpi.summary.total_charge_queue_min.toFixed(1)} 分钟 / ¥
            {kpi.summary.energy_cost.toFixed(1)}
          </Descriptions.Item>
          <Descriptions.Item label="车辆利用率 / 最高充电功率">
            {kpi.summary.vehicle_utilization_pct.toFixed(1)}% /{" "}
            {kpi.summary.peak_charge_power_kw.toFixed(0)} kW
          </Descriptions.Item>
        </Descriptions>
        <EChartPanel option={chartOption} height={220} testId="baseline-comparison-chart" />
      </div>
    </Card>
  );
}
