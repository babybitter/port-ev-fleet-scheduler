import {
  Button,
  Descriptions,
  Drawer,
  Segmented,
  Select,
  Space,
  Table,
  Tag,
  Typography,
} from "antd";
import type * as echarts from "echarts/core";
import { useMemo } from "react";

import type { ChargeSessionWorld, TaskWorld, WorldState } from "@/features/world";
import type { SimEvent } from "@/shared/api/generated/sim-event.v1";
import { eventInfo, type EventType } from "@/shared/api/generated/event-catalog";
import { EChartPanel } from "@/shared/components/EChartPanel";

const VEHICLE_ACTIVITY_LABEL: Record<string, string> = {
  idle: "空闲待命",
  moving_empty: "空载行驶",
  moving_loaded: "载货运输",
  handling: "装卸作业",
  queued: "排队等充",
  charging: "充电中",
  unavailable: "临时延误",
  quarantined: "数据隔离",
};

const QUALITY_STATUS_LABEL: Record<string, string> = {
  valid: "正常",
  missing_soc: "电量缺失（隔离）",
  soc_outlier: "电量异常跳变（隔离）",
  stale: "数据已过期",
};

const SOC_ALERT_LABEL: Record<string, string> = {
  ok: "正常",
  low: "电量偏低",
  critical: "电量告急",
  invalid: "数据无效",
};

const TASK_STATUS_LABEL: Record<string, string> = {
  pending: "待下达",
  released: "待分配",
  assigned: "已派车",
  started: "执行中",
  completed: "已完成",
  completed_after_shift: "班后完成",
  unassigned_no_feasible_vehicle: "无可用车辆",
  cancelled: "已取消",
};

const CHARGER_STATUS_LABEL: Record<string, string> = {
  available: "空闲可用",
  occupied: "充电占用",
  out_of_service: "停运维护",
  stale: "状态过期",
};

const CHARGE_REASON_LABEL: Record<string, string> = {
  target_reached: "已达目标电量",
  need_covered: "已满足任务电量",
  outage: "充电桩停运中断",
  preempted: "调度调整",
  shift_end: "班次结束",
};

import {
  buildChargerTimelineIntervals,
  buildVehicleSocSeries,
  type EntityKind,
  filterReplayEvents,
  type SelectedEntity,
  sessionsForEntity,
  tasksForVehicle,
} from "./replayData";

export interface EntityInspectorDrawerProps {
  open: boolean;
  selected: SelectedEntity | null;
  state: WorldState;
  events: readonly SimEvent[];
  simTimeMin: number;
  onClose: () => void;
  onSelectEntity: (entity: SelectedEntity) => void;
  onSeek: (tMin: number) => void;
}

