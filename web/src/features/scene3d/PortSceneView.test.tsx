import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";
import { worldStore } from "@/features/world";
import { ConsolePage } from "@/pages/console/ConsolePage";

import type { PortSceneCanvasProps } from "./PortSceneCanvas";
import { PortSceneView } from "./PortSceneView";
import { setSceneView } from "./quality";

let shouldThrowCanvas = false;

vi.mock("./PortSceneCanvas", () => ({
  default: function MockPortSceneCanvas({
    focusPreset,
    selectedChargerId,
    selectedVehicleId,
    onSelectCharger,
    onSelectVehicle,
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
        data-vehicle={selectedVehicleId ?? ""}
      >
        <button type="button" onClick={() => onSelectCharger?.("C02")}>
          pick-C02
        </button>
        <button type="button" onClick={() => onSelectVehicle?.("V01")}>
          pick-V01
        </button>
      </div>
    );
  },
}));

describe("PortSceneView & ConsolePage", () => {
  it("lazy-loads 3D scene chunk, switches focus presets, and picks chargers", async () => {
    shouldThrowCanvas = false;
    setSceneView({ quality: 2 });

    render(
      <Providers>
        <MemoryRouter>
          <ConsolePage />
        </MemoryRouter>
      </Providers>,
    );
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

    fireEvent.click(screen.getByRole("button", { name: "pick-V01" }));
    expect(screen.getByTestId("mock-canvas").getAttribute("data-vehicle")).toBe("V01");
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

  it("attaches replay query params (?run_id=...&speed=60&t=10) when present on ConsolePage", async () => {
    shouldThrowCanvas = false;
    const origSearch = window.location.search;
    window.history.replaceState({}, "", "/?run_id=R-TEST-QUERY&speed=60&t=10");
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input instanceof Request ? input.url : "";
      if (url.includes("/snapshots")) {
        return new Response(JSON.stringify({ error: { code: "not_found", message: "none" } }), {
          status: 404,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.includes("/events")) {
        return new Response(JSON.stringify({ run_id: "R-TEST-QUERY", events: [], last_seq: 0 }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response("[]", {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });

    const { unmount } = render(
      <Providers>
        <MemoryRouter>
          <ConsolePage />
        </MemoryRouter>
      </Providers>,
    );
    await waitFor(() =>
      expect(
        fetchSpy.mock.calls.some((call) => {
          const arg = call[0];
          const url = typeof arg === "string" ? arg : arg instanceof Request ? arg.url : "";
          return url.includes("/events");
        }),
      ).toBe(true),
    );
    expect(worldStore.state.runId).toBe("R-TEST-QUERY");
    expect(worldStore.clock.speed).toBe(60);
    unmount();
    fetchSpy.mockRestore();
    window.history.replaceState({}, "", origSearch || "/");
  });
});
