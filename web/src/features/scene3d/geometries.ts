// Ported and adapted from PortDB (优秀开源项目/PortDB/frontend/src/{models.tsx,scene.tsx}), Apache-2.0.
// Procedural merged BufferGeometries & instanced prop matrices for the 12-node port road network.

import * as THREE from "three";

import type { PortLayout3D } from "./layout";
import { Parts, SCENE_COLORS, type V3 } from "./parts";

export interface InstanceTransform {
  pos: V3;
  rotY: number;
  scale: V3;
  color?: string;
}

export const ROAD_WIDTH = 2.4;
export const APRON_Z = -19.5;
export const APRON_DEPTH = 6.0;

/**
 * Merged static ground geometry: asphalt roads along all 17 edges, 12 intersection pads,
 * charger bay spurs, berth apron, and quay crane rails.
 */
export function buildRoadNetworkGeometry(layout: PortLayout3D): THREE.BufferGeometry {
  const p = new Parts();
  const spanX = layout.bounds.maxX - layout.bounds.minX + 20;
  const centerX = (layout.bounds.minX + layout.bounds.maxX) / 2;

  // Berth apron along row 0 (quay side, z < -16.5) and crane rails
  p.box([spanX, 0.04, APRON_DEPTH], [centerX, 0.02, APRON_Z], SCENE_COLORS.apron);
  p.box([spanX - 4, 0.06, 0.14], [centerX, 0.05, APRON_Z - 1.6], SCENE_COLORS.rail);
  p.box([spanX - 4, 0.06, 0.14], [centerX, 0.05, APRON_Z + 1.4], SCENE_COLORS.rail);

  // 17 directed/bidirectional road segments
  for (const edge of layout.edges) {
    const mx = (edge.fromPos[0] + edge.toPos[0]) / 2;
    const mz = (edge.fromPos[2] + edge.toPos[2]) / 2;
    p.box(
      [ROAD_WIDTH, 0.04, edge.length + ROAD_WIDTH * 0.45],
      [mx, 0.02, mz],
      SCENE_COLORS.asphalt,
      edge.angleY,
    );
  }

  // 12 node intersection pads + zone color rings
  for (const node of layout.nodes) {
    const padColor = node.zoneType === "yard" ? SCENE_COLORS.padYard : SCENE_COLORS.padTransfer;
    p.box([ROAD_WIDTH + 1.2, 0.05, ROAD_WIDTH + 1.2], [node.pos[0], 0.025, node.pos[2]], padColor);
    p.box(
      [ROAD_WIDTH + 0.4, 0.06, ROAD_WIDTH + 0.4],
      [node.pos[0], 0.03, node.pos[2]],
      SCENE_COLORS.lane,
    );
  }

  // 3 charger bay pads + connector lanes to host node
  for (const ch of layout.chargers) {
    const host = layout.nodeMap[ch.nodeId]?.pos ?? [0, 0, 0];
    const mx = (host[0] + ch.bayPos[0]) / 2;
    const mz = (host[2] + ch.bayPos[2]) / 2;
    const dx = ch.bayPos[0] - host[0];
    const dz = ch.bayPos[2] - host[2];
    const spurLen = Math.hypot(dx, dz);
    p.box([1.5, 0.035, spurLen], [mx, 0.018, mz], SCENE_COLORS.lane, Math.atan2(dx, dz));
    p.box([3.2, 0.06, 2.4], [ch.bayPos[0], 0.03, ch.bayPos[2]], SCENE_COLORS.padCharger);
  }

  return p.build();
}

/** Instanced dashed center-line markings along all 17 edges. */
export function buildRoadMarkings(layout: PortLayout3D): InstanceTransform[] {
  const dashes: InstanceTransform[] = [];
  for (const edge of layout.edges) {
    const count = Math.max(2, Math.floor(edge.length / 2.2));
    for (let i = 1; i < count; i++) {
      const u = i / count;
      const x = edge.fromPos[0] + (edge.toPos[0] - edge.fromPos[0]) * u;
      const z = edge.fromPos[2] + (edge.toPos[2] - edge.fromPos[2]) * u;
      dashes.push({
        pos: [x, 0.048, z],
        rotY: edge.angleY,
        scale: [0.12, 0.01, 0.9],
      });
    }
  }
  return dashes;
}