export function EntityInspectorDrawer({
  open,
  selected,
  state,
  events,
  simTimeMin,
  onClose,
  onSelectEntity,
  onSeek,
}: EntityInspectorDrawerProps) {
  const vehicleIds = useMemo(() => Object.keys(state.vehicles).sort(), [state.vehicles]);
  const chargerIds = useMemo(() => Object.keys(state.chargers).sort(), [state.chargers]);
  const taskIds = useMemo(() => Object.keys(state.tasks).sort(), [state.tasks]);

  const kind: EntityKind = selected?.kind ?? "vehicle";
  const activeId =
    selected?.id ??
    (kind === "vehicle" ? vehicleIds[0] : kind === "charger" ? chargerIds[0] : taskIds[0]) ??
    "";

  const vehicle = kind === "vehicle" ? state.vehicles[activeId] : undefined;
  const charger = kind === "charger" ? state.chargers[activeId] : undefined;
  const task = kind === "task" ? state.tasks[activeId] : undefined;

  const socPoints = useMemo(
    () => (kind === "vehicle" && activeId ? buildVehicleSocSeries(events, activeId, state) : []),
    [kind, activeId, events, state],
  );
  const vehicleTasks = useMemo(
    () => (kind === "vehicle" && activeId ? tasksForVehicle(state, activeId) : []),
    [kind, activeId, state],
  );
  const entitySessions = useMemo(() => {
    if (!activeId) return [];
    if (kind === "vehicle") return sessionsForEntity(state, events, { vehicleId: activeId });
    if (kind === "charger") return sessionsForEntity(state, events, { chargerId: activeId });
    return [];
  }, [kind, activeId, state, events]);

  const chargerIntervals = useMemo(
    () =>
      kind === "charger" && activeId ? buildChargerTimelineIntervals(events, state, activeId) : [],
    [kind, activeId, events, state],
  );

  const allEntityEvents = useMemo(
    () => (activeId ? filterReplayEvents(events, { entityQuery: activeId, upToMin: null }) : []),
    [activeId, events],
  );
  const entityEvents = useMemo(() => allEntityEvents.slice(-30).reverse(), [allEntityEvents]);

  const socChartOption = useMemo<echarts.EChartsCoreOption>(() => {
    const maxShift = Math.max(480, state.shiftLengthMin);
    return {
      tooltip: {
        trigger: "axis",
      },
      grid: { left: 52, right: 24, top: 24, bottom: 28 },
      xAxis: {
        type: "value",
        min: 0,
        max: maxShift,
        name: "分钟",
      },
      yAxis: {
        type: "value",
        min: 0,
        max: 100,
        name: "剩余电量 (%)",
      },
      series: [
        {
          name: `${activeId} 剩余电量`,
          type: "line",
          smooth: false,
          showSymbol: true,
          symbolSize: 6,
          data: socPoints.map((pt) => [Number(pt.t.toFixed(2)), Number(pt.socPct.toFixed(2))]),
          lineStyle: { color: "#2563EB", width: 2 },
          itemStyle: { color: "#2563EB" },
          markLine: {
            silent: true,
            symbol: "none",
            data: [
              {
                yAxis: 15,
                lineStyle: { color: "#DC2626", type: "dashed" },
                label: { formatter: "安全余量 15%" },
              },
              {
                xAxis: Number(simTimeMin.toFixed(2)),
                lineStyle: { color: "#059669", type: "solid", width: 2 },
                label: { formatter: `T+${simTimeMin.toFixed(1)}m` },
              },
            ],
          },
        },
      ],
    };
  }, [activeId, socPoints, simTimeMin, state.shiftLengthMin]);

  const chargerTimelineOption = useMemo<echarts.EChartsCoreOption>(() => {
    const maxShift = Math.max(480, state.shiftLengthMin);
    const categories = chargerIntervals.map((it, idx) => `${idx + 1}. ${it.label}`);
    return {
      tooltip: {
        trigger: "item",
      },
      grid: { left: 120, right: 24, top: 22, bottom: 28 },
      xAxis: {
        type: "value",
        min: 0,
        max: maxShift,
        name: "分钟",
      },
      yAxis: {
        type: "category",
        data: categories.length > 0 ? categories : ["空闲"],
        inverse: true,
      },
      series: [
        {
          name: "充电与停运时段",
          type: "custom",
          renderItem: (
            _params: { coordSys: { x: number; y: number; width: number; height: number } },
            api: {
              value: (idx: number) => number;
              coord: (val: [number, number]) => [number, number];
              size: (val: [number, number]) => [number, number];
              style: () => Record<string, unknown>;
            },
          ) => {
            const categoryIndex = api.value(0);
            const start = api.coord([api.value(1), categoryIndex]);
            const end = api.coord([api.value(2), categoryIndex]);
            const height = Math.max(8, api.size([0, 1])[1] * 0.6);
            return {
              type: "rect",
              shape: {
                x: start[0],
                y: start[1] - height / 2,
                width: Math.max(4, end[0] - start[0]),
                height,
              },
              style: api.style(),
            };
          },
          encode: { x: [1, 2], y: 0 },
          data: chargerIntervals.map((it, idx) => ({
            value: [idx, it.startMin, it.endMin],
            itemStyle: { color: it.kind === "outage" ? "#DC2626" : "#0EA5E9" },
          })),
          markLine: {
            silent: true,
            symbol: "none",
            data: [
              {
                xAxis: Number(simTimeMin.toFixed(2)),
                lineStyle: { color: "#059669", width: 2 },
              },
            ],
          },
        },
      ],
    };
  }, [chargerIntervals, simTimeMin, state.shiftLengthMin]);

  const idList = kind === "vehicle" ? vehicleIds : kind === "charger" ? chargerIds : taskIds;

  return (
    <Drawer
      title={`实体检视抽屉 · ${activeId || "未选择"}`}
      open={open}
      onClose={onClose}
      size="large"
      data-testid="entity-inspector-drawer"
    >
      <Space orientation="vertical" size={14} style={{ width: "100%" }}>
        <Space wrap>
          <Segmented
            value={kind}
            onChange={(nextKind) => {
              const typed = nextKind as EntityKind;
              const nextList =
                typed === "vehicle" ? vehicleIds : typed === "charger" ? chargerIds : taskIds;
              onSelectEntity({ kind: typed, id: nextList[0] ?? "" });
            }}
            options={[
              { label: `车辆 (${vehicleIds.length})`, value: "vehicle" },
              { label: `充电桩 (${chargerIds.length})`, value: "charger" },
              { label: `任务 (${taskIds.length})`, value: "task" },
            ]}
          />
          <Space wrap size={4}>
            {idList.slice(0, 12).map((id) => (
              <Button
                key={id}
                size="small"
                type={id === activeId ? "primary" : "default"}
                onClick={() => onSelectEntity({ kind, id })}
              >
                {id}
              </Button>
            ))}
            {idList.length > 12 && (
              <Select
                size="small"
                showSearch
                aria-label="切换实体完整编号"
                data-testid="drawer-entity-full-select"
                style={{ width: 150 }}
                placeholder={`全部 ${idList.length} 项`}
                value={activeId || undefined}
                onChange={(id) => onSelectEntity({ kind, id })}
                options={idList.map((id) => ({ value: id, label: id }))}
              />
            )}
          </Space>
        </Space>
        {idList.length > 12 && (
          <Typography.Text type="secondary" style={{ fontSize: 11 }}>
            快捷按钮展示前 12 / 共 {idList.length} 项（完整编号可通过右侧下拉框搜索切换）
          </Typography.Text>
        )}

        {kind === "vehicle" && vehicle && (
          <>
            <Descriptions size="small" bordered column={3}>
              <Descriptions.Item label="状态">
                <Tag color="blue">
                  {VEHICLE_ACTIVITY_LABEL[vehicle.activity] ?? vehicle.activity}
                </Tag>
              </Descriptions.Item>
              <Descriptions.Item label="剩余电量">
                {vehicle.socUnknown ? (
                  <Tag color="default" data-testid="drawer-soc-unknown">
                    未知（缺少电池容量）
                  </Tag>
                ) : (
                  `${vehicle.socPct.toFixed(1)}%`
                )}
              </Descriptions.Item>
              <Descriptions.Item label="所在位置">{vehicle.nodeId}</Descriptions.Item>
              <Descriptions.Item label="当前任务">
                {vehicle.currentTaskId ?? "无"}
              </Descriptions.Item>
              <Descriptions.Item label="数据质量">
                <Tag color={vehicle.qualityStatus === "valid" ? "green" : "purple"}>
                  {QUALITY_STATUS_LABEL[vehicle.qualityStatus] ?? vehicle.qualityStatus}
                </Tag>
              </Descriptions.Item>
              <Descriptions.Item label="电量告警">
                <Tag color={vehicle.socAlert === "ok" ? "green" : "red"}>
                  {SOC_ALERT_LABEL[vehicle.socAlert] ?? vehicle.socAlert}
                </Tag>
              </Descriptions.Item>
            </Descriptions>

            <div>
              <Typography.Text strong>车辆剩余电量变化曲线</Typography.Text>
              {socPoints.length === 0 && vehicle.socUnknown ? (
                <Typography.Text type="secondary" style={{ display: "block", fontSize: 12 }}>
                  当前无有效电量事件且缺少电池容量信息，不绘制占位 50% 曲线。
                </Typography.Text>
              ) : null}
              <EChartPanel option={socChartOption} height={220} testId="vehicle-soc-chart" />
            </div>

            <div>
              <Typography.Text strong>关联任务 ({vehicleTasks.length})</Typography.Text>
              <Table<TaskWorld>
                rowKey="taskId"
                size="small"
                pagination={{ pageSize: 5 }}
                dataSource={vehicleTasks}
                columns={[
                  { title: "任务", dataIndex: "taskId", width: 80 },
                  {
                    title: "路线",
                    key: "route",
                    render: (_v, t) => `${t.originNode ?? "?"} → ${t.destinationNode ?? "?"}`,
                  },
                  {
                    title: "状态",
                    dataIndex: "status",
                    width: 110,
                    render: (st: string) => TASK_STATUS_LABEL[st] ?? st,
                  },
                  {
                    title: "逾期 (分钟)",
                    dataIndex: "tardinessMin",
                    width: 88,
                    render: (v: number | null) => (v !== null ? v.toFixed(1) : "-"),
                  },
                ]}
              />
            </div>

            <div>
              <Typography.Text strong>充电记录明细 ({entitySessions.length})</Typography.Text>
              <Table<ChargeSessionWorld>
                rowKey="sessionId"
                size="small"
                pagination={{ pageSize: 5 }}
                dataSource={entitySessions}
                columns={[
                  { title: "充电桩", dataIndex: "chargerId", width: 80 },
                  {
                    title: "开始",
                    dataIndex: "startMin",
                    width: 80,
                    render: (t: number) => (
                      <Button size="small" type="link" onClick={() => onSeek(t)}>
                        {t.toFixed(1)}m
                      </Button>
                    ),
                  },
                  {
                    title: "结束",
                    dataIndex: "endMin",
                    width: 80,
                    render: (v: number | null) => (v !== null ? `${v.toFixed(1)}m` : "进行中"),
                  },
                  {
                    title: "充电量 (kWh)",
                    dataIndex: "energyKwh",
                    width: 100,
                    render: (v: number | null) => (v !== null ? v.toFixed(1) : "-"),
                  },
                  {
                    title: "结束原因",
                    dataIndex: "reason",
                    width: 120,
                    render: (r: string) => CHARGE_REASON_LABEL[r] ?? r,
                  },
                ]}
              />
            </div>
          </>
        )}

        {kind === "charger" && charger && (
          <>
            <Descriptions size="small" bordered column={3}>
              <Descriptions.Item label="状态">
                <Tag color={charger.status === "available" ? "green" : "blue"}>
                  {CHARGER_STATUS_LABEL[charger.status] ?? charger.status}
                </Tag>
              </Descriptions.Item>
              <Descriptions.Item label="当前占用车">
                {charger.currentVehicleId ?? "空闲"}
              </Descriptions.Item>
              <Descriptions.Item label="预约数">{charger.bookings.length}</Descriptions.Item>
            </Descriptions>

            <div>
              <Typography.Text strong>充电桩占用与停运时间线</Typography.Text>
              <EChartPanel
                option={chargerTimelineOption}
                height={Math.max(180, chargerIntervals.length * 28 + 70)}
                testId="charger-timeline-chart"
              />
            </div>

            <div>
              <Typography.Text strong>充电记录明细 ({entitySessions.length})</Typography.Text>
              <Table<ChargeSessionWorld>
                rowKey="sessionId"
                size="small"
                pagination={{ pageSize: 6 }}
                dataSource={entitySessions}
                columns={[
                  { title: "车辆", dataIndex: "vehicleId", width: 80 },
                  {
                    title: "开始",
                    dataIndex: "startMin",
                    width: 80,
                    render: (t: number) => (
                      <Button size="small" type="link" onClick={() => onSeek(t)}>
                        {t.toFixed(1)}m
                      </Button>
                    ),
                  },
                  {
                    title: "结束",
                    dataIndex: "endMin",
                    width: 80,
                    render: (v: number | null) => (v !== null ? `${v.toFixed(1)}m` : "进行中"),
                  },
                  {
                    title: "电量变化",
                    key: "soc",
                    render: (_v, s) =>
                      `${s.socBeforePct.toFixed(0)}% → ${s.socAfterPct?.toFixed(0) ?? "?"}%`,
                  },
                ]}
              />
            </div>
          </>
        )}

        {kind === "task" && task && (
          <Descriptions size="small" bordered column={2}>
            <Descriptions.Item label="状态">
              {TASK_STATUS_LABEL[task.status] ?? task.status}
            </Descriptions.Item>
            <Descriptions.Item label="执行车辆">{task.vehicleId ?? "未分配"}</Descriptions.Item>
            <Descriptions.Item label="起终点">
              {task.originNode ?? "?"} → {task.destinationNode ?? "?"}
            </Descriptions.Item>
            <Descriptions.Item label="允许执行时间窗">
              {task.releaseMin?.toFixed(1) ?? "?"}m – {task.deadlineMin?.toFixed(1) ?? "?"}m
            </Descriptions.Item>
            <Descriptions.Item label="实际起止">
              {task.actualStartMin?.toFixed(1) ?? "-"}m – {task.actualFinishMin?.toFixed(1) ?? "-"}m
            </Descriptions.Item>
            <Descriptions.Item label="逾期 / 耗电量">
              {task.tardinessMin?.toFixed(1) ?? "0.0"} 分钟 / {task.energyKwh?.toFixed(2) ?? "-"}{" "}
              kWh
            </Descriptions.Item>
          </Descriptions>
        )}

        <div>
          <Typography.Text strong>
            实体近期事件
            {allEntityEvents.length > entityEvents.length
              ? `（展示最近 ${entityEvents.length} / 共 ${allEntityEvents.length} 条）`
              : `（共 ${entityEvents.length} 条）`}
          </Typography.Text>
          <Table<SimEvent>
            rowKey="seq"
            size="small"
            pagination={{ pageSize: 5 }}
            dataSource={entityEvents}
            columns={[
              { title: "序号", dataIndex: "seq", width: 70 },
              {
                title: "时刻",
                dataIndex: "t",
                width: 80,
                render: (t: number) => (
                  <Button size="small" type="link" onClick={() => onSeek(t)}>
                    {t.toFixed(1)}m
                  </Button>
                ),
              },
              {
                title: "事件类型",
                dataIndex: "type",
                render: (type: string) => eventInfo(type as EventType)?.label ?? type,
              },
            ]}
          />
        </div>
      </Space>
    </Drawer>
  );
}
