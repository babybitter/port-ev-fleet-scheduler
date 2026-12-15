import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";
import type {
  Command,
  PlanDecisionRequest,
  RunAuditResponse,
  RunPlansResponse,
} from "@/shared/api/client";

import {
  ActionReceiptBar,
  AuditTrailPanel,
  buildCommandPayload,
  DisturbancePanel,
  INJECTION_PRESETS,
  PlanApprovalPanel,
} from "./index";

const PLANS_FIXTURE: RunPlansResponse = {
  run_id: "R-CONF",
  run_revision: 2,
  run_status: "running",
  items: [
    {
      plan_id: "R-CONF:P2",
      run_id: "R-CONF",
      plan_version: 2,
      base_revision: 2,
      policy_id: "rolling_heuristic",
      status: "proposed",
      objective_value: 11.2,
      kpi_predicted: { on_time_pct: 95 },
      decisions: [
        {
          decision_seq: 2,
          sim_time_min: 15,
          trigger: "task.released",
          action_type: "assign",
          task_id: "T002",
          vehicle_id: "V02",
          charger_id: null,
          rationale: "Assign V02 to T002",
          candidates: [],
          compute_ms: 4.5,
        },
      ],
    },
    {
      plan_id: "R-CONF:P1",
      run_id: "R-CONF",
      plan_version: 1,
      base_revision: 0,
      policy_id: "rolling_heuristic",
      status: "approved",
      objective_value: 12.0,
      kpi_predicted: null,
      decisions: [],
    },
  ],
};

const AUDIT_FIXTURE: RunAuditResponse = {
  run_id: "R-CONF",
  commands: [
    {
      command_id: "CMD-STALE-1",
      actor: "operator",
      expected_revision: 99,
      action: "disturbance.inject",
      args: { event_type: "charger_outage" },
      status: "rejected",
      outbox_status: "rejected",
      revision: null,
      error: "Stale revision: expected 99, run is at 2.",
      created_at: "2026-12-15T00:00:00Z",
      updated_at: "2026-12-15T00:00:00Z",
    },
    {
      command_id: "CMD-OK-1",
      actor: "operator",
      expected_revision: 1,
      action: "disturbance.inject",
      args: { event_type: "charger_outage" },
      status: "acknowledged",
      outbox_status: "delivered",
      revision: 2,
      error: null,
      created_at: "2026-12-15T00:01:00Z",
      updated_at: "2026-12-15T00:01:01Z",
    },
  ],
  user_actions: [
    {
      action_id: "UA-1",
      actor: "operator",
      action: "approve",
      target: "R-CONF:P1",
      reason: "Verified",
      diff: null,
      created_at: "2026-12-15T00:00:30Z",
    },
    {
      action_id: "UA-2",
      actor: "operator",
      action: "modify",
      target: "R-CONF:P1",
      reason: "Bump target",
      diff: { charge_target_pct: 85 },
      created_at: "2026-12-15T00:00:45Z",
    },
  ],
  observation_receipts: [
    {
      receipt_id: 1,
      source: "console-operator",
      event_id: "OBS-1",
      entity_id: "V01",
      field: "soc_pct",
      outcome: "quarantined",
      before_value: 80,
      after_value: -25,
    },
  ],
  jobs: [],
};

