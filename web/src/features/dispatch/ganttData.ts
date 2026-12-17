// Ported and adapted from port-logic (优秀开源项目/port-logic/frontend/src/ShiftTimeline.tsx), Apache-2.0.
// Derives vehicle Gantt bars, charger Gantt bars, queue step curve, and multi-vehicle SOC trajectories strictly from events.

import type * as echarts from "echarts/core";

import type { WorldState } from "@/features/world";
import type { SimEvent } from "@/shared/api/generated/sim-event.v1";

export type VehicleBarKind = "loaded" | "empty" | "to_charger" | "charging" | "delayed";

export interface VehicleGanttBar {
  vehicleId: string;
  kind: VehicleBarKind;
  startMin: number;
  endMin: number;
  label: string;
  seq: number;
}

export interface ChargerGanttBar {
  chargerId: string;
  kind: "charging" | "outage";
  startMin: number;
  endMin: number;
  label: string;
  seq: number;
}

const VEHICLE_BAR_COLORS: Record<VehicleBarKind, string> = {
  loaded: "#2563EB",
  empty: "#94A3B8",
  to_charger: "#F59E0B",
  charging: "#0EA5E9",
  delayed: "#DC2626",
};

const VEHICLE_BAR_NAMES: Record<VehicleBarKind, string> = {
  loaded: "载货运输",
  empty: "空载行驶",
  to_charger: "前往充电",
  charging: "进站充电",
  delayed: "临时延误",
};

function makeGanttTooltip(labels: string[]) {
  return {
    trigger: "item" as const,
    formatter: (param: unknown) => {
      const p = param as { value?: unknown[]; name?: string };
      const v = p.value ?? [];
      const rowName = labels[Number(v[0] ?? 0)] ?? "";
      const start = Number(v[1] ?? 0).toFixed(1);
      const end = Number(v[2] ?? 0).toFixed(1);
      return `${rowName} · ${p.name ?? ""}<br/>${start}m → ${end}m`;
    },
  };
}

function makeCustomBarRenderer(categoriesLength: number) {
  return (
    params: { coordSys?: { x: number; y: number; width: number; height: number } },
    api: {
      value: (idx: number) => number;
      coord: (pt: [number, number]) => [number, number];
      size?: (pt: [number, number]) => [number, number];
      style: () => Record<string, unknown>;
    },
  ) => {
    const rowIdx = api.value(0);
    const startPt = api.coord([api.value(1), rowIdx]);
    const endPt = api.coord([api.value(2), rowIdx]);
    const rowHeight = Math.max(10, (api.size ? api.size([0, 1])[1] : 20) * 0.62);
    const rectWidth = Math.max(2, endPt[0] - startPt[0]);
    const cs = params.coordSys ?? {
      x: 0,
      y: 0,
      width: 800,
      height: Math.max(120, categoriesLength * 24),
    };
    return {
      type: "rect",
      shape: {
        x: Math.max(cs.x, startPt[0]),
        y: startPt[1] - rowHeight / 2,
        width: Math.min(rectWidth, cs.x + cs.width - startPt[0]),
        height: rowHeight,
        r: 3,
      },
      style: api.style(),
    };
  };
}

