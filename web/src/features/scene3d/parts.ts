// Ported and adapted from PortDB (优秀开源项目/PortDB/frontend/src/parts.ts), Apache-2.0.
// Builds a model as a single vertex-colored BufferGeometry to minimize WebGL draw calls.

import * as THREE from "three";
import { mergeGeometries } from "three/examples/jsm/utils/BufferGeometryUtils.js";

export type V3 = [number, number, number];

export const SCENE_COLORS = {
  table: "#F4F1EA",
  land: "#E9E3D6",
  apron: "#DCD6CA",
  water: "#A2D2DF",
  waterDeep: "#86BFD0",
  asphalt: "#5E6280",
  lane: "#6B6F8C",
  padYard: "#D8F3DC",
  padTransfer: "#DCE7F5",
  padCharger: "#D7EFEA",
  marking: "#F4F1EA",
  rail: "#5B5B66",
  qc: "#8DB3C9",
  steel: "#4A4E69",
  ivory: "#FFFDF9",
  glass: "#2B2D42",
  hub: "#B8BCC8",
  amber: "#F4A261",
  chargerBody: "#2E86AB",
  chargerAccent: "#1ABC9C",
  chargerAvailable: "#27AE60",
  chargerOccupied: "#0EA5E9",
  chargerOutage: "#E74C3C",
  chargerStale: "#95A5A6",
  containers: ["#94A89A", "#A3A9B5", "#81B29A", "#6C8EAD", "#E9C46A", "#E07A5F"] as const,
} as const;

export const MAT = new THREE.MeshStandardMaterial({
  vertexColors: true,
  roughness: 0.72,
  metalness: 0.04,
});

export const GLASS = new THREE.MeshStandardMaterial({
  vertexColors: true,
  roughness: 0.15,
  metalness: 0.3,
});

export const GLOW = new THREE.MeshBasicMaterial({
  vertexColors: true,
  toneMapped: false,
});

const UP = new THREE.Vector3(0, 1, 0);
const tmpColor = new THREE.Color();

export class Parts {
  private list: THREE.BufferGeometry[] = [];

  get count(): number {
    return this.list.length;
  }

  add(g: THREE.BufferGeometry, color: string): this {
    const flat = g.index ? g.toNonIndexed() : g;
    if (flat !== g) {
      g.dispose();
    }
    flat.deleteAttribute("uv");
    tmpColor.set(color);
    const pos = flat.attributes.position;
    if (pos !== undefined) {
      const n = pos.count;
      const c = new Float32Array(n * 3);
      for (let i = 0; i < n; i++) {
        c[i * 3] = tmpColor.r;
        c[i * 3 + 1] = tmpColor.g;
        c[i * 3 + 2] = tmpColor.b;
      }
      flat.setAttribute("color", new THREE.BufferAttribute(c, 3));
    }
    this.list.push(flat);
    return this;
  }

  box(size: V3, at: V3, color: string, rotY = 0): this {
    const g = new THREE.BoxGeometry(size[0], size[1], size[2]);
    if (rotY !== 0) {
      g.rotateY(rotY);
    }
    g.translate(at[0], at[1], at[2]);
    return this.add(g, color);
  }

  /** Cylinder oriented along x, y, or z axis. */
  cyl(
    r: number,
    h: number,
    at: V3,
    color: string,
    axis: "x" | "y" | "z" = "y",
    seg = 10,
    rTop = r,
  ): this {
    const g = new THREE.CylinderGeometry(rTop, r, h, seg);
    if (axis === "x") {
      g.rotateZ(Math.PI / 2);
    } else if (axis === "z") {
      g.rotateX(Math.PI / 2);
    }
    g.translate(at[0], at[1], at[2]);
    return this.add(g, color);
  }

  cone(r: number, h: number, at: V3, color: string, seg = 7): this {
    const g = new THREE.ConeGeometry(r, h, seg);
    g.translate(at[0], at[1], at[2]);
    return this.add(g, color);
  }

  /** Round bar connecting points a and b. */
  rod(a: V3, b: V3, r: number, color: string, seg = 6): this {
    const va = new THREE.Vector3(a[0], a[1], a[2]);
    const dir = new THREE.Vector3(b[0], b[1], b[2]).sub(va);
    const len = dir.length();
    if (len < 1e-6) {
      return this;
    }
    const g = new THREE.CylinderGeometry(r, r, len, seg);
    g.applyQuaternion(new THREE.Quaternion().setFromUnitVectors(UP, dir.clone().normalize()));
    g.translate(va.x + dir.x / 2, va.y + dir.y / 2, va.z + dir.z / 2);
    return this.add(g, color);
  }

  build(): THREE.BufferGeometry {
    if (this.list.length === 0) {
      const empty = new THREE.BufferGeometry();
      empty.computeBoundingSphere();
      return empty;
    }
    const merged = mergeGeometries(this.list, false) ?? new THREE.BufferGeometry();
    for (const part of this.list) {
      part.dispose();
    }
    this.list = [];
    merged.computeBoundingSphere();
    return merged;
  }
}
