// Ported and adapted from port-logic (优秀开源项目/port-logic/frontend/src/KpiStrip.tsx), Apache-2.0.
// Clickable KPI cards linking each operational metric to underlying simulation event sequences.

import { Button, Card, Col, Empty, Row, Space, Table, Tag, Tooltip, Typography } from "antd";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router";

import type { KpiEventRef, RunKpiResponse } from "@/shared/api/client";
import { eventInfo, type EventType } from "@/shared/api/generated/event-catalog";

import { buildKpiCards } from "./kpiTrace";

export interface KpiStripProps {
  kpi: RunKpiResponse | null;
  unselected?: boolean;
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
  onJumpToEvent?: (seq: number, tMin: number) => void;
}

export function KpiStrip({
  kpi,
  unselected = false,
  loading = false,
  error = null,
  onRetry,
  onJumpToEvent,
}: KpiStripProps) {
  const navigate = useNavigate();
  const [selectedKey, setSelectedKey] = useState<string | null>(null);

  const cards = useMemo(() => (kpi ? buildKpiCards(kpi) : []), [kpi]);
  const activeCard = useMemo(
    () => cards.find((c) => c.key === selectedKey) ?? null,
    [cards, selectedKey],
  );

  if (unselected) {
    return (
      <Card size="small" data-testid="kpi-strip-empty">
        <Typography.Text type="secondary">
          尚未选择运行 · 请选择已有运行或创建新班次，查看实际指标。
        </Typography.Text>
      </Card>
    );
  }

  if (error && !kpi) {
    return (
      <Card size="small" data-testid="kpi-strip-error">
        <Space wrap align="center" style={{ justifyContent: "space-between", width: "100%" }}>
          <Typography.Text type="danger">运行指标读取失败：{error}</Typography.Text>
          {onRetry && (
            <Button size="small" onClick={onRetry}>
              重试
            </Button>
          )}
        </Space>
      </Card>
    );
  }

  if (!kpi) {
    return (
      <Card size="small" loading={loading} data-testid="kpi-strip-empty">
        <Typography.Text type="secondary">
          {loading
            ? "正在加载核心调度指标与事件记录，请稍候…"
            : "请先选择已有模拟运行，或点击上方「创建模拟运行」查看核心调度指标。"}
        </Typography.Text>
      </Card>
    );
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }} data-testid="kpi-strip">
      <Row gutter={[10, 10]}>
        {cards.map((card) => {
          const isSelected = selectedKey === card.key;
          return (
            <Col key={card.key} xs={12} sm={8} lg={4}>
              <Card
                size="small"
                hoverable
                className="kpi-focusable-card"
                role="button"
                tabIndex={0}
                aria-expanded={isSelected}
                aria-label={`${card.label}：${card.valueText}（${card.subtitle}）`}
                data-testid={`kpi-card-${card.key}`}
                onClick={() => setSelectedKey(isSelected ? null : card.key)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    setSelectedKey(isSelected ? null : card.key);
                  }
                }}
                style={{
                  borderColor: isSelected ? card.statusColor : undefined,
                  borderWidth: isSelected ? 2 : 1,
                  height: "100%",
                  cursor: "pointer",
                }}
                styles={{ body: { padding: "10px 12px" } }}
              >
                <div
                  style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}
                >
                  <Tooltip title={card.tooltip}>
                    <Typography.Text
                      type="secondary"
                      style={{ fontSize: 12, textDecoration: "underline dotted #94A3B8" }}
                    >
                      {card.label}
                    </Typography.Text>
                  </Tooltip>
                  <Tag style={{ margin: 0, fontSize: 10 }}>{card.refs.length} 条事件</Tag>
                </div>
                <div
                  style={{
                    fontSize: 20,
                    fontWeight: 700,
                    color: card.statusColor,
                    margin: "4px 0 2px",
                  }}
                >
                  {card.valueText}
                </div>
                <Typography.Text style={{ fontSize: 11, display: "block" }}>
                  {card.subtitle}
                </Typography.Text>
                {card.baselineDelta && (
                  <Typography.Text type="secondary" style={{ fontSize: 11, display: "block" }}>
                    对比基线：{card.baselineDelta}
                  </Typography.Text>
                )}
              </Card>
            </Col>
          );
        })}
      </Row>

      {activeCard && (
        <Card
          size="small"
          data-testid="kpi-trace-panel"
          title={
            <Space>
              <Typography.Text strong>
                指标事件追溯：{activeCard.label}（关联 {activeCard.refs.length} 条事件）
              </Typography.Text>
              <Tag color={kpi.source === "database" ? "blue" : "cyan"}>
                {kpi.source === "database" ? "班次汇总结果" : "实时动态统计"}
              </Tag>
            </Space>
          }
          extra={
            <Space size={6}>
              <Button
                size="small"
                type="link"
                onClick={() => void navigate(`/replay?run_id=${encodeURIComponent(kpi.run_id)}`)}
              >
                前往回放台查看
              </Button>
              <Button size="small" onClick={() => setSelectedKey(null)}>
                收起溯源
              </Button>
            </Space>
          }
        >
          {activeCard.refs.length === 0 ? (
            <Empty
              description="当前时刻该指标暂无关联事件记录"
              image={Empty.PRESENTED_IMAGE_SIMPLE}
            />
          ) : (
            <Table<KpiEventRef>
              rowKey={(r) => `${r.seq}-${r.type}`}
              size="small"
              pagination={{ pageSize: 6, showSizeChanger: false }}
              dataSource={[...activeCard.refs]}
              columns={[
                {
                  title: "事件序号",
                  dataIndex: "seq",
                  width: 84,
                  render: (seq: number) => <Typography.Text code>#{seq}</Typography.Text>,
                },
                {
                  title: "发生时刻",
                  dataIndex: "t",
                  width: 90,
                  render: (t: number, row) => (
                    <Button
                      size="small"
                      type="link"
                      onClick={() => {
                        if (onJumpToEvent) {
                          onJumpToEvent(row.seq, t);
                        } else {
                          void navigate(`/replay?run_id=${encodeURIComponent(kpi.run_id)}`);
                        }
                      }}
                    >
                      {t.toFixed(1)}m
                    </Button>
                  ),
                },
                {
                  title: "事件类型",
                  dataIndex: "type",
                  width: 205,
                  render: (type: string) => {
                    const info = eventInfo(type as EventType);
                    return (
                      <Space size={4} wrap>
                        <Tag style={{ marginInlineEnd: 0 }}>{info ? info.label : type}</Tag>
                        <Typography.Text type="secondary" style={{ fontSize: 11 }}>
                          {type}
                        </Typography.Text>
                      </Space>
                    );
                  },
                },
                { title: "涉及对象", dataIndex: "entity", width: 100 },
                { title: "事件说明", dataIndex: "detail" },
              ]}
            />
          )}
        </Card>
      )}
    </div>
  );
}
