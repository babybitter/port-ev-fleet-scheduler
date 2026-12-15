import { SlidersOutlined } from "@ant-design/icons";
import { Button, Card, Col, Row, Slider, Space, Tag, Typography } from "antd";

import type { ObjectiveWeightsItem } from "@/shared/api/client";

import { WEIGHT_FIELDS, WEIGHT_PRESETS } from "./playgroundHelpers";

export interface WeightsPresetPanelProps {
  weights: ObjectiveWeightsItem;
  onChangeWeights: (weights: ObjectiveWeightsItem) => void;
}

export function WeightsPresetPanel({ weights, onChangeWeights }: WeightsPresetPanelProps) {
  const totalWeight = Object.values(weights).reduce((acc, v) => acc + v, 0);

  return (
    <Card
      size="small"
      data-testid="weights-preset-card"
      title="调度目标权重与预设（充电试算与不可变配置版本共用）"
      extra={
        <Space wrap size={6}>
          {WEIGHT_PRESETS.map((preset) => (
            <Button
              key={preset.id}
              size="small"
              icon={<SlidersOutlined />}
              data-testid={`weight-preset-${preset.id}`}
              onClick={() => onChangeWeights({ ...preset.weights })}
            >
              {preset.label}
            </Button>
          ))}
        </Space>
      }
    >
      <Row gutter={[16, 12]}>
        {WEIGHT_FIELDS.map((field) => {
          const val = weights[field.key] ?? 0;
          const share = totalWeight > 0 ? Math.round((val / totalWeight) * 100) : 0;
          return (
            <Col xs={24} sm={12} lg={6} key={field.key}>
              <div
                style={{
                  border: "1px solid #f0f0f0",
                  borderRadius: 6,
                  padding: "8px 10px",
                  background: "#fafafa",
                }}
              >
                <Space style={{ justifyContent: "space-between", width: "100%", marginBottom: 4 }}>
                  <Space size={4}>
                    <Typography.Text strong style={{ fontSize: 12 }}>
                      {field.label}
                    </Typography.Text>
                    {field.chargingRelevant && (
                      <Tag color="blue" style={{ marginInlineEnd: 0, fontSize: 10 }}>
                        充电
                      </Tag>
                    )}
                  </Space>
                  <Typography.Text code>{val.toFixed(1)}</Typography.Text>
                </Space>
                <Slider
                  aria-label={`权重-${field.key}`}
                  min={field.min}
                  max={field.max}
                  step={field.step}
                  value={val}
                  onChange={(nextVal: number) =>
                    onChangeWeights({ ...weights, [field.key]: nextVal })
                  }
                />
                <Typography.Text type="secondary" style={{ fontSize: 11 }}>
                  占总权重 {share}%
                </Typography.Text>
              </div>
            </Col>
          );
        })}
      </Row>
    </Card>
  );
}
