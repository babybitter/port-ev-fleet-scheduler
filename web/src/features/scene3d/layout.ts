import type { V3 } from "./parts";

export const SCENE_SCALE = 20;
export const KM_CENTER_X = 0.975;
export const KM_CENTER_Y = 0.75;

export interface LayoutNodeInput {
  node_id: string;
  grid_row: number;
  grid_col: number;
  x_km: number;
  y_km: number;
  zone_type: "yard" | "transfer";
}

export interface LayoutEdgeInput {
  edge_id: string;
  from_node: string;
  to_node: string;
  distance_km: number;
  traffic_factor?: number;
}

export interface LayoutChargerInput {
  charger_id: string;
  node_id: string;
  power_kw: number;
}

export interface ScenarioLayoutInput {
  scenarioId?: string;
  nodes: readonly LayoutNodeInput[];
  edges: readonly LayoutEdgeInput[];
  chargers: readonly LayoutChargerInput[];
}

export interface PortNode3D {
  nodeId: string;
  gridRow: number;
  gridCol: number;
  xKm: number;
  yKm: number;
  zoneType: "yard" | "transfer";
  pos: V3;
}

export interface PortEdge3D {
  edgeId: string;
  fromNode: string;
  toNode: string;
  fromPos: V3;
  toPos: V3;
  length: number;
  angleY: number;
  distanceKm: number;
  trafficFactor: number;
}

export interface PortCharger3D {
  chargerId: string;
  nodeId: string;
  pos: V3;
  bayPos: V3;
  powerKw: number;
}

export interface CameraFocusPreset {
  key: string;
  label: string;
  target: V3;
  zoom: number;
}

export interface PortLayout3D {
  scenarioId: string;
  nodes: readonly PortNode3D[];
  nodeMap: Readonly<Record<string, PortNode3D>>;
  edges: readonly PortEdge3D[];
  chargers: readonly PortCharger3D[];
  bounds: { minX: number; maxX: number; minZ: number; maxZ: number };
}

/** Format a compact display label for a charger while preserving its full canonical ID. */
export function shortChargerLabel(chargerId: string): string {
  const match = /^S\d+-(.+)$/.exec(chargerId);
  return match ? match[1]! : chargerId;
}

/** Default 12-node, 17-edge, 3-charger topology matching `docs/数据集` (S003 geometry). */
export const DEFAULT_SCENARIO_LAYOUT: ScenarioLayoutInput = {
  scenarioId: "DEFAULT",
  nodes: [
    { node_id: "N00", grid_row: 0, grid_col: 0, x_km: 0.0, y_km: 0.0, zone_type: "yard" },
    { node_id: "N01", grid_row: 0, grid_col: 1, x_km: 0.65, y_km: 0.0, zone_type: "transfer" },
    { node_id: "N02", grid_row: 0, grid_col: 2, x_km: 1.3, y_km: 0.0, zone_type: "transfer" },
    { node_id: "N03", grid_row: 0, grid_col: 3, x_km: 1.95, y_km: 0.0, zone_type: "yard" },
    { node_id: "N04", grid_row: 1, grid_col: 0, x_km: 0.0, y_km: 0.75, zone_type: "transfer" },
    { node_id: "N05", grid_row: 1, grid_col: 1, x_km: 0.65, y_km: 0.75, zone_type: "transfer" },
    { node_id: "N06", grid_row: 1, grid_col: 2, x_km: 1.3, y_km: 0.75, zone_type: "yard" },
    { node_id: "N07", grid_row: 1, grid_col: 3, x_km: 1.95, y_km: 0.75, zone_type: "transfer" },
    { node_id: "N08", grid_row: 2, grid_col: 0, x_km: 0.0, y_km: 1.5, zone_type: "transfer" },
    { node_id: "N09", grid_row: 2, grid_col: 1, x_km: 0.65, y_km: 1.5, zone_type: "yard" },
    { node_id: "N10", grid_row: 2, grid_col: 2, x_km: 1.3, y_km: 1.5, zone_type: "transfer" },
    { node_id: "N11", grid_row: 2, grid_col: 3, x_km: 1.95, y_km: 1.5, zone_type: "transfer" },
  ],
  edges: [
    { edge_id: "E01", from_node: "N00", to_node: "N01", distance_km: 0.65 },
    { edge_id: "E02", from_node: "N00", to_node: "N04", distance_km: 0.75 },
    { edge_id: "E03", from_node: "N01", to_node: "N02", distance_km: 0.65 },
    { edge_id: "E04", from_node: "N01", to_node: "N05", distance_km: 0.75 },
    { edge_id: "E05", from_node: "N02", to_node: "N03", distance_km: 0.65 },
    { edge_id: "E06", from_node: "N02", to_node: "N06", distance_km: 0.75 },
    { edge_id: "E07", from_node: "N03", to_node: "N07", distance_km: 0.75 },
    { edge_id: "E08", from_node: "N04", to_node: "N05", distance_km: 0.65 },
    { edge_id: "E09", from_node: "N04", to_node: "N08", distance_km: 0.75 },
    { edge_id: "E10", from_node: "N05", to_node: "N06", distance_km: 0.65 },
    { edge_id: "E11", from_node: "N05", to_node: "N09", distance_km: 0.75 },
    { edge_id: "E12", from_node: "N06", to_node: "N07", distance_km: 0.65 },
    { edge_id: "E13", from_node: "N06", to_node: "N10", distance_km: 0.75 },
    { edge_id: "E14", from_node: "N07", to_node: "N11", distance_km: 0.75 },
    { edge_id: "E15", from_node: "N08", to_node: "N09", distance_km: 0.65 },
    { edge_id: "E16", from_node: "N09", to_node: "N10", distance_km: 0.65 },
    { edge_id: "E17", from_node: "N10", to_node: "N11", distance_km: 0.65 },
  ],
  chargers: [
    { charger_id: "C01", node_id: "N00", power_kw: 60 },
    { charger_id: "C02", node_id: "N06", power_kw: 60 },
    { charger_id: "C03", node_id: "N11", power_kw: 60 },
  ],
};

