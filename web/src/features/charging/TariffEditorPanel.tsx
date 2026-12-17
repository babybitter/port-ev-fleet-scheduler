import { DeleteOutlined, PlusOutlined, ThunderboltOutlined } from "@ant-design/icons";
import {
  Alert,
  Button,
  Card,
  Col,
  InputNumber,
  Row,
  Select,
  Space,
  Table,
  Tag,
  Typography,
} from "antd";
import { useMemo } from "react";

import type { TariffPeriodItem } from "@/shared/api/client";
import { EChartPanel } from "@/shared/components/EChartPanel";

import {
  applyHourlyTariffEdit,
  build24HourTariffGrid,
  formatShiftClock,
  PERIOD_TYPE_META,
  TARIFF_TEMPLATES,
  type TariffPeriodType,
  updateTariffPeriodAt,
} from "./playgroundHelpers";

export interface TariffEditorPanelProps {
  tariff: readonly TariffPeriodItem[];
  shiftLengthMin: number;
  onChangeTariff: (tariff: TariffPeriodItem[], shiftLengthMin?: number) => void;
}

const PERIOD_TYPE_OPTIONS: Array<{ value: TariffPeriodType; label: string }> = [
  { value: "valley", label: "低谷时段 (valley)" },
  { value: "flat", label: "平时时段 (flat)" },
  { value: "peak", label: "高峰时段 (peak)" },
  { value: "sharp", label: "尖峰时段 (sharp)" },
];

const SHIFT_OPTIONS = [
  { value: 480, label: "8 小时班次 (480 分钟)" },
  { value: 1440, label: "24 小时全天 (1440 分钟)" },
];

