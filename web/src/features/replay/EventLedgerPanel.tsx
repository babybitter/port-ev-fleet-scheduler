// Ported and adapted from port-logic (优秀开源项目/port-logic/frontend/src/Evidence.tsx), Apache-2.0.
// Filterable simulation event ledger with one-click seek to event time and entity inspection.

import {
  Button,
  Card,
  Checkbox,
  Empty,
  Input,
  Select,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import { useMemo, useState } from "react";

import { eventInfo, type EventType } from "@/shared/api/generated/event-catalog";
import type { SimEvent } from "@/shared/api/generated/sim-event.v1";

import { filterReplayEvents } from "./replayData";

// Preserve original 8 filter choices (including "all"); exact event type codes remain searchable via keyword box.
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
  highlightSeq?: number | null;
  onSeek: (tMin: number) => void;
  onInspectEntity: (entityId: string) => void;
}

const VEHICLE_PURPOSE_ZH: Record<string, string> = {
  loaded: "载货运输",
  empty: "空载行驶",
  to_charger: "前往充电",
};

const CHARGE_REASON_ZH: Record<string, string> = {
  target_reached: "已达目标电量",
  need_covered: "已满足任务电量",
  outage: "充电桩停运中断",
  preempted: "被高优先任务调度调整",
  shift_end: "班次结束",
};

function summarizePayload(ev: SimEvent): string {
  const p = ev.payload as unknown as Record<string, unknown>;
  switch (ev.type) {
    case "task.released":
      return `${String(p.origin_node)} → ${String(p.destination_node)} (优先级 P${String(p.priority)}, 截止 ${String(p.deadline_min)} 分钟)`;
    case "task.assigned":
      return `指派给 ${String(p.vehicle_id)} (方案 v${String(p.plan_version)})`;
    case "task.completed":
      return `完成 · 逾期 ${Number(p.tardiness_min ?? 0).toFixed(1)} 分钟 · 耗电 ${Number(p.energy_kwh ?? 0).toFixed(2)} kWh`;
    case "vehicle.departed":
      return `${String(p.from_node)} → ${String(p.to_node)} (${VEHICLE_PURPOSE_ZH[String(p.purpose)] ?? String(p.purpose)}, 剩余电量 ${Number(p.soc_pct ?? 0).toFixed(1)}%)`;
    case "vehicle.arrived":
      return `抵达 ${String(p.node_id)} (剩余电量 ${Number(p.soc_pct ?? 0).toFixed(1)}%)`;
    case "charge.started":
      return `在 ${String(p.charger_id)} 开始充电 (剩余电量 ${Number(p.soc_before_pct ?? 0).toFixed(1)}%)`;
    case "charge.ended":
      return `在 ${String(p.charger_id)} 结束 (${CHARGE_REASON_ZH[String(p.reason)] ?? String(p.reason)}, +${Number(p.energy_kwh ?? 0).toFixed(1)} kWh)`;
    default:
      return JSON.stringify(p);
  }
}

function eventTagColor(type: string): string {
  if (type.startsWith("disturbance.") || type.startsWith("quality.")) return "purple";
  if (type.startsWith("charge.") || type.startsWith("charger.")) return "cyan";
  if (type.startsWith("task.")) return "blue";
  if (type.startsWith("vehicle.")) return "gold";
  if (type.startsWith("plan.")) return "geekblue";
  if (type.startsWith("soc.")) return "orange";
  return "default";
}

function eventLabelZh(type: string): string {
  const info = eventInfo(type as EventType);
  return info ? info.label : type;
}

