import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const { initMock, setOptionMock, resizeMock, disposeMock } = vi.hoisted(() => ({
  initMock: vi.fn(),
  setOptionMock: vi.fn(),
  resizeMock: vi.fn(),
  disposeMock: vi.fn(),
}));

vi.mock("echarts/core", () => ({
  use: vi.fn(),
  init: initMock,
}));

import { EChartPanel } from "./EChartPanel";

describe("EChartPanel", () => {
  it("initializes ECharts, updates options, handles resize, and disposes cleanly", () => {
    const ctxSpy = vi
      .spyOn(HTMLCanvasElement.prototype, "getContext")
      .mockReturnValue({} as unknown as RenderingContext);
    initMock.mockReturnValue({
      setOption: setOptionMock,
      resize: resizeMock,
      dispose: disposeMock,
    });

    const cbHolder: { fn?: () => void } = {};
    const origResizeObserver = globalThis.ResizeObserver;
    globalThis.ResizeObserver = class {
      constructor(cb: ResizeObserverCallback) {
        cbHolder.fn = () => cb([], this as unknown as ResizeObserver);
      }
      observe() {}
      unobserve() {}
      disconnect() {}
    };

    const { rerender, unmount } = render(
      <EChartPanel testId="test-chart" option={{ series: [] }} height={200} />,
    );
    expect(screen.getByTestId("test-chart")).toBeDefined();
    expect(initMock).toHaveBeenCalledTimes(1);
    // Single initial setOption on mount (no redundant double render); subsequent option updates apply once each.
    expect(setOptionMock).toHaveBeenCalledTimes(1);

    rerender(<EChartPanel testId="test-chart" option={{ series: [{ data: [1] }] }} />);
    expect(setOptionMock).toHaveBeenCalledTimes(2);

    cbHolder.fn?.();
    expect(resizeMock).toHaveBeenCalledTimes(1);

    unmount();
    expect(disposeMock).toHaveBeenCalledTimes(1);

    // Also handle environments where canvas initialization throws gracefully
    initMock.mockImplementationOnce(() => {
      throw new Error("no canvas");
    });
    const { unmount: unmountErr } = render(<EChartPanel testId="err-chart" option={{}} />);
    expect(screen.getByTestId("err-chart")).toBeDefined();
    unmountErr();
    ctxSpy.mockRestore();

    globalThis.ResizeObserver = origResizeObserver;
  });
});