/** Merged quay cranes, port control building, and yard light masts (one draw call). */
export function buildYardAndBerthGeometry(layout: PortLayout3D): THREE.BufferGeometry {
  const p = new Parts();

  // 3 stylized Quay Cranes along the berth apron (north edge, facing water at z < APRON_Z)
  const craneXs = [
    layout.bounds.minX + 6,
    (layout.bounds.minX + layout.bounds.maxX) / 2,
    layout.bounds.maxX - 6,
  ];
  for (const cx of craneXs) {
    const zSea = APRON_Z - 1.6;
    const zLand = APRON_Z + 1.4;
    // Four legs
    for (const dx of [-1.0, 1.0]) {
      p.rod([cx + dx, 0, zSea], [cx + dx * 0.75, 4.4, zSea + 0.5], 0.12, SCENE_COLORS.qc);
      p.rod([cx + dx, 0, zLand], [cx + dx * 0.75, 4.4, zLand - 0.5], 0.12, SCENE_COLORS.qc);
      p.rod([cx + dx, 1.5, zSea + 0.15], [cx + dx, 1.5, zLand - 0.15], 0.08, SCENE_COLORS.steel);
    }
    // Boom extending over the water + backreach over apron
    p.box([0.9, 0.35, 8.6], [cx, 4.4, APRON_Z - 1.8], SCENE_COLORS.qc);
    p.box([0.7, 0.45, 0.9], [cx, 4.05, APRON_Z - 2.6], SCENE_COLORS.amber);
    // Apex & forestay/backstay rods
    p.rod([cx - 0.6, 4.4, APRON_Z], [cx, 6.2, APRON_Z], 0.09, SCENE_COLORS.qc);
    p.rod([cx + 0.6, 4.4, APRON_Z], [cx, 6.2, APRON_Z], 0.09, SCENE_COLORS.qc);
    p.rod([cx, 6.2, APRON_Z], [cx, 4.5, APRON_Z - 5.6], 0.04, SCENE_COLORS.steel);
    p.rod([cx, 6.2, APRON_Z], [cx, 4.5, APRON_Z + 2.2], 0.04, SCENE_COLORS.steel);
  }

  // Port dispatch control tower on west edge
  const ctrlX = layout.bounds.minX - 6.5;
  p.box([4.2, 2.0, 3.2], [ctrlX, 1.0, 0], SCENE_COLORS.ivory);
  p.box([4.4, 0.15, 3.4], [ctrlX, 2.05, 0], SCENE_COLORS.steel);
  p.box([2.2, 1.0, 2.0], [ctrlX, 2.6, 0], SCENE_COLORS.glass);
  p.box([2.4, 0.12, 2.2], [ctrlX, 3.16, 0], SCENE_COLORS.amber);

  // High-mast lights at each yard node corner
  for (const node of layout.nodes) {
    if (node.zoneType !== "yard") continue;
    const lx = node.pos[0] + (node.gridCol >= 2 ? 2.4 : -2.4);
    const lz = node.pos[2] + (node.gridRow >= 2 ? 2.4 : -2.4);
    p.cyl(0.08, 4.5, [lx, 2.25, lz], SCENE_COLORS.hub, "y", 8, 0.05);
    p.box([0.7, 0.16, 0.4], [lx, 4.55, lz], "#FFF4D6");
  }

  return p.build();
}

/** Instanced decorative container stacks beside each yard node (`zoneType === "yard"`). */
export function buildYardContainerInstances(layout: PortLayout3D): InstanceTransform[] {
  const instances: InstanceTransform[] = [];
  let idx = 0;

  for (const node of layout.nodes) {
    if (node.zoneType !== "yard") continue;
    const sideX = node.gridCol <= 1 ? -4.2 : 4.2;
    const sideZ = node.gridRow === 0 ? 3.8 : -3.8;
    const baseX = node.pos[0] + sideX;
    const baseZ = node.pos[2] + sideZ;

    for (let bay = 0; bay < 3; bay++) {
      for (let row = 0; row < 2; row++) {
        const tiers = ((bay + row + node.gridCol) % 3) + 1;
        for (let tier = 0; tier < tiers; tier++) {
          const color = SCENE_COLORS.containers[idx % SCENE_COLORS.containers.length]!;
          instances.push({
            pos: [baseX + (bay - 1) * 1.4, 0.32 + tier * 0.64, baseZ + (row - 0.5) * 0.72],
            rotY: 0,
            scale: [1.26, 0.62, 0.58],
            color,
          });
          idx++;
        }
      }
    }
  }

  return instances;
}

/** Single reusable merged geometry for one EV charging station (canopy + twin pedestals). */
export function buildChargerStationGeometry(): THREE.BufferGeometry {
  const p = new Parts();
  // Concrete plinth + twin charger columns + overhead canopy
  p.box([1.1, 0.14, 1.8], [0, 0.07, 0], SCENE_COLORS.hub);
  p.box([0.45, 1.35, 0.45], [0, 0.75, -0.38], SCENE_COLORS.chargerBody);
  p.box([0.45, 1.35, 0.45], [0, 0.75, 0.38], SCENE_COLORS.chargerBody);
  p.box([0.48, 0.25, 0.36], [0, 1.05, -0.38], SCENE_COLORS.glass);
  p.box([0.48, 0.25, 0.36], [0, 1.05, 0.38], SCENE_COLORS.glass);
  // Canopy & charging connector boom
  p.cyl(0.08, 2.2, [-0.35, 1.1, 0], SCENE_COLORS.steel, "y", 8);
  p.box([2.2, 0.12, 2.4], [-0.9, 2.25, 0], SCENE_COLORS.ivory);
  p.box([2.24, 0.06, 2.44], [-0.9, 2.33, 0], SCENE_COLORS.chargerAccent);
  return p.build();
}
