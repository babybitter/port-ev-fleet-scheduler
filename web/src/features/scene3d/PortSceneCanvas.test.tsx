import { fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import * as THREE from "three";
import { describe, expect, it, vi } from "vitest";

const frameCallbacks: Array<(state: { camera: THREE.OrthographicCamera }, dt: number) => void> = [];
const setDprMock = vi.fn();
let contextLost = false;
const listeners: Record<string, Array<(ev: Event) => void>> = {};

vi.mock("@react-three/fiber", () => ({
  Canvas: ({
    children,
    onPointerMissed,
  }: {
    children: ReactNode;
    onPointerMissed?: () => void;
  }) => (
    <div data-testid="r3f-canvas" onClick={() => onPointerMissed?.()}>
      {children}
    </div>
  ),
  useFrame: (cb: (state: { camera: THREE.OrthographicCamera }, dt: number) => void) => {
    frameCallbacks.push(cb);
  },
  useThree: (selector: (s: unknown) => unknown) => {
    const domElement = {
      addEventListener: (name: string, fn: (ev: Event) => void) => {
        (listeners[name] ??= []).push(fn);
      },
      removeEventListener: (name: string, fn: (ev: Event) => void) => {
        listeners[name] = (listeners[name] ?? []).filter((f) => f !== fn);
      },
    };
    return selector({
      setDpr: setDprMock,
      gl: {
        domElement,
        getContext: () => ({ isContextLost: () => contextLost }),
      },
    });
  },
}));

vi.mock("@react-three/drei", () => ({
  OrbitControls: () => <div data-testid="orbit-controls" />,
  OrthographicCamera: () => <div data-testid="ortho-camera" />,
  PerformanceMonitor: ({
    onDecline,
    onIncline,
    onFallback,
  }: {
    onDecline?: () => void;
    onIncline?: () => void;
    onFallback?: () => void;
  }) => (
    <div>
      <button type="button" onClick={onDecline}>
        perf-decline
      </button>
      <button type="button" onClick={onIncline}>
        perf-incline
      </button>
      <button type="button" onClick={onFallback}>
        perf-fallback
      </button>
    </div>
  ),
}));

import { buildCameraPresets, buildPortLayout } from "./layout";
import PortSceneCanvas from "./PortSceneCanvas";
import { getSceneViewState, setSceneView } from "./quality";

describe("PortSceneCanvas", () => {
  it("mounts R3F scene elements, runs camera/quality callbacks and handles WebGL context events", () => {
    frameCallbacks.length = 0;
    setDprMock.mockClear();
    contextLost = false;
    setSceneView({ quality: 2, detail: false });

    const layout = buildPortLayout();
    const presets = buildCameraPresets(layout);
    const onSelectCharger = vi.fn();
    const onReady = vi.fn();

    const { rerender, unmount } = render(
      <PortSceneCanvas
        layout={layout}
        focusPreset={presets[0]!}
        selectedChargerId="C01"
        onSelectCharger={onSelectCharger}
        onReady={onReady}
      />,
    );

    expect(screen.getByTestId("r3f-canvas")).toBeDefined();
    expect(onReady).toHaveBeenCalledTimes(1);
    expect(setDprMock).toHaveBeenCalled();

    // PerformanceMonitor callbacks adjust quality tier.
    fireEvent.click(screen.getByRole("button", { name: "perf-decline" }));
    expect(getSceneViewState().quality).toBe(1);
    fireEvent.click(screen.getByRole("button", { name: "perf-incline" }));
    expect(getSceneViewState().quality).toBe(2);
    fireEvent.click(screen.getByRole("button", { name: "perf-fallback" }));
    expect(getSceneViewState().quality).toBe(0);

    // Switch focusPreset & simulate useFrame tick for Rig detail threshold.
    rerender(
      <PortSceneCanvas
        layout={layout}
        focusPreset={presets[1]!}
        selectedChargerId={null}
        onSelectCharger={onSelectCharger}
        onReady={onReady}
      />,
    );
    const cam = new THREE.OrthographicCamera();
    cam.zoom = 40;
    for (const cb of frameCallbacks) {
      cb({ camera: cam }, 0.016);
    }
    expect(getSceneViewState().detail).toBe(true);

    cam.zoom = 16;
    for (const cb of frameCallbacks) {
      cb({ camera: cam }, 0.016);
    }
    expect(getSceneViewState().detail).toBe(false);

    // WebGL context lost / restored events are handled without throwing.
    const lostEv = new Event("webglcontextlost", { cancelable: true });
    for (const fn of listeners.webglcontextlost ?? []) fn(lostEv);
    for (const fn of listeners.webglcontextrestored ?? []) fn(new Event("webglcontextrestored"));

    fireEvent.click(screen.getByTestId("r3f-canvas"));
    expect(onSelectCharger).toHaveBeenCalledWith(null);

    unmount();
  });
});
