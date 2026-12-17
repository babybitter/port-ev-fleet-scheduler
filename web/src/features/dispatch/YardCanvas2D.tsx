// Ported and adapted from port-logic (优秀开源项目/port-logic/frontend/src/YardCanvas.tsx), Apache-2.0.
// Interactive 2D port road network and fleet situation view mapped from scenario topology and WorldState.

import { Tag } from "antd";

import { DEFAULT_SCENARIO_LAYOUT } from "@/features/scene3d";
import { useWorldState, type VehicleWorld } from "@/features/world";
import type { Scenario } from "@/shared/api/client";

export interface YardCanvas2DProps {
  scenario?: Scenario | null;
  height?: number;
  selectedVehicleId?: string | null;
  onSelectVehicle?: (vehicleId: string) => void;
}

function vehicleColor(v: VehicleWorld): string {
  if (v.activity === "quarantined" || v.qualityStatus !== "valid") return "#9333EA";
  if (v.delayedUntilMin !== null && v.activity !== "moving_loaded") return "#DC2626";
  if (v.activity === "charging") return "#0EA5E9";
  if (v.activity === "moving_loaded") return "#2563EB";
  if (v.activity === "moving_empty" || v.movePurpose === "to_charger") return "#F59E0B";
  return "#475569";
}

/** Choose WCAG AA (>=4.5:1) foreground ink for light/bright vehicle fill colors (amber/sky). */
function vehicleTextColor(v: VehicleWorld): string {
  if (v.activity === "quarantined" || v.qualityStatus !== "valid") return "#FFFFFF";
  if (v.delayedUntilMin !== null && v.activity !== "moving_loaded") return "#FFFFFF";
  if (v.activity === "charging") return "#0F172A";
  if (v.activity === "moving_loaded") return "#FFFFFF";
  if (v.activity === "moving_empty" || v.movePurpose === "to_charger") return "#0F172A";
  return "#FFFFFF";
}

function vehicleStateBadgeText(v: VehicleWorld): string {
  if (v.activity === "quarantined" || v.qualityStatus !== "valid") return "隔";
  if (v.delayedUntilMin !== null && v.activity !== "moving_loaded") return "延";
  if (v.activity === "charging") return "充";
  if (v.activity === "moving_loaded") return "载";
  if (v.activity === "moving_empty" || v.movePurpose === "to_charger") return "空";
  return "闲";
}

function interpolate2D(
  v: VehicleWorld,
  simTimeMin: number,
  nodeMap: Map<string, { x: number; y: number }>,
): { x: number; y: number } {
  const fallback = nodeMap.get(v.nodeId ?? "N00") ?? { x: 0, y: 0 };
  if (!v.path || v.path.length < 2 || v.moveT0 === null || v.moveT1 === null) {
    return fallback;
  }
  const span = v.moveT1 - v.moveT0;
  if (span <= 1e-6) return nodeMap.get(v.path[v.path.length - 1]!) ?? fallback;
  const u = Math.max(0, Math.min(1, (simTimeMin - v.moveT0) / span));
  const segCount = v.path.length - 1;
  const scaled = u * segCount;
  const idx = Math.min(segCount - 1, Math.floor(scaled));
  const local = scaled - idx;
  const a = nodeMap.get(v.path[idx]!) ?? fallback;
  const b = nodeMap.get(v.path[idx + 1]!) ?? fallback;
  return { x: a.x + (b.x - a.x) * local, y: a.y + (b.y - a.y) * local };
}