/** Build vehicle timeline Gantt segments directly from committed `SimEvent` logs. */
export function buildVehicleGanttData(
  events: readonly SimEvent[],
  state: WorldState,
  shiftLengthMin: number,
): { vehicleIds: string[]; bars: VehicleGanttBar[]; option: echarts.EChartsCoreOption } {
  const ordered = [...events].sort((a, b) => a.seq - b.seq);
  const vidSet = new Set<string>(Object.keys(state.vehicles));
  const bars: VehicleGanttBar[] = [];
  const openMove = new Map<
    string,
    { start: number; plannedEnd: number; purpose: VehicleBarKind; label: string; seq: number }
  >();
  const openCharge = new Map<
    string,
    { start: number; plannedEnd: number; chargerId: string; seq: number }
  >();

  for (const ev of ordered) {
    switch (ev.type) {
      case "vehicle.idle":
        vidSet.add(ev.payload.vehicle_id);
        break;
      case "vehicle.departed": {
        const p = ev.payload;
        vidSet.add(p.vehicle_id);
        const kind: VehicleBarKind = p.purpose;
        openMove.set(p.vehicle_id, {
          start: p.depart_min,
          plannedEnd: p.arrive_min,
          purpose: kind,
          label: `${VEHICLE_BAR_NAMES[kind]} (${p.from_node}→${p.to_node})`,
          seq: ev.seq,
        });
        break;
      }
      case "vehicle.arrived": {
        const p = ev.payload;
        vidSet.add(p.vehicle_id);
        const active = openMove.get(p.vehicle_id);
        if (active) {
          bars.push({
            vehicleId: p.vehicle_id,
            kind: active.purpose,
            startMin: active.start,
            endMin: Math.max(active.start + 0.3, p.arrive_min),
            label: p.task_id ? `${active.label} · ${p.task_id}` : active.label,
            seq: active.seq,
          });
          openMove.delete(p.vehicle_id);
        }
        break;
      }
      case "charge.started": {
        const p = ev.payload;
        vidSet.add(p.vehicle_id);
        openCharge.set(p.vehicle_id, {
          start: p.start_min,
          plannedEnd: p.planned_end_min,
          chargerId: p.charger_id,
          seq: ev.seq,
        });
        break;
      }
      case "charge.ended": {
        const p = ev.payload;
        vidSet.add(p.vehicle_id);
        openCharge.delete(p.vehicle_id);
        bars.push({
          vehicleId: p.vehicle_id,
          kind: "charging",
          startMin: p.start_min,
          endMin: Math.max(p.start_min + 0.3, p.end_min),
          label: `充电 ${p.charger_id} (+${p.energy_kwh.toFixed(1)} kWh)`,
          seq: ev.seq,
        });
        break;
      }
      case "vehicle.delayed": {
        const p = ev.payload;
        vidSet.add(p.vehicle_id);
        bars.push({
          vehicleId: p.vehicle_id,
          kind: "delayed",
          startMin: ev.t,
          endMin: Math.max(ev.t + 0.5, p.until_min),
          label: `车辆延迟至 ${p.until_min.toFixed(0)}m`,
          seq: ev.seq,
        });
        break;
      }
      default:
        break;
    }
  }

  for (const [vid, active] of openMove.entries()) {
    bars.push({
      vehicleId: vid,
      kind: active.purpose,
      startMin: active.start,
      endMin: Math.max(active.start + 0.3, Math.max(state.simTimeMin, active.plannedEnd)),
      label: active.label,
      seq: active.seq,
    });
  }
  for (const [vid, active] of openCharge.entries()) {
    bars.push({
      vehicleId: vid,
      kind: "charging",
      startMin: active.start,
      endMin: Math.max(active.start + 0.3, Math.max(state.simTimeMin, active.plannedEnd)),
      label: `充电中 ${active.chargerId}`,
      seq: active.seq,
    });
  }

  const vehicleIds = [...vidSet].sort();
  const rowIndex = new Map(vehicleIds.map((id, idx) => [id, idx]));
  const maxX = Math.max(60, shiftLengthMin, state.simTimeMin);

  const option: echarts.EChartsCoreOption = {
    tooltip: makeGanttTooltip(vehicleIds),
    grid: { left: 60, right: 28, top: 24, bottom: 28 },
    xAxis: { type: "value", min: 0, max: maxX, name: "分钟" },
    yAxis: { type: "category", data: vehicleIds, inverse: true },
    series: [
      {
        name: "车辆作业与补电",
        type: "custom",
        renderItem: makeCustomBarRenderer(vehicleIds.length),
        encode: { x: [1, 2], y: 0 },
        data: bars.map((b) => ({
          name: b.label,
          value: [rowIndex.get(b.vehicleId) ?? 0, b.startMin, b.endMin],
          itemStyle: { color: VEHICLE_BAR_COLORS[b.kind] },
        })),
        markLine: {
          silent: true,
          symbol: "none",
          data: [
            {
              xAxis: Number(state.simTimeMin.toFixed(2)),
              lineStyle: { color: "#059669", width: 2 },
            },
          ],
        },
      },
    ],
  };

  return { vehicleIds, bars, option };
}