describe("Confirmation flow, DisturbancePanel, PlanApprovalPanel & AuditTrailPanel", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("builds disturbance and observation command payloads and submits both valid and stale commands", async () => {
    const distCmd = buildCommandPayload({
      kind: "disturbance",
      eventId: "D-1",
      eventType: "charger_outage",
      targetId: "C01",
      startMin: 30,
      durationMin: 25,
      magnitude: 1,
      unit: "charger_count",
      entityType: "charger",
      field: "status",
      value: "",
      expectedRevision: 3,
      commandId: "CMD-FIXED-1",
    });
    expect(distCmd.action).toBe("disturbance.inject");
    expect(distCmd.command_id).toBe("CMD-FIXED-1");

    const obsCmd = buildCommandPayload({
      kind: "quality",
      eventId: "O-1",
      eventType: "soc_outlier",
      targetId: "V01",
      startMin: 15,
      durationMin: 0,
      magnitude: 1,
      unit: "",
      entityType: "vehicle",
      field: "soc_pct",
      value: "-10",
      expectedRevision: 3,
    });
    expect(obsCmd.action).toBe("observation.ingest");
    expect(obsCmd.args.value).toBe("-10");

    // Verify all 8 presets are defined (4 disturbances + 4 data quality cases)
    expect(INJECTION_PRESETS.filter((p) => p.kind === "disturbance")).toHaveLength(4);
    expect(INJECTION_PRESETS.filter((p) => p.kind === "quality")).toHaveLength(4);

    const submitted: Array<{ action: string; expected_revision: number }> = [];
    const onSubmitCommand = vi.fn(async (sub): Promise<Command> => {
      submitted.push({ action: sub.action, expected_revision: sub.expected_revision });
      if (sub.expected_revision > 10) {
        throw new Error("Command rejected (409)");
      }
      return {
        command_id: sub.command_id,
        run_id: "R-CONF",
        actor: "operator",
        expected_revision: sub.expected_revision,
        action: sub.action,
        args: sub.args,
        status: "acknowledged",
        revision: sub.expected_revision + 1,
        error: null,
        created_at: "2026-12-15T00:00:00Z",
        updated_at: "2026-12-15T00:00:00Z",
      };
    });

    render(
      <Providers>
        <DisturbancePanel
          disabled={false}
          currentRevision={2}
          currentSimTimeMin={45}
          onSubmitCommand={onSubmitCommand}
        />
      </Providers>,
    );

    // Click preset & submit normal disturbance command
    fireEvent.click(screen.getByText("扰动2 · 道路通行变慢"));
    fireEvent.click(screen.getByTestId("submit-command-btn"));
    await waitFor(() => expect(submitted).toHaveLength(1));
    expect(submitted[0]!.expected_revision).toBe(2);

    // Toggle stale revision mode -> triggers error alert cleanly
    fireEvent.click(screen.getByTestId("toggle-stale-rev-btn"));
    fireEvent.click(screen.getByTestId("submit-command-btn"));
    await waitFor(() => expect(screen.getByText("Command rejected (409)")).toBeDefined());

    // Switch to data quality cases and submit
    const qualityTab = screen
      .getByText("四类数据质量用例")
      .closest("label")!
      .querySelector("input")!;
    fireEvent.click(qualityTab);
    fireEvent.click(screen.getByText("质量2 · SOC 异常跳变"));
    fireEvent.click(screen.getByTestId("toggle-stale-rev-btn"));
    fireEvent.click(screen.getByTestId("submit-command-btn"));
    await waitFor(() => expect(submitted).toHaveLength(3));
    expect(submitted[2]!.action).toBe("observation.ingest");
  });

  it("renders ActionReceiptBar with rejection reasons and supports dismissing receipts", () => {
    render(
      <Providers>
        <ActionReceiptBar
          receipts={[
            {
              id: "CMD-REJ",
              kind: "command",
              title: "扰动命令",
              status: "rejected",
              detail: "期望 rev 99",
              error: "Stale revision",
              revision: null,
            },
            {
              id: "UA-OK",
              kind: "plan_decision",
              title: "计划审批",
              status: "approved",
              detail: "Approved by operator",
              revision: 3,
            },
          ]}
        />
      </Providers>,
    );

    expect(screen.getByTestId("action-receipt-bar").textContent).toContain(
      "拒绝原因：Stale revision",
    );
    expect(screen.getByTestId("action-receipt-bar").textContent).toContain("rev 3");
    const dismissBtns = screen.getAllByRole("button", { name: "Dismiss action receipt" });
    fireEvent.click(dismissBtns[0]!);
    fireEvent.click(dismissBtns[1]!);
    expect(screen.queryByTestId("action-receipt-bar")).toBeNull();
  });

  it("handles PlanApprovalPanel approve, modify, reject validation, and server error cleanly", async () => {
    const decisions: Array<{ planId: string; body: PlanDecisionRequest }> = [];
    let shouldFail = false;
    const onDecide = vi.fn(async (planId: string, body: PlanDecisionRequest) => {
      if (shouldFail) {
        throw new Error("Stale revision conflict");
      }
      decisions.push({ planId, body });
    });

    render(
      <Providers>
        <PlanApprovalPanel plans={PLANS_FIXTURE} onDecide={onDecide} />
      </Providers>,
    );

    // Already approved plan button is disabled
    expect((screen.getByTestId("approve-plan-btn-R-CONF:P1") as HTMLButtonElement).disabled).toBe(
      true,
    );

    // Open modal -> test reject validation (blank reason blocked) -> then reject with reason
    fireEvent.click(screen.getByTestId("approve-plan-btn-R-CONF:P2"));
    const rejectRadio = screen.getByText("拒绝 (Reject)").closest("label")!.querySelector("input")!;
    fireEvent.click(rejectRadio);
    fireEvent.click(screen.getByRole("button", { name: /提\s*交\s*审\s*批/ }));
    await waitFor(() => expect(screen.getByText("拒绝计划必须填写原因。")).toBeDefined());

    fireEvent.change(screen.getByLabelText("审批原因"), {
      target: { value: "SOC margin too tight" },
    });
    fireEvent.click(screen.getByRole("button", { name: /提\s*交\s*审\s*批/ }));
    await waitFor(() => expect(decisions).toHaveLength(1));
    expect(decisions[0]!.body.action).toBe("reject");
    expect(decisions[0]!.body.reason).toBe("SOC margin too tight");

    // Re-open -> test invalid JSON in modify -> then valid JSON modify
    fireEvent.click(screen.getByTestId("approve-plan-btn-R-CONF:P2"));
    const modRadio = screen.getByText("修改 (Modify)").closest("label")!.querySelector("input")!;
    fireEvent.click(modRadio);
    fireEvent.change(screen.getByLabelText("修改差异 JSON"), { target: { value: "{bad json" } });
    fireEvent.click(screen.getByRole("button", { name: /提\s*交\s*审\s*批/ }));
    await waitFor(() => expect(screen.getByText("修改内容必须是合法的 JSON 对象。")).toBeDefined());

    fireEvent.change(screen.getByLabelText("修改差异 JSON"), {
      target: { value: '{"charge_target_pct":88}' },
    });
    fireEvent.click(screen.getByRole("button", { name: /提\s*交\s*审\s*批/ }));
    await waitFor(() => expect(decisions).toHaveLength(2));
    expect(decisions[1]!.body.action).toBe("modify");

    // Re-open -> test server conflict error surfaced in modal
    shouldFail = true;
    fireEvent.click(screen.getByTestId("approve-plan-btn-R-CONF:P2"));
    fireEvent.click(screen.getByRole("button", { name: /提\s*交\s*审\s*批/ }));
    await waitFor(() => expect(screen.getByText("Stale revision conflict")).toBeDefined());
  });

  it("renders AuditTrailPanel across Commands, User Actions, and Observation Receipts tabs", async () => {
    render(
      <Providers>
        <AuditTrailPanel audit={AUDIT_FIXTURE} />
      </Providers>,
    );

    expect(screen.getByTestId("audit-trail-panel").textContent).toContain("Stale revision");
    expect(screen.getByTestId("audit-trail-panel").textContent).toContain("rev 2");

    fireEvent.click(screen.getByText(/人工审批记录/));
    await waitFor(() =>
      expect(screen.getByTestId("audit-trail-panel").textContent).toContain("UA-1"),
    );
    expect(screen.getByTestId("audit-trail-panel").textContent).toContain("charge_target_pct");

    fireEvent.click(screen.getByText(/^观测回执 \(/));
    await waitFor(() =>
      expect(screen.getByTestId("audit-trail-panel").textContent).toContain("quarantined"),
    );
  });
});
