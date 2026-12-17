import { BarChart, CustomChart, LineChart } from "echarts/charts";
import {
  GridComponent,
  LegendComponent,
  MarkAreaComponent,
  MarkLineComponent,
  TooltipComponent,
} from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { type CSSProperties, useEffect, useRef } from "react";

echarts.use([
  LineChart,
  BarChart,
  CustomChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  MarkLineComponent,
  MarkAreaComponent,
  CanvasRenderer,
]);

export interface EChartPanelProps {
  option: echarts.EChartsCoreOption;
  height?: number | string;
  style?: CSSProperties;
  testId?: string;
}

/** Lightweight tree-shaken ECharts wrapper with ResizeObserver cleanup and jsdom guard. */
export function EChartPanel({ option, height = 240, style, testId }: EChartPanelProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) {
      return;
    }
    const probe = typeof document !== "undefined" ? document.createElement("canvas") : null;
    if (!probe || !probe.getContext?.("2d")) {
      // Skip ZRender rAF setup in headless jsdom environments without 2D canvas support.
      return;
    }

    let instance: echarts.ECharts | null = null;
    try {
      instance = echarts.init(el);
      chartRef.current = instance;
      instance.setOption(option, true);
    } catch {
      chartRef.current = null;
      return;
    }

    const observer =
      typeof ResizeObserver !== "undefined"
        ? new ResizeObserver(() => {
            instance?.resize();
          })
        : null;
    observer?.observe(el);

    return () => {
      observer?.disconnect();
      instance?.dispose();
      chartRef.current = null;
    };
    // Initial mount initializes instance; subsequent option changes go through effect below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Apply option changes only after the initial mount has already applied it once (avoids double setOption).
  const isFirstOptionRef = useRef(true);
  useEffect(() => {
    if (isFirstOptionRef.current) {
      isFirstOptionRef.current = false;
      return;
    }
    if (chartRef.current) {
      chartRef.current.setOption(option, true);
    }
  }, [option]);

  return (
    <div ref={containerRef} data-testid={testId} style={{ width: "100%", height, ...style }} />
  );
}