/** Build charger occupation and outage timeline directly from committed events. */
export function buildChargerGanttData(
  events: readonly SimEvent[],
  state: WorldState,
  shiftLengthMin: number,
): { chargerIds: string[]; bars: ChargerGanttBar[]; option: echarts.EChartsCoreOption } {
  const ordered = [...events].sort((a, b) => a.seq - b.seq);
  const cidSet = new Set<string>(Object.keys(state.chargers));
  const bars: ChargerGanttBar[] = [];
  const openSessions = new Map<
    string,
    { start: number; plannedEnd: number; vehicleId: string; chargerId: string; seq: number }
  >();

  for (const ev of ordered) {
    if (ev.type === "charge.started") {
      const p = ev.payload;
      cidSet.add(p.charger_id);
      openSessions.set(`${p.charger_id}@${p.vehicle_id}`, {
        start: p.start_min,
        plannedEnd: p.planned_end_min,
        vehicleId: p.vehicle_id,
        chargerId: p.charger_id,
        seq: ev.seq,
      });
    } else if (ev.type === "charge.ended") {
      const p = ev.payload;
      cidSet.add(p.charger_id);
      openSessions.delete(`${p.charger_id}@${p.vehicle_id}`);
      bars.push({
        chargerId: p.charger_id,
        kind: "charging",
        startMin: p.start_min,
        endMin: Math.max(p.start_min + 0.3, p.end_min),
        label: `${p.vehicle_id} (+${p.energy_kwh.toFixed(1)} kWh)`,
        seq: ev.seq,
      });
    } else if (ev.type === "charger.outage") {
      cidSet.add(ev.entity);
      bars.push({
        chargerId: ev.entity,
        kind: "outage",
        startMin: ev.t,
        endMin: Math.max(ev.t + 0.5, ev.payload.until_min),
        label: `停运故障 (${ev.t.toFixed(0)}–${ev.payload.until_min.toFixed(0)}m)`,
        seq: ev.seq,
      });
    }
  }

  for (const active of openSessions.values()) {
    bars.push({
      chargerId: active.chargerId,
      kind: "charging",
      startMin: active.start,
      endMin: Math.max(active.start + 0.3, Math.max(state.simTimeMin, active.plannedEnd)),
      label: `${active.vehicleId} (进行中)`,
      seq: active.seq,
    });
  }

  const chargerIds = [...cidSet].sort();
  const rowIndex = new Map(chargerIds.map((id, idx) => [id, idx]));
  const maxX = Math.max(60, shiftLengthMin, state.simTimeMin);

  const option: echarts.EChartsCoreOption = {
    tooltip: makeGanttTooltip(chargerIds),
    grid: { left: 60, right: 28, top: 24, bottom: 28 },
    xAxis: { type: "value", min: 0, max: maxX, name: "分钟" },
    yAxis: { type: "category", data: chargerIds, inverse: true },
    series: [
      {
        name: "充电桩占用与停运",
        type: "custom",
        renderItem: makeCustomBarRenderer(chargerIds.length),
        encode: { x: [1, 2], y: 0 },
        data: bars.map((b) => ({
          name: b.label,
          value: [rowIndex.get(b.chargerId) ?? 0, b.startMin, b.endMin],
          itemStyle: { color: b.kind === "outage" ? "#DC2626" : "#0EA5E9" },
        })),
        markLine: {
          silent: true,
          symbol: "none",
          data: [
            {
              xAxis: Number(state.simTimeMin.toFixed(2)),
              lineStyle: { color: "#059669", width: 2 },
            },
          ],
        },
      },
    ],
  };

  return { chargerIds, bars, option };
}

