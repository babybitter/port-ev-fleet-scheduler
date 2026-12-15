import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/shared/components/EChartPanel", () => ({
  EChartPanel: ({ testId }: { testId?: string }) => <div data-testid={testId ?? "mock-echart"} />,
}));

import { Providers } from "@/app/providers";
import type { KpiSummary, RunKpiResponse } from "@/shared/api/client";

import {
  BaselineComparisonPanel,
  buildBaselineChartOption,
  buildKpiCards,
  KpiStrip,
} from "./index";

const BASE_SUMMARY: KpiSummary = {
  run_id: "S001-BASELINE",
  scenario_id: "S001",
  load_regime: "normal",
  policy: "fcfs_baseline",
  seed: 1,
  task_count: 40,
  completed_tasks: 36,
  completion_rate_pct: 90,
  on_time_tasks: 32,
  on_time_completion_rate_pct: 80,
  mean_tardiness_min: 5.611,
  p90_tardiness_min: 14.2,
  charging_sessions: 12,
  mean_charge_wait_min_per_session: 4.5,
  total_charge_queue_min: 54,
  total_energy_used_kwh: 520,
  energy_per_completed_task_kwh: 14.169,
  total_charge_delivered_kwh: 480,
  reserve_violations: 0,
  unassigned_tasks: 1,
  energy_cost: 410,
  peak_charge_power_kw: 240,
  vehicle_utilization_pct: 72.5,
  replan_latency_ms: { p50: null, p95: null, max: null },
  quality_handling_rate_pct: 100,
};

const KPI_RESPONSE: RunKpiResponse = {
  run_id: "RUN-ROLL",
  scenario_id: "S001",
  status: "finished",
  sim_time_min: 480,
  source: "live_events",
  summary: {
    ...BASE_SUMMARY,
    run_id: "RUN-ROLL",
    policy: "rolling_heuristic",
    completed_tasks: 39,
    completion_rate_pct: 97.5,
    on_time_tasks: 37,
    on_time_completion_rate_pct: 92.5,
    mean_tardiness_min: 1.85,
    p90_tardiness_min: 4.2,
    mean_charge_wait_min_per_session: 1.2,
    energy_per_completed_task_kwh: 12.2,
    unassigned_tasks: 0,
    replan_latency_ms: { p50: 12.1, p95: 25.4, max: 38.0 },
  },
  task_results: [],
  baseline: BASE_SUMMARY,
  event_refs: {
    on_time_tasks: [
      { seq: 12, t: 34.5, type: "task.completed", entity: "T001", detail: "Task T001 done" },
    ],
    completed_tasks: [
      { seq: 12, t: 34.5, type: "task.completed", entity: "T001", detail: "Task T001 done" },
    ],
    charging_sessions: [
      { seq: 20, t: 60.0, type: "charge.ended", entity: "V01", detail: "V01 @ C01 +30 kWh" },
    ],
    quality_handling: [],
  },
};

describe("kpiTrace, KpiStrip & BaselineComparisonPanel", () => {
  it("builds KPI cards with baseline deltas and handles violation and no-baseline branches", () => {
    const cards = buildKpiCards(KPI_RESPONSE);
    expect(cards).toHaveLength(6);
    expect(cards[0]!.baselineDelta).toContain("优 +12.5");
    expect(cards[2]!.baselineDelta).toContain("优 -3.76");

    const violatedCards = buildKpiCards({
      ...KPI_RESPONSE,
      summary: { ...KPI_RESPONSE.summary, reserve_violations: 2 },
      baseline: null,
      event_refs: {
        reserve_violations: [
          { seq: 99, t: 210, type: "vehicle.arrived", entity: "V03", detail: "V03 low reserve" },
        ],
      },
    });
    expect(violatedCards[5]!.refs).toHaveLength(1);
    expect(violatedCards[0]!.baselineDelta).toBeNull();

    const optWithBase = buildBaselineChartOption(KPI_RESPONSE.summary, BASE_SUMMARY);
    expect((optWithBase.series as unknown[]).length).toBe(2);
    const optNoBase = buildBaselineChartOption(KPI_RESPONSE.summary, null);
    expect((optNoBase.series as unknown[]).length).toBe(1);
  });

  it("renders empty KpiStrip, expands KPI-to-event trace on click, and renders baseline comparison", () => {
    const { rerender } = render(
      <Providers>
        <MemoryRouter>
          <KpiStrip kpi={null} />
        </MemoryRouter>
      </Providers>,
    );
    expect(screen.getByTestId("kpi-strip-empty")).toBeDefined();

    const onJump = vi.fn();
    rerender(
      <Providers>
        <MemoryRouter>
          <KpiStrip kpi={KPI_RESPONSE} onJumpToEvent={onJump} />
          <BaselineComparisonPanel kpi={KPI_RESPONSE} />
        </MemoryRouter>
      </Providers>,
    );

    fireEvent.click(screen.getByTestId("kpi-card-on_time"));
    expect(screen.getByTestId("kpi-trace-panel").textContent).toContain("#12");
    fireEvent.click(screen.getByRole("button", { name: "34.5m" }));
    expect(onJump).toHaveBeenCalledWith(12, 34.5);

    fireEvent.click(screen.getByRole("button", { name: "收起溯源" }));
    expect(screen.queryByTestId("kpi-trace-panel")).toBeNull();

    expect(screen.getByTestId("baseline-comparison-card").textContent).toContain("基线 80.0%");
    expect(screen.getByTestId("baseline-comparison-chart")).toBeDefined();

    rerender(
      <Providers>
        <MemoryRouter>
          <KpiStrip kpi={{ ...KPI_RESPONSE, event_refs: {} }} />
          <BaselineComparisonPanel kpi={{ ...KPI_RESPONSE, baseline: null }} />
        </MemoryRouter>
      </Providers>,
    );
    fireEvent.click(screen.getByTestId("kpi-card-on_time"));
    expect(screen.getByTestId("kpi-trace-panel").textContent).toContain("暂无触发事件");
    expect(screen.getByTestId("baseline-comparison-card").textContent).not.toContain("基线 80.0%");
  });
});
