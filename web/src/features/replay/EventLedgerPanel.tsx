// Ported and adapted from port-logic (优秀开源项目/port-logic/frontend/src/Evidence.tsx), Apache-2.0.
// Filterable simulation event ledger with one-click seek to event time and entity inspection.

import { Button, Card, Checkbox, Input, Select, Space, Table, Tag, Typography } from "antd";
import type { ColumnsType } from "antd/es/table";
import { useMemo, useState } from "react";

import type { SimEvent } from "@/shared/api/generated/sim-event.v1";

import { filterReplayEvents } from "./replayData";

const EVENT_FAMILY_OPTIONS = [
  { value: "all", label: "全部事件" },
  { value: "task.", label: "任务 (task.*)" },
  { value: "vehicle.", label: "车辆 (vehicle.*)" },
  { value: "charge.", label: "充电 (charge.*)" },
  { value: "quality.", label: "数据质量 (quality.*)" },
  { value: "disturbance.", label: "扰动 (disturbance.*)" },
  { value: "plan.", label: "调度计划 (plan.*)" },
  { value: "run.", label: "运行控制 (run.*)" },
];

export interface EventLedgerPanelProps {
  events: readonly SimEvent[];
  simTimeMin: number;
  onSeek: (tMin: number) => void;
  onInspectEntity: (entityId: string) => void;
}

function summarizePayload(ev: SimEvent): string {
  const p = ev.payload as unknown as Record<string, unknown>;
  switch (ev.type) {
    case "task.released":
      return `${String(p.origin_node)} → ${String(p.destination_node)} (P${String(p.priority)}, 截止 ${String(p.deadline_min)}m)`;
    case "task.assigned":
      return `指派给 ${String(p.vehicle_id)} (计划 v${String(p.plan_version)})`;
    case "task.completed":
      return `完成 · 逾期 ${Number(p.tardiness_min ?? 0).toFixed(1)}m · 能耗 ${Number(p.energy_kwh ?? 0).toFixed(2)} kWh`;
    case "vehicle.departed":
      return `${String(p.from_node)} → ${String(p.to_node)} (${String(p.purpose)}, SOC ${Number(p.soc_pct ?? 0).toFixed(1)}%)`;
    case "vehicle.arrived":
      return `抵达 ${String(p.node_id)} (SOC ${Number(p.soc_pct ?? 0).toFixed(1)}%)`;
    case "charge.started":
      return `在 ${String(p.charger_id)} 开始充电 (SOC ${Number(p.soc_before_pct ?? 0).toFixed(1)}%)`;
    case "charge.ended":
      return `在 ${String(p.charger_id)} 结束 (${String(p.reason)}, +${Number(p.energy_kwh ?? 0).toFixed(1)} kWh)`;
    default:
      return JSON.stringify(p);
  }
}

function eventTagColor(type: string): string {
  if (type.startsWith("disturbance.") || type.startsWith("quality.")) return "purple";
  if (type.startsWith("charge.")) return "cyan";
  if (type.startsWith("task.")) return "blue";
  if (type.startsWith("vehicle.")) return "gold";
  if (type.startsWith("plan.")) return "geekblue";
  return "default";
}

export function EventLedgerPanel({
  events,
  simTimeMin,
  onSeek,
  onInspectEntity,
}: EventLedgerPanelProps) {
  const [prefix, setPrefix] = useState("all");
  const [entityQuery, setEntityQuery] = useState("");
  const [textQuery, setTextQuery] = useState("");
  const [cutoffOnly, setCutoffOnly] = useState(true);

  const filtered = useMemo(
    () =>
      filterReplayEvents(events, {
        prefix,
        entityQuery,
        textQuery,
        upToMin: cutoffOnly ? simTimeMin : null,
      }),
    [events, prefix, entityQuery, textQuery, cutoffOnly, simTimeMin],
  );

  const columns: ColumnsType<SimEvent> = [
    {
      title: "序号",
      dataIndex: "seq",
      width: 72,
      render: (seq: number) => <Typography.Text code>{seq}</Typography.Text>,
    },
    {
      title: "时刻",
      dataIndex: "t",
      width: 96,
      render: (t: number) => (
        <Button size="small" type="link" onClick={() => onSeek(t)}>
          {t.toFixed(1)}m
        </Button>
      ),
    },
    {
      title: "事件类型",
      dataIndex: "type",
      width: 170,
      render: (type: string) => <Tag color={eventTagColor(type)}>{type}</Tag>,
    },
    {
      title: "主实体",
      dataIndex: "entity",
      width: 100,
      render: (entity: string) => (
        <Button size="small" type="link" onClick={() => onInspectEntity(entity)}>
          {entity}
        </Button>
      ),
    },
    {
      title: "事件详情",
      key: "summary",
      ellipsis: true,
      render: (_val, record) => <Typography.Text>{summarizePayload(record)}</Typography.Text>,
    },
  ];

  return (
    <Card
      size="small"
      title={`事件账本（匹配 ${filtered.length} / 总计 ${events.length} 条）`}
      data-testid="event-ledger-card"
      extra={
        <Space wrap size={8}>
          <Select
            aria-label="事件类型筛选"
            size="small"
            style={{ width: 170 }}
            value={prefix}
            onChange={setPrefix}
            options={EVENT_FAMILY_OPTIONS}
          />
          <Input
            aria-label="按实体筛选"
            size="small"
            allowClear
            style={{ width: 150 }}
            placeholder="实体 ID（如 V01）"
            value={entityQuery}
            onChange={(e) => setEntityQuery(e.target.value)}
          />
          <Input
            aria-label="关键词搜索"
            size="small"
            allowClear
            style={{ width: 160 }}
            placeholder="搜索载荷关键词"
            value={textQuery}
            onChange={(e) => setTextQuery(e.target.value)}
          />
          <Checkbox checked={cutoffOnly} onChange={(e) => setCutoffOnly(e.target.checked)}>
            仅截止当前时刻
          </Checkbox>
        </Space>
      }
    >
      <Table<SimEvent>
        rowKey="seq"
        size="small"
        columns={columns}
        dataSource={filtered}
        pagination={{ pageSize: 10, showSizeChanger: false }}
        scroll={{ x: 640 }}
      />
    </Card>
  );
}