export function EventLedgerPanel({
  events,
  simTimeMin,
  highlightSeq = null,
  onSeek,
  onInspectEntity,
}: EventLedgerPanelProps) {
  const [prefix, setPrefix] = useState("all");
  const [entityQuery, setEntityQuery] = useState("");
  const [textQuery, setTextQuery] = useState("");
  const [cutoffOnly, setCutoffOnly] = useState(true);
  const [manualPage, setManualPage] = useState<{ forHighlight: number | null; page: number }>({
    forHighlight: null,
    page: 1,
  });
  const pageSize = 10;

  const highlightedEvent = useMemo(
    () => (highlightSeq !== null ? (events.find((e) => e.seq === highlightSeq) ?? null) : null),
    [events, highlightSeq],
  );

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

  const highlightedIndex = useMemo(
    () => (highlightSeq !== null ? filtered.findIndex((e) => e.seq === highlightSeq) : -1),
    [filtered, highlightSeq],
  );
  const autoTargetPage = highlightedIndex >= 0 ? Math.floor(highlightedIndex / pageSize) + 1 : 1;
  const effectivePage = manualPage.forHighlight === highlightSeq ? manualPage.page : autoTargetPage;

  const hiddenByFilter = highlightSeq !== null && highlightedEvent !== null && highlightedIndex < 0;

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
      width: 210,
      render: (type: string) => (
        <Space size={4} wrap>
          <Tag color={eventTagColor(type)} style={{ marginInlineEnd: 0 }}>
            {eventLabelZh(type)}
          </Tag>
          <Typography.Text type="secondary" style={{ fontSize: 11 }}>
            {type}
          </Typography.Text>
        </Space>
      ),
    },
    {
      title: "主实体",
      dataIndex: "entity",
      width: 110,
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
      render: (_val, record) => {
        const text = summarizePayload(record);
        return (
          <Tooltip title={text}>
            <Typography.Text>{text}</Typography.Text>
          </Tooltip>
        );
      },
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
            style={{ width: 175 }}
            value={prefix}
            onChange={(v) => {
              setPrefix(v);
              setManualPage({ forHighlight: highlightSeq, page: 1 });
            }}
            options={EVENT_FAMILY_OPTIONS}
          />
          <Input
            aria-label="按实体筛选"
            size="small"
            allowClear
            style={{ width: 150 }}
            placeholder="实体 ID（如 V01）"
            value={entityQuery}
            onChange={(e) => {
              setEntityQuery(e.target.value);
              setManualPage({ forHighlight: highlightSeq, page: 1 });
            }}
          />
          <Input
            aria-label="关键词搜索"
            size="small"
            allowClear
            style={{ width: 160 }}
            placeholder="搜索事件详情关键词"
            value={textQuery}
            onChange={(e) => {
              setTextQuery(e.target.value);
              setManualPage({ forHighlight: highlightSeq, page: 1 });
            }}
          />
          <Checkbox
            checked={cutoffOnly}
            onChange={(e) => {
              setCutoffOnly(e.target.checked);
              setManualPage({ forHighlight: highlightSeq, page: 1 });
            }}
          >
            仅截止当前时刻
          </Checkbox>
        </Space>
      }
    >
      <Typography.Text
        type="secondary"
        data-testid="ledger-scope-hint"
        style={{ display: "block", fontSize: 11, marginBottom: 8 }}
      >
        筛选范围：按事件分类、对象完整编号（含事件关联对象）与详情关键词过滤；充电桩状态（charger.*）、电量告警（soc.*）
        等扩展事件保留在「全部事件」中，可通过对象或关键词检索。
      </Typography.Text>
      {highlightSeq !== null && (
        <div
          data-testid="event-highlight-banner"
          style={{
            marginBottom: 8,
            padding: "6px 10px",
            borderRadius: 6,
            background: "#ECFDF5",
            border: "1px solid #A7F3D0",
            display: "flex",
            flexWrap: "wrap",
            justifyContent: "space-between",
            alignItems: "center",
            gap: 8,
            fontSize: 12,
          }}
        >
          {highlightedEvent ? (
            <>
              <Typography.Text>
                定位目标事件 <Typography.Text code>#{highlightedEvent.seq}</Typography.Text> ·{" "}
                {highlightedEvent.t.toFixed(3)}m · {eventLabelZh(highlightedEvent.type)} (
                {highlightedEvent.type}) · 实体 {highlightedEvent.entity}
                {hiddenByFilter ? "（当前筛选条件隐藏了该行）" : ""}
              </Typography.Text>
              {hiddenByFilter && (
                <Button
                  size="small"
                  onClick={() => {
                    setPrefix("all");
                    setEntityQuery("");
                    setTextQuery("");
                    setCutoffOnly(false);
                  }}
                >
                  显示该事件
                </Button>
              )}
            </>
          ) : (
            <Typography.Text type="secondary">
              目标事件 #{highlightSeq}{" "}
              暂未出现在当前已加载事件流中（可能已包含在历史快照内或尚未加载）。
            </Typography.Text>
          )}
        </div>
      )}

      {filtered.length === 0 ? (
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description={
            events.length === 0
              ? "当前运行尚无事件记录，可先在调度台推进运行。"
              : "当前筛选条件下暂无匹配事件，可取消勾选「仅截止当前时刻」或清空筛选词。"
          }
        />
      ) : (
        <Table<SimEvent>
          rowKey="seq"
          size="small"
          columns={columns}
          dataSource={filtered}
          pagination={{
            current: effectivePage,
            pageSize,
            showSizeChanger: false,
            onChange: (nextPage) => setManualPage({ forHighlight: highlightSeq, page: nextPage }),
          }}
          scroll={{ x: "max-content" }}
          onRow={(record) => ({
            style:
              highlightSeq !== null && record.seq === highlightSeq
                ? { background: "#ECFDF5" }
                : undefined,
          })}
        />
      )}
    </Card>
  );
}