export function toSceneCoords(xKm: number, yKm: number): V3 {
  return [(xKm - KM_CENTER_X) * SCENE_SCALE, 0, (yKm - KM_CENTER_Y) * SCENE_SCALE];
}

export function buildPortLayout(
  input: ScenarioLayoutInput = DEFAULT_SCENARIO_LAYOUT,
): PortLayout3D {
  const nodes: PortNode3D[] = input.nodes.map((n) => ({
    nodeId: n.node_id,
    gridRow: n.grid_row,
    gridCol: n.grid_col,
    xKm: n.x_km,
    yKm: n.y_km,
    zoneType: n.zone_type,
    pos: toSceneCoords(n.x_km, n.y_km),
  }));

  const nodeMap: Record<string, PortNode3D> = {};
  let minX = Infinity;
  let maxX = -Infinity;
  let minZ = Infinity;
  let maxZ = -Infinity;

  for (const node of nodes) {
    nodeMap[node.nodeId] = node;
    minX = Math.min(minX, node.pos[0]);
    maxX = Math.max(maxX, node.pos[0]);
    minZ = Math.min(minZ, node.pos[2]);
    maxZ = Math.max(maxZ, node.pos[2]);
  }

  if (!Number.isFinite(minX)) {
    minX = -20;
    maxX = 20;
    minZ = -15;
    maxZ = 15;
  }

  const edges: PortEdge3D[] = [];
  for (const e of input.edges) {
    const from = nodeMap[e.from_node];
    const to = nodeMap[e.to_node];
    if (!from || !to) continue;
    const dx = to.pos[0] - from.pos[0];
    const dz = to.pos[2] - from.pos[2];
    const length = Math.hypot(dx, dz);
    edges.push({
      edgeId: e.edge_id,
      fromNode: e.from_node,
      toNode: e.to_node,
      fromPos: from.pos,
      toPos: to.pos,
      length,
      angleY: Math.atan2(dx, dz),
      distanceKm: e.distance_km,
      trafficFactor: e.traffic_factor ?? 1.0,
    });
  }

  const chargers: PortCharger3D[] = [];
  for (const c of input.chargers) {
    const node = nodeMap[c.node_id];
    const anchor: V3 = node ? node.pos : [0, 0, 0];
    // Offset charger bay slightly off the intersection center onto its own pad.
    const offsetX = anchor[0] <= 0 ? -2.8 : 2.8;
    const offsetZ = anchor[2] <= 0 ? 2.4 : -2.4;
    const bayPos: V3 = [anchor[0] + offsetX, 0, anchor[2] + offsetZ];
    chargers.push({
      chargerId: c.charger_id,
      nodeId: c.node_id,
      pos: [bayPos[0] + (offsetX < 0 ? -1.4 : 1.4), 0, bayPos[2]],
      bayPos,
      powerKw: c.power_kw,
    });
  }

  return {
    scenarioId: input.scenarioId ?? "DEFAULT",
    nodes,
    nodeMap,
    edges,
    chargers,
    bounds: { minX, maxX, minZ, maxZ },
  };
}

export function nodePosition(layout: PortLayout3D, nodeId: string): V3 {
  return layout.nodeMap[nodeId]?.pos ?? [0, 0, 0];
}