export function YardCanvas2D({
  scenario,
  height = 400,
  selectedVehicleId = null,
  onSelectVehicle,
}: YardCanvas2DProps) {
  const world = useWorldState();
  const rawNodes = scenario?.nodes ?? DEFAULT_SCENARIO_LAYOUT.nodes;
  const nodes: Array<{ id: string; x: number; y: number; zoneType: string }> = rawNodes.map(
    (n) => ({
      id: n.node_id,
      x: n.x_km,
      y: n.y_km,
      zoneType: n.zone_type,
    }),
  );

  const rawEdges = scenario?.edges ?? DEFAULT_SCENARIO_LAYOUT.edges;
  const edges = rawEdges.map((e) => ({ id: e.edge_id, from: e.from_node, to: e.to_node }));

  const rawChargers = scenario?.chargers ?? DEFAULT_SCENARIO_LAYOUT.chargers;
  const chargers = rawChargers.map((c) => ({ id: c.charger_id, nodeId: c.node_id }));

  const maxX = Math.max(1, ...nodes.map((n) => n.x));
  const maxY = Math.max(1, ...nodes.map((n) => n.y));
  const padX = 56;
  const padY = 44;
  const vbW = 720;
  const vbH = 380;

  const project = (xKm: number, yKm: number) => ({
    sx: padX + (xKm / maxX) * (vbW - 2 * padX),
    sy: padY + (yKm / maxY) * (vbH - 2 * padY),
  });

  const nodeCoords = new Map(nodes.map((n) => [n.id, project(n.x, n.y)]));
  const rawCoords = new Map(nodes.map((n) => [n.id, { x: n.x, y: n.y }]));

  const vehicles = Object.values(world.vehicles).sort((a, b) =>
    a.vehicleId.localeCompare(b.vehicleId),
  );
  const stackAtNode = new Map<string, number>();

  return (
    <div
      data-testid="yard-canvas-2d"
      style={{
        height,
        display: "flex",
        flexDirection: "column",
        justifyContent: "space-between",
        background: "#F8FAFC",
        borderRadius: 6,
        border: "1px solid #E2E8F0",
        padding: 8,
      }}
    >
      <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
        <Tag color="blue">载货行驶</Tag>
        <Tag color="gold">空驶 / 赴充</Tag>
        <Tag color="cyan">充电中</Tag>
        <Tag color="purple">数据隔离</Tag>
        <Tag color="red">临时延误</Tag>
        <span style={{ marginLeft: "auto", fontSize: 12, color: "#64748B" }}>
          当前时刻 {world.simTimeMin.toFixed(1)} 分钟 · {vehicles.length} 辆集卡
        </span>
      </div>

      <svg
        viewBox={`0 0 ${vbW} ${vbH}`}
        style={{ width: "100%", height: height - 46, display: "block" }}
        role="img"
        aria-label="港区二维路网平面图"
      >
        {edges.map((e) => {
          const a = nodeCoords.get(e.from);
          const b = nodeCoords.get(e.to);
          if (!a || !b) return null;
          return (
            <line
              key={e.id}
              x1={a.sx}
              y1={a.sy}
              x2={b.sx}
              y2={b.sy}
              stroke="#CBD5E1"
              strokeWidth={3}
              strokeLinecap="round"
            />
          );
        })}

        {nodes.map((n) => {
          const pt = nodeCoords.get(n.id);
          if (!pt) return null;
          const isTransfer = n.zoneType === "transfer";
          return (
            <g key={n.id}>
              <rect
                x={pt.sx - 14}
                y={pt.sy - 11}
                width={28}
                height={22}
                rx={5}
                fill={isTransfer ? "#DBEAFE" : "#E2E8F0"}
                stroke={isTransfer ? "#2563EB" : "#64748B"}
                strokeWidth={1.5}
              />
              <text
                x={pt.sx}
                y={pt.sy + 4}
                textAnchor="middle"
                fontSize={10}
                fontWeight={600}
                fill="#0F172A"
              >
                {n.id}
              </text>
            </g>
          );
        })}

        {chargers.map((c) => {
          const pt = nodeCoords.get(c.nodeId);
          if (!pt) return null;
          const live = world.chargers[c.id];
          const outage = live?.status === "out_of_service";
          const busy = live?.status === "occupied";
          const stale = live?.status === "stale";
          const unknown = live === undefined;
          const fill = unknown
            ? "#E2E8F0"
            : outage
              ? "#FEE2E2"
              : busy
                ? "#E0F2FE"
                : stale
                  ? "#FEF3C7"
                  : "#DCFCE7";
          const stroke = unknown
            ? "#64748B"
            : outage
              ? "#DC2626"
              : busy
                ? "#0284C7"
                : stale
                  ? "#D97706"
                  : "#16A34A";
          const dash = unknown ? "2 2" : stale ? "3 2" : undefined;
          const statusLabel = unknown
            ? "状态未知"
            : outage
              ? "停运"
              : busy
                ? "充电占用"
                : stale
                  ? "状态过期"
                  : "空闲可用";
          return (
            <g key={c.id} data-charger-status={live?.status ?? "unknown"}>
              <title>{`${c.id} (${statusLabel})`}</title>
              <circle
                cx={pt.sx + 20}
                cy={pt.sy - 14}
                r={8}
                fill={fill}
                stroke={stroke}
                strokeWidth={1.5}
                strokeDasharray={dash}
              />
              <text
                x={pt.sx + 20}
                y={pt.sy - 11}
                textAnchor="middle"
                fontSize={8}
                fontWeight={700}
                fill="#0F172A"
              >
                {c.id}
              </text>
            </g>
          );
        })}

        {vehicles.map((v) => {
          const posKm = interpolate2D(v, world.simTimeMin, rawCoords);
          const pt = project(posKm.x, posKm.y);
          const isMoving = v.path && v.path.length >= 2 && v.moveT0 !== null;
          let ox = 0;
          let oy = 18;
          if (!isMoving) {
            const key = v.nodeId ?? "N00";
            const idx = stackAtNode.get(key) ?? 0;
            stackAtNode.set(key, idx + 1);
            ox = ((idx % 4) - 1.5) * 22;
            oy = 20 + Math.floor(idx / 4) * 18;
          }
          const cx = pt.sx + ox;
          const cy = pt.sy + oy;
          const selected = selectedVehicleId === v.vehicleId;
          const socText = v.socUnknown ? "电量未知" : `${v.socPct.toFixed(0)}%`;
          const stateCode = vehicleStateBadgeText(v);
          const ariaDesc = `${v.vehicleId}，状态 ${stateCode}，剩余电量 ${socText}`;
          return (
            <g
              key={v.vehicleId}
              className="yard-vehicle-node"
              data-vehicle-id={v.vehicleId}
              role={onSelectVehicle ? "button" : undefined}
              tabIndex={onSelectVehicle ? 0 : undefined}
              aria-label={onSelectVehicle ? ariaDesc : undefined}
              style={{ cursor: onSelectVehicle ? "pointer" : "default" }}
              onClick={() => onSelectVehicle?.(v.vehicleId)}
              onKeyDown={(e) => {
                if (onSelectVehicle && (e.key === "Enter" || e.key === " ")) {
                  e.preventDefault();
                  onSelectVehicle(v.vehicleId);
                }
              }}
            >
              <title>{ariaDesc}</title>
              <circle
                cx={cx}
                cy={cy}
                r={selected ? 11 : 9}
                fill={vehicleColor(v)}
                stroke={selected ? "#0F172A" : "#FFFFFF"}
                strokeWidth={selected ? 2.5 : 1.5}
              />
              <text
                x={cx}
                y={cy + 2.8}
                textAnchor="middle"
                fontSize={7.5}
                fontWeight={700}
                fill={vehicleTextColor(v)}
              >
                {v.vehicleId.replace("V", "")}
              </text>
              <text x={cx} y={cy + 16} textAnchor="middle" fontSize={8} fill="#334155">
                {socText}·{stateCode}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