export function TariffEditorPanel({
  tariff,
  shiftLengthMin,
  onChangeTariff,
}: TariffEditorPanelProps) {
  const hourlyGrid = useMemo(
    () => build24HourTariffGrid(tariff, shiftLengthMin),
    [tariff, shiftLengthMin],
  );

  const stepOption = useMemo(() => {
    const xAxisMax = Math.max(480, shiftLengthMin);
    const activePoints: Array<[number, number]> = [];
    for (let m = 0; m <= xAxisMax; m += 15) {
      const price = tariff.find((p) => m >= p.start_min && m < p.end_min)?.price_per_kwh ?? 0.75;
      activePoints.push([m, Number(price.toFixed(3))]);
    }
    return {
      tooltip: { trigger: "axis" as const },
      grid: { left: 56, right: 28, top: 32, bottom: 32 },
      xAxis: {
        type: "value" as const,
        min: 0,
        max: xAxisMax,
        name: "班次时刻",
        interval: xAxisMax > 480 ? 180 : 60,
        axisLabel: { formatter: (val: number) => formatShiftClock(val) },
      },
      yAxis: { type: "value" as const, name: "元/kWh", min: 0 },
      series: [
        {
          name: "分时电费单价",
          type: "line" as const,
          step: "end" as const,
          symbol: "none",
          lineStyle: { width: 2.5, color: "#1677ff" },
          areaStyle: { color: "rgba(22, 119, 255, 0.14)" },
          data: activePoints,
        },
      ],
    };
  }, [tariff, shiftLengthMin]);

  const handleAddPeriod = () => {
    const nextStart = tariff[tariff.length - 1]?.end_min ?? 0;
    const nextEnd = nextStart < shiftLengthMin ? shiftLengthMin : shiftLengthMin + 60;
    onChangeTariff(
      [
        ...tariff,
        {
          seq: tariff.length,
          start_min: nextStart,
          end_min: nextEnd,
          price_per_kwh: 0.85,
          period_type: "flat",
        },
      ],
      nextEnd > shiftLengthMin ? nextEnd : shiftLengthMin,
    );
  };

  const handleDeletePeriod = (idx: number) => {
    onChangeTariff(tariff.filter((_, i) => i !== idx).map((item, seq) => ({ ...item, seq })));
  };

  const handleApplyTemplate = (templateId: string) => {
    const tmpl = TARIFF_TEMPLATES.find((t) => t.id === templateId);
    if (tmpl) {
      onChangeTariff(
        tmpl.periods.map((p) => ({ ...p })),
        tmpl.shiftLengthMin,
      );
    }
  };

  return (
    <Card
      size="small"
      data-testid="tariff-editor-card"
      title="分时电价设置（峰谷平模板 · 时段明细 · 24 小时逐时表 · 电价阶梯图）"
      extra={
        <Space wrap size={6}>
          <Select
            size="small"
            aria-label="班次电价跨度"
            data-testid="shift-length-select"
            style={{ width: 185 }}
            value={shiftLengthMin === 1440 ? 1440 : 480}
            options={SHIFT_OPTIONS}
            onChange={(val: number) => {
              const tmpl = TARIFF_TEMPLATES[val === 1440 ? 1 : 0]!;
              onChangeTariff(
                tmpl.periods.map((p) => ({ ...p })),
                val,
              );
            }}
          />
          {TARIFF_TEMPLATES.map((tmpl) => (
            <Button
              key={tmpl.id}
              size="small"
              icon={<ThunderboltOutlined />}
              data-testid={`tariff-tpl-${tmpl.id}`}
              onClick={() => handleApplyTemplate(tmpl.id)}
            >
              {tmpl.label}
            </Button>
          ))}
        </Space>
      }
    >
      <Row gutter={[14, 14]}>
        <Col xs={24} lg={12}>
          <Space orientation="vertical" size={10} style={{ width: "100%" }}>
            <Space style={{ justifyContent: "space-between", width: "100%" }}>
              <Typography.Text strong>时段明细 ({tariff.length} 段)</Typography.Text>
              <Button
                size="small"
                icon={<PlusOutlined />}
                data-testid="add-tariff-period-btn"
                onClick={handleAddPeriod}
              >
                新增时段
              </Button>
            </Space>
            <Table<TariffPeriodItem & { _key: string }>
              rowKey="_key"
              size="small"
              pagination={false}
              scroll={{ x: 520 }}
              dataSource={tariff.map((t, idx) => ({ ...t, _key: `tp-${idx}` }))}
              columns={[
                {
                  title: "时间段",
                  width: 104,
                  render: (_v, r) => (
                    <Typography.Text code>
                      {formatShiftClock(r.start_min)}–{formatShiftClock(r.end_min)}
                    </Typography.Text>
                  ),
                },
                {
                  title: "起 (分钟)",
                  width: 92,
                  render: (_v, r, idx) => (
                    <InputNumber
                      size="small"
                      aria-label={`电价起-${idx}`}
                      style={{ width: 72 }}
                      value={r.start_min}
                      onChange={(val) =>
                        onChangeTariff(
                          updateTariffPeriodAt(tariff, idx, { start_min: Number(val ?? 0) }),
                        )
                      }
                    />
                  ),
                },
                {
                  title: "止 (分钟)",
                  width: 92,
                  render: (_v, r, idx) => (
                    <InputNumber
                      size="small"
                      aria-label={`电价止-${idx}`}
                      style={{ width: 72 }}
                      value={r.end_min}
                      onChange={(val) =>
                        onChangeTariff(
                          updateTariffPeriodAt(tariff, idx, { end_min: Number(val ?? 480) }),
                        )
                      }
                    />
                  ),
                },
                {
                  title: "时段类型",
                  width: 148,
                  render: (_v, r, idx) => (
                    <Select
                      size="small"
                      aria-label={`电价类型-${idx}`}
                      style={{ width: 132 }}
                      value={r.period_type}
                      options={PERIOD_TYPE_OPTIONS}
                      onChange={(val: TariffPeriodType) =>
                        onChangeTariff(updateTariffPeriodAt(tariff, idx, { period_type: val }))
                      }
                    />
                  ),
                },
                {
                  title: "单价 (元/kWh)",
                  width: 102,
                  render: (_v, r, idx) => (
                    <InputNumber
                      size="small"
                      aria-label={`电价单价-${idx}`}
                      style={{ width: 78 }}
                      step={0.05}
                      value={r.price_per_kwh}
                      onChange={(val) =>
                        onChangeTariff(
                          updateTariffPeriodAt(tariff, idx, { price_per_kwh: Number(val ?? 0.75) }),
                        )
                      }
                    />
                  ),
                },
                {
                  title: "操作",
                  width: 52,
                  render: (_v, _r, idx) => (
                    <Button
                      size="small"
                      danger
                      type="text"
                      icon={<DeleteOutlined />}
                      aria-label={`删时段-${idx}`}
                      onClick={() => handleDeletePeriod(idx)}
                    />
                  ),
                },
              ]}
            />

            <Typography.Text strong>
              24 小时逐时电价表（修改时段类型或单价后即时同步上方明细）
            </Typography.Text>
            <Table
              rowKey="hour"
              size="small"
              data-testid="hourly-tariff-table"
              scroll={{ x: "max-content" }}
              pagination={{ pageSize: 6, size: "small", showSizeChanger: false }}
              dataSource={hourlyGrid}
              columns={[
                {
                  title: "时段",
                  dataIndex: "label",
                  width: 112,
                  render: (label: string, r) => (
                    <Space size={4}>
                      <Typography.Text code>{label}</Typography.Text>
                      {!r.inShift && <Tag>班外</Tag>}
                    </Space>
                  ),
                },
                {
                  title: "峰谷",
                  width: 92,
                  render: (_v, r) => (
                    <Select
                      size="small"
                      aria-label={`24h类型-${r.hour}`}
                      style={{ width: 84 }}
                      value={r.periodType}
                      options={PERIOD_TYPE_OPTIONS}
                      onChange={(val: TariffPeriodType) => {
                        const next = applyHourlyTariffEdit(tariff, shiftLengthMin, r.hour, {
                          period_type: val,
                        });
                        onChangeTariff(next.tariff, next.shiftLengthMin);
                      }}
                    />
                  ),
                },
                {
                  title: "单价 (元/kWh)",
                  render: (_v, r) => (
                    <InputNumber
                      size="small"
                      aria-label={`24h电价-${r.hour}`}
                      step={0.05}
                      style={{ width: 82 }}
                      value={r.pricePerKwh}
                      onChange={(val) => {
                        const next = applyHourlyTariffEdit(tariff, shiftLengthMin, r.hour, {
                          price_per_kwh: Number(val ?? 0.75),
                        });
                        onChangeTariff(next.tariff, next.shiftLengthMin);
                      }}
                    />
                  ),
                },
              ]}
            />
          </Space>
        </Col>

        <Col xs={24} lg={12}>
          <Space orientation="vertical" size={10} style={{ width: "100%" }}>
            <Space wrap>
              {(["valley", "flat", "peak", "sharp"] as const).map((type) => (
                <Tag key={type} color={PERIOD_TYPE_META[type].color}>
                  {PERIOD_TYPE_META[type].label} {PERIOD_TYPE_META[type].defaultPrice} 元/kWh
                </Tag>
              ))}
            </Space>
            <div aria-label="分时电价阶梯图">
              <EChartPanel option={stepOption} height={340} testId="tariff-step-chart" />
            </div>
            {tariff.length === 0 && (
              <Alert
                type="info"
                showIcon
                title="当前未配置分时电价时段，在线试算将按默认平价估算；保存版本前可点击上方峰谷平模板一键填充。"
              />
            )}
          </Space>
        </Col>
      </Row>
    </Card>
  );
}