/**
 * Compute an orthographic overview zoom that fits the 12-node topology, charger pads,
 * quay cranes, and labels inside the available CSS pixel viewport.
 */
export function computeOverviewZoom(
  layout: PortLayout3D,
  viewportWidth: number,
  viewportHeight: number,
  toolbarTopPx = 48,
): number {
  if (viewportWidth <= 0 || viewportHeight <= 0) {
    return 12;
  }

  let minX = layout.bounds.minX;
  let maxX = layout.bounds.maxX;
  let minZ = layout.bounds.minZ;
  let maxZ = layout.bounds.maxZ;
  for (const ch of layout.chargers) {
    minX = Math.min(minX, ch.pos[0], ch.bayPos[0]);
    maxX = Math.max(maxX, ch.pos[0], ch.bayPos[0]);
    minZ = Math.min(minZ, ch.pos[2], ch.bayPos[2]);
    maxZ = Math.max(maxZ, ch.pos[2], ch.bayPos[2]);
  }

  // Include padding for road margins, quay cranes on the north berth (-Z), and overhead labels.
  const x0 = minX - 3.6;
  const x1 = maxX + 3.6;
  const z0 = minZ - 4.4;
  const z1 = maxZ + 3.2;
  const y0 = 0;
  const y1 = 7.2;
  const cx = (layout.bounds.minX + layout.bounds.maxX) / 2;
  const cz = (layout.bounds.minZ + layout.bounds.maxZ) / 2;

  // Orthographic camera offset is [24, 34, 32], so view direction is normalize([-24, -34, -32]).
  const len = Math.hypot(24, 34, 32);
  const dx = -24 / len;
  const dy = -34 / len;
  const dz = -32 / len;
  // right = normalize(cross(dir, up)) where up = (0, 1, 0) => (-dz, 0, dx)
  const rLen = Math.hypot(-dz, dx) || 1;
  const rx = -dz / rLen;
  const rz = dx / rLen;
  // camUp = cross(right, dir)
  const ux = -rz * dy;
  const uy = rz * dx - rx * dz;
  const uz = rx * dy;

  let minU = Infinity;
  let maxU = -Infinity;
  let minV = Infinity;
  let maxV = -Infinity;
  for (const px of [x0, x1]) {
    for (const py of [y0, y1]) {
      for (const pz of [z0, z1]) {
        const relX = px - cx;
        const relZ = pz - cz;
        const u = relX * rx + relZ * rz;
        const v = relX * ux + py * uy + relZ * uz;
        minU = Math.min(minU, u);
        maxU = Math.max(maxU, u);
        minV = Math.min(minV, v);
        maxV = Math.max(maxV, v);
      }
    }
  }

  const spanU = Math.max(10, maxU - minU);
  const spanV = Math.max(10, maxV - minV);
  const availW = Math.max(120, viewportWidth - 28);
  const availH = Math.max(100, viewportHeight - Math.max(40, toolbarTopPx) - 18);
  const zoom = Math.min(availW / spanU, availH / spanV);
  return Math.max(4, Math.min(24, Number(zoom.toFixed(2))));
}

export function buildCameraPresets(
  layout: PortLayout3D,
  selectedVehicle?: { vehicleId: string; nodeId: string } | null,
): CameraFocusPreset[] {
  const cx = (layout.bounds.minX + layout.bounds.maxX) / 2;
  const cz = (layout.bounds.minZ + layout.bounds.maxZ) / 2;

  let chargerCx = cx;
  let chargerCz = cz;
  if (layout.chargers.length > 0) {
    chargerCx = layout.chargers.reduce((sum, ch) => sum + ch.bayPos[0], 0) / layout.chargers.length;
    chargerCz = layout.chargers.reduce((sum, ch) => sum + ch.bayPos[2], 0) / layout.chargers.length;
  }

  const presets: CameraFocusPreset[] = [
    { key: "overview", label: "全局概览", target: [cx, 0, cz], zoom: 16 },
    { key: "chargers", label: "充电站区", target: [chargerCx, 0, chargerCz], zoom: 20 },
  ];

  for (const charger of layout.chargers) {
    presets.push({
      key: `charger:${charger.chargerId}`,
      label: `${shortChargerLabel(charger.chargerId)} (${charger.nodeId})`,
      target: [charger.bayPos[0], 0, charger.bayPos[2]],
      zoom: 38,
    });
  }

  if (selectedVehicle) {
    const p = nodePosition(layout, selectedVehicle.nodeId);
    presets.push({
      key: `vehicle:${selectedVehicle.vehicleId}`,
      label: `车辆 ${selectedVehicle.vehicleId}`,
      target: [p[0], 0, p[2]],
      zoom: 44,
    });
  }

  return presets;
}