/** Build charging queue length step curve strictly from queue/start/cancel events. */
export function buildQueueCurveData(
  events: readonly SimEvent[],
  shiftLengthMin: number,
): { points: Array<[number, number]>; option: echarts.EChartsCoreOption } {
  const ordered = [...events].sort((a, b) => a.seq - b.seq);
  const deltas: Array<{ t: number; delta: number }> = [];
  const hasExplicitQueued = ordered.some((ev) => ev.type === "charge.queued");

  if (hasExplicitQueued) {
    for (const ev of ordered) {
      if (ev.type === "charge.queued") {
        deltas.push({ t: ev.payload.queued_at_min, delta: 1 });
      } else if (ev.type === "charge.started") {
        if (ev.payload.wait_min > 0) {
          deltas.push({ t: ev.payload.start_min, delta: -1 });
        }
      } else if (ev.type === "charge.cancelled") {
        deltas.push({ t: ev.payload.cancelled_at_min, delta: -1 });
      }
    }
  } else {
    for (const ev of ordered) {
      if (ev.type === "charge.started" && ev.payload.wait_min > 1e-6) {
        const arrive = Math.max(0, ev.payload.start_min - ev.payload.wait_min);
        deltas.push({ t: arrive, delta: 1 });
        deltas.push({ t: ev.payload.start_min, delta: -1 });
      }
    }
  }

  deltas.sort((a, b) => (a.t !== b.t ? a.t - b.t : a.delta - b.delta));
  const points: Array<[number, number]> = [[0, 0]];
  let count = 0;
  for (const item of deltas) {
    count = Math.max(0, count + item.delta);
    points.push([Number(item.t.toFixed(2)), count]);
  }
  const endT = Math.max(60, shiftLengthMin);
  if (points[points.length - 1]![0] < endT) {
    points.push([endT, count]);
  }

  const option: echarts.EChartsCoreOption = {
    tooltip: { trigger: "axis" },
    grid: { left: 48, right: 28, top: 28, bottom: 28 },
    xAxis: { type: "value", min: 0, max: endT, name: "分钟" },
    yAxis: { type: "value", min: 0, minInterval: 1, name: "排队车辆数" },
    series: [
      {
        name: "等待充电车辆数",
        type: "line",
        step: "end",
        showSymbol: false,
        lineStyle: { color: "#D97706", width: 2 },
        areaStyle: { color: "rgba(217, 119, 6, 0.14)" },
        data: points,
      },
    ],
  };

  return { points, option };
}

/** Build multi-vehicle SOC trajectory chart strictly from event logs. */
export function buildMultiVehicleSocOption(
  events: readonly SimEvent[],
  state: WorldState,
  shiftLengthMin: number,
): { vehicleIds: string[]; option: echarts.EChartsCoreOption } {
  const byVehicle = new Map<string, Array<[number, number]>>();
  const ordered = [...events].sort((a, b) => a.seq - b.seq);

  const pushPoint = (vid: string, t: number, soc: number) => {
    const arr = byVehicle.get(vid) ?? [];
    arr.push([Number(t.toFixed(2)), Number(soc.toFixed(2))]);
    byVehicle.set(vid, arr);
  };

  for (const ev of ordered) {
    if (ev.type === "vehicle.idle") {
      pushPoint(ev.payload.vehicle_id, ev.payload.since_min, ev.payload.soc_pct);
    } else if (ev.type === "vehicle.departed") {
      pushPoint(ev.payload.vehicle_id, ev.payload.depart_min, ev.payload.soc_pct);
    } else if (ev.type === "vehicle.arrived") {
      pushPoint(ev.payload.vehicle_id, ev.payload.arrive_min, ev.payload.soc_pct);
    } else if (ev.type === "charge.started") {
      pushPoint(ev.payload.vehicle_id, ev.payload.start_min, ev.payload.soc_before_pct);
    } else if (ev.type === "charge.ended") {
      pushPoint(ev.payload.vehicle_id, ev.payload.end_min, ev.payload.soc_after_pct);
    }
  }

  for (const [vid, veh] of Object.entries(state.vehicles)) {
    if (!byVehicle.has(vid) && !veh.socUnknown) {
      pushPoint(vid, state.simTimeMin, veh.socPct);
    }
  }

  const vehicleIds = [...byVehicle.keys()].sort();
  const maxX = Math.max(60, shiftLengthMin, state.simTimeMin);

  const option: echarts.EChartsCoreOption = {
    tooltip: { trigger: "axis" },
    legend: { type: "scroll", top: 2 },
    grid: { left: 52, right: 28, top: 34, bottom: 28 },
    xAxis: { type: "value", min: 0, max: maxX, name: "分钟" },
    yAxis: { type: "value", min: 0, max: 100, name: "剩余电量 (%)" },
    series: vehicleIds.map((vid, idx) => ({
      name: vid,
      type: "line",
      showSymbol: false,
      data: byVehicle.get(vid) ?? [],
      ...(idx === 0
        ? {
            markLine: {
              silent: true,
              symbol: "none",
              data: [
                {
                  yAxis: 20,
                  lineStyle: { color: "#DC2626", type: "dashed" },
                  label: { formatter: "安全余量参考线 20%" },
                },
              ],
            },
          }
        : {}),
    })),
  };

  return { vehicleIds, option };
}
