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
  DecisionRationalePanel,
  DisturbancePanel,
  INJECTION_PRESETS,
  PlanApprovalPanel,
  resolveDefaultsForEventType,
  resolvePresetTargets,
  validateCommandBeforeSubmit,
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
    {
      command_id: "CMD-Q-1",
      actor: "operator",
      expected_revision: 2,
      action: "run.cancel",
      args: {},
      status: "queued",
      outbox_status: "queued",
      revision: null,
      error: null,
      created_at: "2026-12-15T00:01:10Z",
      updated_at: "2026-12-15T00:01:10Z",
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
    {
      action_id: "UA-3",
      actor: "operator",
      action: "reject",
      target: "R-CONF:P2",
      reason: null,
      diff: null,
      created_at: "2026-12-15T00:00:50Z",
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
    {
      receipt_id: 2,
      source: "console-operator",
      event_id: "OBS-2",
      entity_id: "V02",
      field: "soc_pct",
      outcome: "applied",
      before_value: 50,
      after_value: 52,
    },
  ],
  jobs: [
    {
      job_id: "JOB-INJ-1",
      op: "run.inject",
      status: "failed",
      sim_time_min: 60,
      failure: "refused",
      error: "no charger called C01",
      created_at: "2026-12-15T00:01:00Z",
      finished_at: "2026-12-15T00:01:01Z",
    },
    {
      job_id: "JOB-ADV-1",
      op: "run.advance",
      status: "completed",
      sim_time_min: 120,
      failure: null,
      error: null,
      created_at: "2026-12-15T00:02:00Z",
      finished_at: "2026-12-15T00:02:05Z",
    },
    {
      job_id: "JOB-RUN-1",
      op: "run.advance",
      status: "running",
      sim_time_min: 130,
      failure: null,
      error: null,
      created_at: "2026-12-15T00:03:00Z",
      finished_at: null,
    },
  ],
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
    expect(resolvePresetTargets(INJECTION_PRESETS[0]!, { scenarioId: "S006" }).targetId).toBe(
      "S006-C01",
    );
    expect(resolvePresetTargets(INJECTION_PRESETS[1]!, { scenarioId: "S006" }).targetId).toBe(
      "all_edges",
    );
    expect(resolvePresetTargets(INJECTION_PRESETS[2]!, { scenarioId: "S006" }).targetId).toBe(
      "task_arrival_stream",
    );
    expect(resolvePresetTargets(INJECTION_PRESETS[7]!, { scenarioId: "S006" }).targetId).toBe(
      "S006-T001",
    );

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
    fireEvent.click(screen.getByText("质量2 · 电量异常跳变"));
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
    expect(screen.getByTestId("action-receipt-bar").textContent).toContain("状态版本 v3");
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
    await waitFor(() =>
      expect(screen.getByText(/提交审批失败：Stale revision conflict/)).toBeDefined(),
    );
  });

  it("surfaces PlanApprovalPanel propose failure and translates give_up action in DecisionRationalePanel", async () => {
    const { rerender } = render(
      <Providers>
        <PlanApprovalPanel
          plans={PLANS_FIXTURE}
          canPropose
          onPropose={async () => {
            throw new Error("Run already ended");
          }}
          onDecide={vi.fn()}
        />
      </Providers>,
    );
    fireEvent.click(screen.getByTestId("propose-plan-btn"));
    await waitFor(() => expect(screen.getByTestId("propose-plan-error")).toBeDefined());
    expect(screen.getByTestId("propose-plan-error").textContent).toContain("Run already ended");

    rerender(
      <Providers>
        <DecisionRationalePanel
          page={{
            run_id: "R-GU",
            total: 1,
            offset: 0,
            limit: 100,
            items: [
              {
                run_id: "R-GU",
                decision_seq: 1,
                plan_id: "P-GU",
                sim_time_min: 12,
                trigger: "task.released",
                action_type: "give_up",
                task_id: "S006-T001",
                vehicle_id: null,
                charger_id: null,
                rationale: "No feasible vehicle",
                candidates: [],
                objective_value: 0,
                compute_ms: 1,
                inputs_hash: "c".repeat(64),
              },
            ],
          }}
        />
      </Providers>,
    );
    expect(screen.getByTestId("decision-rationale-panel").textContent).toContain(
      "未派单 (give_up)",
    );
  });

  it("renders AuditTrailPanel across Commands, User Actions, and Observation Receipts tabs", async () => {
    render(
      <Providers>
        <AuditTrailPanel audit={AUDIT_FIXTURE} />
      </Providers>,
    );

    expect(screen.getByTestId("audit-trail-panel").textContent).toContain("Stale revision");
    expect(screen.getByTestId("audit-trail-panel").textContent).toContain("v2");

    fireEvent.click(screen.getByText(/人工审批记录/));
    await waitFor(() =>
      expect(screen.getByTestId("audit-trail-panel").textContent).toContain("UA-1"),
    );
    expect(screen.getByTestId("audit-trail-panel").textContent).toContain("charge_target_pct");

    fireEvent.click(screen.getByText(/^观测回执 \(/));
    await waitFor(() =>
      expect(screen.getByTestId("audit-trail-panel").textContent).toContain("已隔离"),
    );
    // Verify original 3-tab baseline (命令回执 / 人工审批记录 / 观测回执) while showing job execution evidence inside
    expect(screen.getByTestId("audit-trail-panel").querySelectorAll('[role="tab"]').length).toBe(3);
    expect(screen.getByTestId("audit-trail-panel").textContent).toContain("JOB-INJ-1");
  });

  it("renders disabled guidance on DisturbancePanel and DecisionRationalePanel filter/empty states", async () => {
    const { rerender } = render(
      <Providers>
        <DisturbancePanel
          disabled
          currentRevision={2}
          currentSimTimeMin={120.2}
          scenarioId="S006"
          onSubmitCommand={vi.fn()}
        />
      </Providers>,
    );
    expect(screen.getByText(/当前运行已结束或未选中/)).toBeDefined();
    expect((screen.getByLabelText("目标实体") as HTMLInputElement).value).toBe("S006-C01");
    fireEvent.change(screen.getByLabelText("事件编号"), { target: { value: "EVT-NEW" } });
    fireEvent.change(screen.getByLabelText("目标实体"), { target: { value: "S006-C02" } });

    const typeCombo = screen.getByRole("combobox", { name: "扰动类型" });
    fireEvent.mouseDown(typeCombo);
    fireEvent.click(await screen.findByText("车辆临时延误 (vehicle_delay)"));

    rerender(
      <Providers>
        <DecisionRationalePanel
          page={{
            run_id: "R-1",
            total: 25,
            offset: 0,
            limit: 100,
            items: [
              {
                run_id: "R-1",
                decision_seq: 1,
                plan_id: "P1",
                sim_time_min: 10,
                trigger: "soc.low",
                action_type: "charge",
                task_id: null,
                vehicle_id: "S006-V01",
                charger_id: "S006-C01",
                rationale: "Need charge before next task",
                candidates: Array.from({ length: 7 }, (_, i) => ({
                  outcome: i === 0 ? "selected" : "rejected",
                  score: i === 0 ? 1 : "bad",
                  action: { charger_id: `C0${i}` },
                })),
                objective_value: 1,
                compute_ms: 2.5,
                inputs_hash: "b".repeat(64),
              },
            ],
          }}
        />
      </Providers>,
    );
    expect(screen.getByTestId("decision-rationale-panel").textContent).toContain(
      "显示最近 1 / 共 25 条",
    );
    const expandBtn = document.querySelector(".ant-table-row-expand-icon");
    if (expandBtn) fireEvent.click(expandBtn);
    await waitFor(() =>
      expect(screen.getByTestId("decision-rationale-panel").textContent).toContain("仅展示前 6 项"),
    );
    fireEvent.change(screen.getByLabelText("筛选决策理由"), { target: { value: "NOMATCH" } });
    await waitFor(() => expect(screen.getByText(/当前筛选条件下暂无匹配决策/)).toBeDefined());
  });

  it("synchronizes dropdown change to valid vehicle target & current clock, preserves empty global target, and keeps 3 audit tabs", async () => {
    const submittedCmds: Array<{ action: string; args: Record<string, unknown> }> = [];
    const onSubmitCommand = vi.fn(async (sub) => {
      submittedCmds.push({ action: sub.action, args: sub.args });
      return {
        command_id: sub.command_id,
        run_id: "R-S006",
        actor: "operator",
        expected_revision: sub.expected_revision,
        action: sub.action,
        args: sub.args,
        status: "acknowledged" as const,
        revision: sub.expected_revision + 1,
        error: null,
        created_at: "2026-12-16T00:00:00Z",
        updated_at: "2026-12-16T00:00:00Z",
      };
    });

    const { rerender } = render(
      <Providers>
        <DisturbancePanel
          disabled={false}
          currentRevision={1}
          currentSimTimeMin={0}
          scenarioId="S006"
          chargerIds={["S006-C01", "S006-C02", "S006-C03"]}
          vehicleIds={["S006-V01", "S006-V02"]}
          taskIds={["S006-T001"]}
          onSubmitCommand={onSubmitCommand}
        />
      </Providers>,
    );

    rerender(
      <Providers>
        <DisturbancePanel
          disabled={false}
          currentRevision={2}
          currentSimTimeMin={72.2}
          scenarioId="S006"
          chargerIds={["S006-C01", "S006-C02", "S006-C03"]}
          vehicleIds={["S006-V01", "S006-V02"]}
          taskIds={["S006-T001"]}
          onSubmitCommand={onSubmitCommand}
        />
      </Providers>,
    );

    const typeCombo = screen.getByRole("combobox", { name: "扰动类型" });
    fireEvent.mouseDown(typeCombo);
    fireEvent.click(await screen.findByText("车辆临时延误 (vehicle_delay)"));
    fireEvent.click(screen.getByTestId("submit-command-btn"));

    await waitFor(() => expect(submittedCmds).toHaveLength(1));
    expect(submittedCmds[0]!.args.event_type).toBe("vehicle_delay");
    expect(submittedCmds[0]!.args.target_id).toBe("S006-V01");
    expect(Number(submittedCmds[0]!.args.start_min)).toBeGreaterThanOrEqual(72.2);

    fireEvent.mouseDown(typeCombo);
    fireEvent.click(await screen.findByText("紧急任务集中到达 (urgent_task_surge)"));
    fireEvent.change(screen.getByLabelText("目标实体"), { target: { value: "" } });
    fireEvent.click(screen.getByTestId("submit-command-btn"));

    await waitFor(() => expect(submittedCmds).toHaveLength(2));
    expect(submittedCmds[1]!.args.event_type).toBe("urgent_task_surge");
    expect(submittedCmds[1]!.args.target_id).toBe("");

    // Verify client-side contract validation catches all incompatible disturbance & quality inputs
    expect(
      validateCommandBeforeSubmit({
        kind: "disturbance",
        eventType: "charger_outage",
        targetId: "S006-C99",
        startMin: 10,
        durationMin: 0,
        magnitude: 1,
        currentSimTimeMin: 20,
        scenarioId: "S006",
        chargerIds: ["S006-C01"],
      }).valid,
    ).toBe(false);
    expect(
      validateCommandBeforeSubmit({
        kind: "disturbance",
        eventType: "vehicle_delay",
        targetId: "S006-C01",
        startMin: 30,
        durationMin: 20,
        magnitude: 1,
        currentSimTimeMin: 20,
        scenarioId: "S006",
        vehicleIds: ["S006-V01"],
      }).valid,
    ).toBe(false);
    expect(
      validateCommandBeforeSubmit({
        kind: "disturbance",
        eventType: "travel_time_surge",
        targetId: "N00-N01",
        startMin: 20,
        durationMin: 30,
        magnitude: 1.5,
        currentSimTimeMin: 20,
      }).valid,
    ).toBe(false);
    expect(
      validateCommandBeforeSubmit({
        kind: "disturbance",
        eventType: "urgent_task_surge",
        targetId: "N05",
        startMin: 20,
        durationMin: 30,
        magnitude: 0,
        currentSimTimeMin: 20,
      }).valid,
    ).toBe(false);
    expect(
      validateCommandBeforeSubmit({
        kind: "quality",
        eventType: "duplicate_task",
        targetId: "S006-T999",
        startMin: 20,
        durationMin: 0,
        magnitude: 1,
        currentSimTimeMin: 20,
        scenarioId: "S006",
        taskIds: ["S006-T001"],
      }).valid,
    ).toBe(false);
    expect(
      validateCommandBeforeSubmit({
        kind: "quality",
        eventType: "stale_charger_status",
        targetId: "S006-C99",
        startMin: 20,
        durationMin: 0,
        magnitude: 1,
        currentSimTimeMin: 20,
        scenarioId: "S006",
        chargerIds: ["S006-C01"],
      }).valid,
    ).toBe(false);
    expect(
      validateCommandBeforeSubmit({
        kind: "quality",
        eventType: "missing_soc",
        targetId: "",
        startMin: 20,
        durationMin: 0,
        magnitude: 1,
        currentSimTimeMin: 20,
        scenarioId: "S006",
        vehicleIds: ["S006-V01"],
      }).valid,
    ).toBe(false);
    expect(
      validateCommandBeforeSubmit({
        kind: "disturbance",
        eventType: "charger_outage",
        targetId: "",
        startMin: 20,
        durationMin: 30,
        magnitude: 1,
        currentSimTimeMin: 20,
      }).valid,
    ).toBe(false);
    expect(
      validateCommandBeforeSubmit({
        kind: "disturbance",
        eventType: "vehicle_delay",
        targetId: "",
        startMin: 20,
        durationMin: 20,
        magnitude: 1,
        currentSimTimeMin: 20,
      }).valid,
    ).toBe(false);
    expect(resolveDefaultsForEventType("unknown_type", { scenarioId: "S006" }).targetId).toBe("");

    // Verify sequential dropdown switches generate DISTINCT auto event IDs while preserving manual input
    expect(submittedCmds[0]!.args.event_id).not.toBe(submittedCmds[1]!.args.event_id);

    // Manual event ID is preserved on submit (for retry / intentional dedup), while preset click generates a new auto ID
    fireEvent.change(screen.getByLabelText("事件编号"), { target: { value: "MANUAL-DEDUP-1" } });
    fireEvent.click(screen.getByTestId("submit-command-btn"));
    await waitFor(() => expect(submittedCmds).toHaveLength(3));
    expect(submittedCmds[2]!.args.event_id).toBe("MANUAL-DEDUP-1");
    expect((screen.getByLabelText("事件编号") as HTMLInputElement).value).toBe("MANUAL-DEDUP-1");

    fireEvent.click(screen.getByRole("button", { name: /扰动1/ }));
    const autoAfterPreset = (screen.getByLabelText("事件编号") as HTMLInputElement).value;
    expect(autoAfterPreset).toBe("DIST-CHARGER_OUTAGE-02");
    fireEvent.click(screen.getByText("四类数据质量用例"));
    expect((screen.getByLabelText("事件编号") as HTMLInputElement).value).toMatch(
      /^OBS-MISSING_SOC-/,
    );
    fireEvent.click(screen.getByText("四类扰动注入"));
    const autoAfterSegment = (screen.getByLabelText("事件编号") as HTMLInputElement).value;
    expect(autoAfterSegment).toBe("DIST-CHARGER_OUTAGE-03");
    fireEvent.click(screen.getByTestId("submit-command-btn"));
    await waitFor(() => expect(submittedCmds).toHaveLength(4));
    expect(submittedCmds[3]!.args.event_id).toBe(autoAfterSegment);
    expect((screen.getByLabelText("事件编号") as HTMLInputElement).value).toBe(
      "DIST-CHARGER_OUTAGE-04",
    );
  });
});
