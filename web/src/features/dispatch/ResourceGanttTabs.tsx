// Ported and adapted from port-logic (优秀开源项目/port-logic/frontend/src/ShiftTimeline.tsx), Apache-2.0.
// Synchronized resource Gantt charts, charging queue length curve, and multi-vehicle SOC curves.

import { Card, Tabs, Typography } from "antd";
import { memo, useMemo, useState } from "react";

import type { WorldState } from "@/features/world";
import type { SimEvent } from "@/shared/api/generated/sim-event.v1";
import { EChartPanel } from "@/shared/components/EChartPanel";

import {
  buildChargerGanttData,
  buildMultiVehicleSocOption,
  buildQueueCurveData,
  buildVehicleGanttData,
  type VehicleBarKind,
} from "./ganttData";

export interface ResourceGanttTabsProps {
  events: readonly SimEvent[];
  world: WorldState;
  shiftLengthMin: number;
}

const BAR_COLOR: Record<VehicleBarKind, string> = {
  loaded: "#2563EB",
  empty: "#94A3B8",
  to_charger: "#F59E0B",
  charging: "#0EA5E9",
  delayed: "#DC2626",
};

const BAR_LABEL: Record<VehicleBarKind, string> = {
  loaded: "载货运输",
  empty: "空载行驶",
  to_charger: "前往充电",
  charging: "充电中",
  delayed: "临时延误",
};

export const ResourceGanttTabs = memo(function ResourceGanttTabs({
  events,
  world,
  shiftLengthMin,
}: ResourceGanttTabsProps) {
  const [activeKey, setActiveKey] = useState("vehicles");

  const vehicleGantt = useMemo(
    () => (activeKey === "vehicles" ? buildVehicleGanttData(events, world, shiftLengthMin) : null),
    [activeKey, events, world, shiftLengthMin],
  );
  const chargerGantt = useMemo(
    () => (activeKey === "chargers" ? buildChargerGanttData(events, world, shiftLengthMin) : null),
    [activeKey, events, world, shiftLengthMin],
  );
  const queueCurve = useMemo(
    () => (activeKey === "queue" ? buildQueueCurveData(events, shiftLengthMin) : null),
    [activeKey, events, shiftLengthMin],
  );
  const multiSoc = useMemo(
    () => (activeKey === "soc" ? buildMultiVehicleSocOption(events, world, shiftLengthMin) : null),
    [activeKey, events, world, shiftLengthMin],
  );

  const maxX = Math.max(60, shiftLengthMin, world.simTimeMin);
  const playheadPct = Math.min(100, Math.max(0, (world.simTimeMin / maxX) * 100));

  return (
    <Card
      size="small"
      data-testid="resource-gantt-card"
      title={
        <span>
          车辆任务与充电时间安排{" "}
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            （按当前 {events.length} 条模拟事件实时绘制）
          </Typography.Text>
        </span>
      }
    >
      <Tabs
        activeKey={activeKey}
        onChange={setActiveKey}
        items={[
          {
            key: "vehicles",
            label: `车辆任务安排图（甘特图） (${vehicleGantt ? vehicleGantt.bars.length : events.length})`,
            children: vehicleGantt ? (
              <div data-testid="vehicle-gantt-chart" style={{ overflowX: "auto" }}>
                <div style={{ display: "flex", gap: 10, flexWrap: "wrap", marginBottom: 8 }}>
                  {(Object.keys(BAR_COLOR) as VehicleBarKind[]).map((k) => (
                    <span
                      key={k}
                      style={{ fontSize: 12, display: "inline-flex", alignItems: "center", gap: 4 }}
                    >
                      <i
                        style={{
                          display: "inline-block",
                          width: 10,
                          height: 10,
                          borderRadius: 2,
                          background: BAR_COLOR[k],
                        }}
                      />
                      {BAR_LABEL[k]}
                    </span>
                  ))}
                </div>
                <div style={{ position: "relative", minWidth: 600 }}>
                  {vehicleGantt.vehicleIds.map((vid) => {
                    const rowBars = vehicleGantt.bars.filter((b) => b.vehicleId === vid);
                    return (
                      <div
                        key={vid}
                        style={{
                          display: "flex",
                          alignItems: "center",
                          height: 26,
                          borderBottom: "1px solid #F1F5F9",
                        }}
                      >
                        <div
                          title={vid}
                          style={{
                            width: 76,
                            paddingRight: 8,
                            fontSize: 12,
                            fontWeight: 600,
                            flexShrink: 0,
                            whiteSpace: "nowrap",
                            overflow: "hidden",
                            textOverflow: "ellipsis",
                          }}
                        >
                          {vid}
                        </div>
                        <div
                          style={{
                            position: "relative",
                            flex: 1,
                            height: 16,
                            background: "#F8FAFC",
                            borderRadius: 3,
                          }}
                        >
                          {rowBars.map((bar, idx) => {
                            const left = (bar.startMin / maxX) * 100;
                            const width = Math.max(0.6, ((bar.endMin - bar.startMin) / maxX) * 100);
                            return (
                              <div
                                key={`${bar.seq}-${idx}`}
                                data-testid="vehicle-gantt-bar"
                                title={`${bar.label} (${bar.startMin.toFixed(1)}m → ${bar.endMin.toFixed(1)}m)`}
                                style={{
                                  position: "absolute",
                                  left: `${left}%`,
                                  width: `${width}%`,
                                  top: 1,
                                  bottom: 1,
                                  background: BAR_COLOR[bar.kind],
                                  borderRadius: 3,
                                  minWidth: 3,
                                }}
                              />
                            );
                          })}
                          <div
                            style={{
                              position: "absolute",
                              left: `${playheadPct}%`,
                              top: -3,
                              bottom: -3,
                              width: 2,
                              background: "#059669",
                              pointerEvents: "none",
                            }}
                          />
                        </div>
                      </div>
                    );
                  })}
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      paddingLeft: 76,
                      paddingRight: 8,
                      fontSize: 11,
                      color: "#64748B",
                      marginTop: 4,
                    }}
                  >
                    <span>0m</span>
                    <span>{(maxX * 0.25).toFixed(0)}m</span>
                    <span>{(maxX * 0.5).toFixed(0)}m</span>
                    <span>{(maxX * 0.75).toFixed(0)}m</span>
                    <span>{maxX.toFixed(0)}m</span>
                  </div>
                </div>
              </div>
            ) : null,
          },
          {
            key: "chargers",
            label: "充电桩占用甘特图",
            children: chargerGantt ? (
              <EChartPanel
                option={chargerGantt.option}
                height={Math.max(190, chargerGantt.chargerIds.length * 36 + 64)}
                testId="charger-gantt-chart"
              />
            ) : null,
          },
          {
            key: "queue",
            label: "充电排队车辆曲线",
            children: queueCurve ? (
              <EChartPanel option={queueCurve.option} height={240} testId="charge-queue-chart" />
            ) : null,
          },
          {
            key: "soc",
            label: "多车剩余电量曲线对比",
            children: multiSoc ? (
              <EChartPanel option={multiSoc.option} height={260} testId="multi-vehicle-soc-chart" />
            ) : null,
          },
        ]}
      />
    </Card>
  );
});
