import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { describe, expect, it, vi } from "vitest";

import { ConsolePage } from "@/pages/console/ConsolePage";

import type { PortSceneCanvasProps } from "./PortSceneCanvas";
import { PortSceneView } from "./PortSceneView";
import { setSceneView } from "./quality";

let shouldThrowCanvas = false;

vi.mock("./PortSceneCanvas", () => ({
  default: function MockPortSceneCanvas({
    focusPreset,
    selectedChargerId,
    onSelectCharger,
    onReady,
  }: PortSceneCanvasProps) {
    useEffect(() => {
      onReady?.();
    }, [onReady]);

    if (shouldThrowCanvas) {
      throw new Error("WebGL unsupported");
    }

    return (
      <div
        data-testid="mock-canvas"
        data-focus={focusPreset.key}
        data-charger={selectedChargerId ?? ""}
      >
        <button type="button" onClick={() => onSelectCharger?.("C02")}>
          pick-C02
        </button>
      </div>
    );
  },
}));

describe("PortSceneView & ConsolePage", () => {
  it("lazy-loads 3D scene chunk, switches focus presets, and picks chargers", async () => {
    shouldThrowCanvas = false;
    setSceneView({ quality: 2 });

    render(<ConsolePage />);
    expect(screen.getByRole("heading", { level: 2 }).textContent).toBe("调度台");

    await waitFor(() =>
      expect(screen.getByTestId("port-scene-3d").getAttribute("data-scene-ready")).toBe("true"),
    );
    expect(screen.getByTestId("mock-canvas")).toBeDefined();
    expect(screen.getByTestId("mock-canvas").getAttribute("data-focus")).toBe("overview");

    fireEvent.click(screen.getByRole("button", { name: "充电站区" }));
    expect(screen.getByTestId("mock-canvas").getAttribute("data-focus")).toBe("chargers");

    fireEvent.click(screen.getByRole("button", { name: "pick-C02" }));
    expect(screen.getByTestId("mock-canvas").getAttribute("data-focus")).toBe("charger:C02");
    expect(screen.getByTestId("mock-canvas").getAttribute("data-charger")).toBe("C02");
  });

  it("catches WebGL canvas render failures inside ErrorBoundary fallback", async () => {
    const errSpy = vi.spyOn(console, "error").mockImplementation(() => undefined);
    shouldThrowCanvas = true;

    render(<PortSceneView />);
    await waitFor(() => expect(screen.getByTestId("scene3d-fallback")).toBeDefined());
    expect(screen.getByTestId("scene3d-fallback").textContent).toContain("WebGL unsupported");

    shouldThrowCanvas = false;
    fireEvent.click(screen.getByRole("button", { name: "重试渲染" }));
    await waitFor(() => expect(screen.getByTestId("mock-canvas")).toBeDefined());
    errSpy.mockRestore();
  });
});
