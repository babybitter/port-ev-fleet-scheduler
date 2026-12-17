// Ported and adapted from PortDB (优秀开源项目/PortDB/frontend/src/models.tsx), Apache-2.0.
// Manages adaptive quality tiers and DPR cap (<= 1.5) independently of React renders.

import { useSyncExternalStore } from "react";

export type QualityTier = 0 | 1 | 2;

export const MAX_DPR = 1.5;

export interface SceneViewState {
  quality: QualityTier;
  detail: boolean;
}

const state: SceneViewState = {
  quality: 2,
  detail: false,
};

const listeners = new Set<() => void>();

export function getSceneViewState(): SceneViewState {
  return state;
}

export function setSceneView(patch: Partial<SceneViewState>): void {
  let changed = false;
  if (patch.quality !== undefined && patch.quality !== state.quality) {
    state.quality = patch.quality;
    changed = true;
  }
  if (patch.detail !== undefined && patch.detail !== state.detail) {
    state.detail = patch.detail;
    changed = true;
  }
  if (changed) {
    for (const listener of listeners) {
      listener();
    }
  }
}

export function clampQuality(value: number): QualityTier {
  if (value <= 0) return 0;
  if (value >= 2) return 2;
  return 1;
}

export function stepQualityDown(): QualityTier {
  const next = clampQuality(state.quality - 1);
  setSceneView({ quality: next });
  return next;
}

export function stepQualityUp(): QualityTier {
  const next = clampQuality(state.quality + 1);
  setSceneView({ quality: next });
  return next;
}

/** Cap pixel ratio at 1.5 on high tier and 1.0 on medium/low tiers. */
export function dprForQuality(quality: QualityTier, devicePixelRatio = 1): number {
  if (quality < 2) {
    return 1;
  }
  const dpr = Number.isFinite(devicePixelRatio) && devicePixelRatio > 0 ? devicePixelRatio : 1;
  return Math.min(MAX_DPR, dpr);
}

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};

export function useQuality(): QualityTier {
  return useSyncExternalStore(subscribe, () => state.quality);
}

export function useDetail(): boolean {
  return useSyncExternalStore(subscribe, () => state.detail);
}

export const QUALITY_LABELS: Record<QualityTier, string> = {
  0: "流畅 (无阴影)",
  1: "均衡 (512 阴影)",
  2: "高画质 (1024 阴影 · 1.5x DPR)",
};
