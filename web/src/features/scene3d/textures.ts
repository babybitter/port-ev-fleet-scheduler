// Reusable, offline procedural CanvasTexture generators for existing port surfaces (water, paving, containers).
// Zero external network assets; all textures support mipmaps/anisotropy and explicit GPU disposal.

import * as THREE from "three";

export interface SceneTextureBundle {
  water: THREE.CanvasTexture | null;
  paving: THREE.CanvasTexture | null;
  containerCorrugation: THREE.CanvasTexture | null;
  roadGrain: THREE.CanvasTexture | null;
}

function configureRepeatingTexture(
  canvas: HTMLCanvasElement,
  repeatX: number,
  repeatY: number,
): THREE.CanvasTexture {
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(repeatX, repeatY);
  tex.generateMipmaps = true;
  tex.minFilter = THREE.LinearMipmapLinearFilter;
  tex.magFilter = THREE.LinearFilter;
  tex.anisotropy = 4;
  tex.needsUpdate = true;
  return tex;
}

/** Subtle seamless harbor water ripple pattern (256x256, mipmapped to avoid moiré). */
export function createWaterRippleTexture(): THREE.CanvasTexture | null {
  if (typeof document === "undefined") {
    return null;
  }
  const canvas = document.createElement("canvas");
  canvas.width = 256;
  canvas.height = 256;
  const ctx = canvas.getContext("2d");
  if (!ctx) {
    return null;
  }

  ctx.fillStyle = "#97C9D8";
  ctx.fillRect(0, 0, 256, 256);

  // Soft layered horizontal wave bands with periodic wrap seam continuity
  for (let y = 0; y < 256; y += 16) {
    ctx.fillStyle = y % 32 === 0 ? "rgba(255, 255, 255, 0.14)" : "rgba(18, 78, 102, 0.09)";
    ctx.beginPath();
    ctx.moveTo(0, y);
    for (let x = 0; x <= 256; x += 16) {
      const wave = Math.sin((x / 256) * Math.PI * 4 + y * 0.25) * 3.5;
      ctx.lineTo(x, y + wave);
    }
    ctx.lineTo(256, y + 8);
    ctx.lineTo(0, y + 8);
    ctx.closePath();
    ctx.fill();
  }

  // Subtle specular shimmer dashes
  ctx.fillStyle = "rgba(255, 255, 255, 0.22)";
  for (let i = 0; i < 24; i++) {
    const x = (i * 53) % 240;
    const y = (i * 37 + 6) % 248;
    ctx.fillRect(x, y, 18 + (i % 3) * 8, 2);
  }

  return configureRepeatingTexture(canvas, 10, 3);
}

/** Subtle concrete apron & yard paving seam grid texture (256x256). */
export function createPavingSeamTexture(): THREE.CanvasTexture | null {
  if (typeof document === "undefined") {
    return null;
  }
  const canvas = document.createElement("canvas");
  canvas.width = 256;
  canvas.height = 256;
  const ctx = canvas.getContext("2d");
  if (!ctx) {
    return null;
  }

  ctx.fillStyle = "#EFECE5";
  ctx.fillRect(0, 0, 256, 256);

  // Fine aggregate tonal variation (deterministic, no Math.random)
  for (let gx = 0; gx < 4; gx++) {
    for (let gy = 0; gy < 4; gy++) {
      const shade = (gx + gy) % 2 === 0 ? "rgba(255,255,255,0.16)" : "rgba(100,116,139,0.06)";
      ctx.fillStyle = shade;
      ctx.fillRect(gx * 64 + 2, gy * 64 + 2, 60, 60);
    }
  }

  // Concrete expansion joints
  ctx.strokeStyle = "rgba(100, 116, 139, 0.24)";
  ctx.lineWidth = 2;
  for (let p = 0; p <= 256; p += 64) {
    ctx.beginPath();
    ctx.moveTo(p, 0);
    ctx.lineTo(p, 256);
    ctx.stroke();

    ctx.beginPath();
    ctx.moveTo(0, p);
    ctx.lineTo(256, p);
    ctx.stroke();
  }

  return configureRepeatingTexture(canvas, 16, 10);
}

/** Corrugated vertical steel rib shading map for instanced yard containers (multiplies with instanceColor). */
export function createContainerCorrugationTexture(): THREE.CanvasTexture | null {
  if (typeof document === "undefined") {
    return null;
  }
  const canvas = document.createElement("canvas");
  canvas.width = 128;
  canvas.height = 128;
  const ctx = canvas.getContext("2d");
  if (!ctx) {
    return null;
  }

  ctx.fillStyle = "#F8FAFC";
  ctx.fillRect(0, 0, 128, 128);

  // Vertical corrugation ribs
  for (let x = 0; x < 128; x += 8) {
    ctx.fillStyle = "rgba(15, 23, 42, 0.18)";
    ctx.fillRect(x, 8, 3, 112);
    ctx.fillStyle = "rgba(255, 255, 255, 0.22)";
    ctx.fillRect(x + 3, 8, 2, 112);
  }

  // Top & bottom corner frame rails
  ctx.fillStyle = "rgba(15, 23, 42, 0.28)";
  ctx.fillRect(0, 0, 128, 8);
  ctx.fillRect(0, 120, 128, 8);
  ctx.fillRect(0, 0, 6, 128);
  ctx.fillRect(122, 0, 6, 128);

  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.generateMipmaps = true;
  tex.minFilter = THREE.LinearMipmapLinearFilter;
  tex.magFilter = THREE.LinearFilter;
  tex.anisotropy = 4;
  tex.needsUpdate = true;
  return tex;
}

/** Neutral grayscale asphalt micro-grain bump map that modulates `ROAD_MAT` vertex colors via merged box UVs. */
export function createRoadGrainBumpTexture(): THREE.CanvasTexture | null {
  if (typeof document === "undefined") {
    return null;
  }
  const canvas = document.createElement("canvas");
  canvas.width = 128;
  canvas.height = 128;
  const ctx = canvas.getContext("2d");
  if (!ctx) {
    return null;
  }
  ctx.fillStyle = "#808080";
  ctx.fillRect(0, 0, 128, 128);

  // Deterministic fine aggregate speckles (no Math.random)
  for (let i = 0; i < 420; i++) {
    const x = (i * 47 + (i >> 3) * 19) % 126;
    const y = (i * 73 + (i >> 2) * 11) % 126;
    const bright = i % 3 === 0 ? 158 : 102;
    ctx.fillStyle = `rgb(${bright},${bright},${bright})`;
    ctx.fillRect(x, y, 2, 2);
  }

  const tex = new THREE.CanvasTexture(canvas);
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.RepeatWrapping;
  tex.generateMipmaps = true;
  tex.minFilter = THREE.LinearMipmapLinearFilter;
  tex.magFilter = THREE.LinearFilter;
  tex.anisotropy = 4;
  tex.needsUpdate = true;
  return tex;
}

export function createSceneTextures(): SceneTextureBundle {
  return {
    water: createWaterRippleTexture(),
    paving: createPavingSeamTexture(),
    containerCorrugation: createContainerCorrugationTexture(),
    roadGrain: createRoadGrainBumpTexture(),
  };
}

export function disposeSceneTextures(bundle: SceneTextureBundle): void {
  bundle.water?.dispose();
  bundle.paving?.dispose();
  bundle.containerCorrugation?.dispose();
  bundle.roadGrain?.dispose();
}
