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
    focusResetNonce,
    selectedChargerId,
    selectedVehicleId,
    onSelectCharger,
    onSelectVehicle,
    onReady,
    onContextAliveChange,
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
        data-reset-nonce={focusResetNonce ?? 0}
        data-charger={selectedChargerId ?? ""}
        data-vehicle={selectedVehicleId ?? ""}
      >
        <button type="button" onClick={() => onSelectCharger?.("C02")}>
          pick-C02
        </button>
        <button type="button" onClick={() => onSelectVehicle?.("V01")}>
          pick-V01
        </button>
        <button type="button" onClick={() => onContextAliveChange?.(false)}>
          lose-context
        </button>
        <button type="button" onClick={() => onContextAliveChange?.(true)}>
          restore-context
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

    const { unmount } = render(<PortSceneView />);
    await waitFor(() => expect(screen.getByTestId("scene3d-fallback")).toBeDefined());
    expect(screen.getByTestId("scene3d-fallback").textContent).toContain("WebGL unsupported");

    shouldThrowCanvas = false;
    worldStore.reset("R-SCENE-VIEW");
    worldStore.ingestEvents(
      [
        {
          seq: 1,
          t: 0,
          type: "vehicle.idle",
          entity: "V01",
          payload: { vehicle_id: "V01", node_id: "N06", since_min: 0, soc_pct: 80 },
        },
      ],
      { immediate: true },
    );
    fireEvent.click(screen.getByRole("button", { name: "重试渲染" }));
    await waitFor(() => expect(screen.getByTestId("mock-canvas")).toBeDefined());

    fireEvent.click(screen.getByRole("button", { name: "pick-V01" }));
    expect(screen.getByTestId("mock-canvas").getAttribute("data-vehicle")).toBe("V01");
    expect(screen.getByTestId("mock-canvas").getAttribute("data-focus")).toBe("vehicle:V01");

    // P2-06: hover HUD on 3D viewport wrapper displays live tooltip and clears on pointer leave
    const canvasWrap = screen.getByTestId("mock-canvas").parentElement!;
    fireEvent.pointerMove(canvasWrap, { clientX: 80, clientY: 120 });
    expect(screen.getByTestId("scene3d-hover-tooltip").textContent).toContain("V01");
    fireEvent.pointerLeave(canvasWrap);
    expect(screen.queryByTestId("scene3d-hover-tooltip")).toBeNull();

    // P2-06: toggle follow mode on selected vehicle and cleanly exit follow
    const followBtn = screen.getByTestId("scene3d-follow-toggle");
    expect(followBtn.textContent).toContain("跟随选中车");
    fireEvent.click(followBtn);
    expect(followBtn.textContent).toContain("退出跟随");
    fireEvent.click(screen.getByRole("button", { name: "全局概览" }));
    fireEvent.click(followBtn);
    expect(followBtn.textContent).toContain("跟随选中车");

    // Clicking overview after inspecting a vehicle resets overview nonce; clicking overview again also increments nonce.
    const beforeReset = Number(screen.getByTestId("mock-canvas").getAttribute("data-reset-nonce"));
    fireEvent.click(screen.getByRole("button", { name: "全局概览" }));
    const afterFirstOverview = Number(
      screen.getByTestId("mock-canvas").getAttribute("data-reset-nonce"),
    );
    expect(afterFirstOverview).toBeGreaterThan(beforeReset);
    fireEvent.click(screen.getByRole("button", { name: "全局概览" }));
    expect(
      Number(screen.getByTestId("mock-canvas").getAttribute("data-reset-nonce")),
    ).toBeGreaterThan(afterFirstOverview);

    fireEvent.click(screen.getByRole("button", { name: "lose-context" }));
    expect(screen.getByTestId("scene3d-context-lost")).toBeDefined();
    expect(screen.getByTestId("port-scene-3d").getAttribute("data-scene-ready")).toBe("false");
    expect(screen.getByTestId("scene3d-context-lost").textContent).not.toContain("2D");
    fireEvent.click(screen.getByRole("button", { name: "restore-context" }));
    expect(screen.queryByTestId("scene3d-context-lost")).toBeNull();
    worldStore.reset();
    errSpy.mockRestore();
    unmount();

    const onSwitch2D = vi.fn();
    const { unmount: unmount2D } = render(
      <PortSceneView canSwitchTo2D onSwitchTo2D={onSwitch2D} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "lose-context" }));
    fireEvent.click(screen.getByRole("button", { name: "切换 2D 态势图" }));
    expect(onSwitch2D).toHaveBeenCalledTimes(1);
    unmount2D();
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
