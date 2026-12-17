import { describe, expect, it } from "vitest";

import { simEventExamples } from "@/shared/api/generated/examples";
import type { SimEvent } from "@/shared/api/generated/sim-event.v1";

import {
  apply,
  buildHydrateContextFromScenario,
  createInitialWorldState,
  formatShiftClock,
  hydrateFromSnapshot,
  MAX_LOG_ENTRIES,
} from "./apply";

describe("apply(state, event)", () => {
  it("applies every event in the v1 catalog cleanly without mutating prior state", () => {
    const initial = createInitialWorldState();
    let state = initial;

    for (const event of simEventExamples as readonly SimEvent[]) {
      const prevSnapshot = JSON.stringify(state);
      const next = apply(state, event);
      expect(JSON.stringify(state)).toBe(prevSnapshot);
      expect(next.lastSeq).toBe(event.seq);
      state = next;
    }

    expect(state.runId).toBe("RUN-7F3A");
    expect(state.status).toBe("finished");
    expect(state.outcome).toBe("completed");
    expect(state.running).toBe(false);
    expect(state.simTimeMin).toBe(480);

    // Task assertions
    expect(state.tasks["S003-T003"]?.status).toBe("completed");
    expect(state.tasks["S003-T003"]?.onTime).toBe(true);
    expect(state.tasks["S003-T028"]?.status).toBe("unassigned_no_feasible_vehicle");

    // Vehicle assertions
    expect(state.vehicles["S003-V04"]?.activity).toBe("idle");
    expect(state.vehicles["S003-V04"]?.nodeId).toBe("N07");
    expect(state.vehicles["S003-V02"]?.qualityStatus).toBe("missing_soc");
    expect(state.vehicles["S003-V02"]?.socAlert).toBe("invalid");
    expect(state.vehicles["S003-V07"]?.delayedUntilMin).toBe(168.5);

    // Charger & charge session assertions
    expect(state.chargers["S003-C02"]?.status).toBe("available");
    expect(state.chargers["S003-C03"]?.status).toBe("stale");
    expect(Object.values(state.chargeSessions)).toHaveLength(1);
    expect(state.vehicles["S003-V01"]?.socPct).toBe(15.8);
    expect(state.vehicles["S003-V01"]?.socAlert).toBe("critical");

    // Disturbance, quality, and plan assertions
    expect(state.disturbances["S003-D01"]?.status).toBe("expired");
    expect(Object.keys(state.qualityRecords)).toHaveLength(3);
    expect(state.plans["PLAN-0001"]?.status).toBe("superseded");
    expect(state.plans["PLAN-0001"]?.supersededBy).toBe("PLAN-0002");
    expect(state.plans["PLAN-0002"]?.status).toBe("approved");
    expect(state.plans["PLAN-0003"]?.status).toBe("rejected");
    expect(state.plans["PLAN-0003"]?.reason).toBe("keeps V02 busy past its reserve");
  });

  it("drops duplicate or older events idempotently by seq", () => {
    const first = apply(createInitialWorldState(), simEventExamples[0]!);
    const second = apply(first, simEventExamples[0]!);
    expect(second).toBe(first);

    const lowerSeq: SimEvent = { ...simEventExamples[0]!, seq: 0 };
    expect(apply(first, lowerSeq)).toBe(first);
  });

  it("handles vehicle arrival/completion under delay, quarantine, and post-shift completion", () => {
    let state = createInitialWorldState("RUN-1", 480);
    state = apply(state, {
      seq: 1,
      t: 0,
      type: "vehicle.idle",
      entity: "V01",
      payload: { vehicle_id: "V01", node_id: "N01", since_min: 0, soc_pct: 60 },
    });
    state = apply(state, {
      seq: 2,
      t: 10,
      type: "vehicle.delayed",
      entity: "V01",
      payload: {
        vehicle_id: "V01",
        delay_min: 30,
        until_min: 40,
        reason: "disturbance",
        task_id: null,
      },
    });
    expect(state.vehicles["V01"]?.activity).toBe("unavailable");

    // Arrival after work was released while delayed settles back to unavailable.
    state = apply(state, {
      seq: 3,
      t: 15,
      type: "vehicle.arrived",
      entity: "V01",
      payload: {
        vehicle_id: "V01",
        node_id: "N02",
        arrive_min: 15,
        soc_pct: 58,
        distance_km: 0.8,
        task_id: null,
      },
    });
    expect(state.vehicles["V01"]?.activity).toBe("unavailable");

    // Post-shift task completion + quarantine while busy.
    state = apply(state, {
      seq: 4,
      t: 470,
      type: "task.started",
      entity: "T01",
      payload: { task_id: "T01", vehicle_id: "V02", start_min: 470 },
    });
    state = apply(state, {
      seq: 5,
      t: 475,
      type: "soc.invalid",
      entity: "V02",
      payload: { soc_pct: 120, fault_type: "soc_outlier" },
    });
    expect(state.vehicles["V02"]?.activity).toBe("handling");
    state = apply(state, {
      seq: 6,
      t: 485,
      type: "task.completed",
      entity: "T01",
      payload: {
        task_id: "T01",
        vehicle_id: "V02",
        start_min: 470,
        finish_min: 485,
        deadline_min: 480,
        tardiness_min: 5,
        on_time: false,
        energy_kwh: 10,
      },
    });
    expect(state.tasks["T01"]?.status).toBe("completed_after_shift");
    expect(state.vehicles["V02"]?.activity).toBe("quarantined");
  });

  it("caps log length at MAX_LOG_ENTRIES and formats shift clock", () => {
    let state = createInitialWorldState("RUN-LOG");
    for (let i = 1; i <= MAX_LOG_ENTRIES + 15; i++) {
      state = apply(state, {
        seq: i,
        t: i,
        type: "charger.restored",
        entity: "C01",
        payload: { restored_min: i },
      });
    }
    expect(state.log).toHaveLength(MAX_LOG_ENTRIES);
    expect(state.log[0]?.seq).toBe(16);
    expect(state.log[MAX_LOG_ENTRIES - 1]?.seq).toBe(MAX_LOG_ENTRIES + 15);
    expect(formatShiftClock(0)).toBe("00:00");
    expect(formatShiftClock(125.9)).toBe("02:05");
  });

  it("hydrates vehicles, tasks, chargers, outages and disturbances from snapshot state", () => {
    const base = createInitialWorldState();
    const hydrated = hydrateFromSnapshot(
      base,
      {
        run_id: "RUN-SNAP",
        snapshot_seq: 4,
        sim_time_min: 45,
        last_event_seq: 32,
        state: {
          scenario_id: "S003",
          policy: "rolling_heuristic",
          kernel: { finished: null },
          world: {
            vehicles: [
              {
                vehicle_id: "S003-V01",
                activity: "moving_empty",
                stands: { node_id: "N01", soc_kwh: 70, from_min: 44 },
                when_free: { node_id: "N03", soc_kwh: 65, from_min: 50 },
                charger_id: null,
                quality: "valid",
                level: "low",
                work: [{ assignment: { task_id: "S003-T01" } }],
                on_the_way: {
                  from_node: "N01",
                  to_node: "N03",
                  depart_min: 44,
                  arrive_min: 48,
                },
                delayed_until_min: null,
              },
              {
                vehicle_id: "S003-V02",
                activity: "charging",
                stands: { node_id: "N06", soc_kwh: 40, from_min: 40 },
                when_free: { node_id: "N06", soc_kwh: 80, from_min: 60 },
                charger_id: "S003-C02",
                quality: "missing_soc",
                level: "critical",
                work: [],
                on_the_way: null,
                delayed_until_min: 70,
              },
            ],
            dynamic_tasks: [
              {
                task_id: "DYN-1",
                origin_node: "N02",
                destination_node: "N09",
                release_min: 40,
                deadline_min: 80,
                priority: 1,
              },
            ],
            tasks: [
              {
                task_id: "S003-T01",
                status: "assigned",
                vehicle_id: "S003-V01",
                planned_start_min: 48,
                planned_finish_min: 72,
              },
              {
                task_id: "DYN-1",
                status: "released",
                vehicle_id: null,
                planned_start_min: null,
                planned_finish_min: null,
              },
            ],
            chargers: [
              {
                charger_id: "S003-C02",
                status: "occupied",
                bookings: [
                  {
                    booking_id: "B1",
                    vehicle_id: "S003-V02",
                    task_id: "S003-T02",
                    window: { start_min: 40, end_min: 60 },
                    status: "active",
                    energy_kwh: 40,
                    plan_version: 1,
                  },
                ],
                outages: {
                  D1: { start_min: 100, end_min: 145 },
                },
                stale_pending: true,
              },
            ],
            disturbances: [
              {
                event_id: "D1",
                event_type: "charger_outage",
                target_id: "S003-C02",
                magnitude: 1,
                unit: "charger_count",
                start_min: 100,
                duration_min: 45,
              },
            ],
            active_disturbances: ["D1"],
          },
        },
      },
      {
        batteryCapacities: { "S003-V01": 140, "S003-V02": 100 },
        shiftLengthMin: 480,
      },
    );

    expect(hydrated.runId).toBe("RUN-SNAP");
    expect(hydrated.lastSeq).toBe(32);
    expect(hydrated.vehicles["S003-V01"]?.socPct).toBe(50);
    expect(hydrated.vehicles["S003-V01"]?.socAlert).toBe("low");
    expect(hydrated.vehicles["S003-V01"]?.path).toEqual(["N01", "N03"]);
    expect(hydrated.vehicles["S003-V02"]?.socAlert).toBe("invalid");
    expect(hydrated.tasks["DYN-1"]?.originNode).toBe("N02");
    expect(hydrated.chargers["S003-C02"]?.currentVehicleId).toBe("S003-V02");
    expect(hydrated.chargers["S003-C02"]?.stalePending).toBe(true);
    expect(hydrated.disturbances["D1"]?.status).toBe("applied");
    expect(hydrated.disturbances["D1"]?.endMin).toBe(145);
  });

  it("covers pending-stale charger transitions, plan/disturbance fallbacks, and terminal outcomes", () => {
    let state = createInitialWorldState("RUN-EDGE");
    // Plan approved without prior proposal + disturbance applied/expired without optional fields
    state = apply(state, {
      seq: 1,
      t: 0,
      type: "run.started",
      entity: "RUN-EDGE",
      payload: { run_id: "RUN-EDGE", sim_time_min: 0, speed: 1 },
    });
    state = apply(state, {
      seq: 2,
      t: 5,
      type: "charge.started",
      entity: "V01",
      payload: {
        vehicle_id: "V01",
        charger_id: "C01",
        start_min: 5,
        wait_min: 0,
        soc_before_pct: 25,
        planned_end_min: 30,
      },
    });
    // Charger stale while occupied marks stalePending, then charge.ended sets status=stale
    state = apply(state, {
      seq: 3,
      t: 10,
      type: "charger.stale",
      entity: "C01",
      payload: { stale_since_min: 6 },
    });
    expect(state.chargers["C01"]?.status).toBe("occupied");
    expect(state.chargers["C01"]?.stalePending).toBe(true);
    state = apply(state, {
      seq: 4,
      t: 25,
      type: "charge.ended",
      entity: "V01",
      payload: {
        vehicle_id: "V01",
        charger_id: "C01",
        start_min: 5,
        end_min: 25,
        energy_kwh: 20,
        soc_before_pct: 25,
        soc_after_pct: 55,
        wait_min: 0,
        reason: "need_covered",
      },
    });
    expect(state.chargers["C01"]?.status).toBe("stale");

    // Outage + quality.stale while out_of_service sets stalePending, then restored sets stale
    state = apply(state, {
      seq: 5,
      t: 30,
      type: "charger.outage",
      entity: "C01",
      payload: { until_min: 50 },
    });
    state = apply(state, {
      seq: 6,
      t: 35,
      type: "quality.stale",
      entity: "C01",
      payload: {
        case_id: "Q1",
        entity_type: "charger",
        entity_id: "C01",
        fault_type: "stale_charger_status",
        handling: "mark_stale",
      },
    });
    expect(state.chargers["C01"]?.stalePending).toBe(true);
    state = apply(state, {
      seq: 7,
      t: 50,
      type: "charger.restored",
      entity: "C01",
      payload: { restored_min: 50 },
    });
    expect(state.chargers["C01"]?.status).toBe("stale");

    // soc.critical followed by soc.low retains critical; task.unassigned cancelled; charge.cancelled
    state = apply(state, {
      seq: 8,
      t: 51,
      type: "soc.critical",
      entity: "V02",
      payload: { soc_pct: 16, reserve_pct: 15 },
    });
    state = apply(state, {
      seq: 9,
      t: 52,
      type: "soc.low",
      entity: "V02",
      payload: { soc_pct: 17 },
    });
    expect(state.vehicles["V02"]?.socAlert).toBe("critical");

    state = apply(state, {
      seq: 10,
      t: 53,
      type: "task.unassigned",
      entity: "T09",
      payload: { task_id: "T09", vehicle_id: "V01", reason: "cancelled" },
    });
    expect(state.tasks["T09"]?.status).toBe("cancelled");

    state = apply(state, {
      seq: 11,
      t: 54,
      type: "charge.cancelled",
      entity: "V99",
      payload: {
        vehicle_id: "V99",
        charger_id: "C01",
        cancelled_at_min: 54,
        reservation_start_min: 60,
        reason: "preempted",
      },
    });
    state = apply(state, {
      seq: 12,
      t: 55,
      type: "plan.approved",
      entity: "PLAN-NEW",
      payload: {
        plan_id: "PLAN-NEW",
        plan_version: 1,
        reason: null,
        actor: null,
        superseded_by: null,
      },
    });
    expect(state.plans["PLAN-NEW"]?.status).toBe("approved");

    state = apply(state, {
      seq: 13,
      t: 56,
      type: "disturbance.applied",
      entity: "D9",
      payload: {
        disturbance_id: "D9",
        event_type: "travel_time_surge",
        target_id: "all_edges",
        magnitude: 1.2,
        unit: "travel_time_multiplier",
      },
    });
    state = apply(state, {
      seq: 14,
      t: 60,
      type: "disturbance.expired",
      entity: "D9",
      payload: {
        disturbance_id: "D9",
        event_type: "travel_time_surge",
        target_id: "all_edges",
        magnitude: 1.2,
        unit: "travel_time_multiplier",
      },
    });
    expect(state.disturbances["D9"]?.status).toBe("expired");

    state = apply(state, {
      seq: 15,
      t: 100,
      type: "run.finished",
      entity: "RUN-EDGE",
      payload: { run_id: "RUN-EDGE", sim_time_min: 100, speed: 0, outcome: "cancelled" },
    });
    expect(state.status).toBe("cancelled");

    // Empty/minimal snapshot hydration preserves prior entities and maps cancelled kernel status.
    const minHydrated = hydrateFromSnapshot(state, {
      run_id: "RUN-EDGE",
      snapshot_seq: 2,
      sim_time_min: 100,
      last_seq: 15,
      state: { kernel: { finished: "failed" }, world: { vehicles: [null, {}] } },
    });
    expect(minHydrated.status).toBe("failed");
    expect(minHydrated.outcome).toBe("failed");
  });

  it("marks snapshot vehicle SOC as unknown when capacity or soc_kwh is missing and computes exact 80% for 120/150 kWh", () => {
    const snap = {
      run_id: "R-SOC",
      snapshot_seq: 1,
      sim_time_min: 25.5,
      last_event_seq: 9,
      state: {
        world: {
          vehicles: [
            {
              vehicle_id: "S006-V01",
              activity: "idle",
              stands: { node_id: "N00", soc_kwh: 120 },
              when_free: { from_min: 25.5 },
              quality: "valid",
            },
          ],
          tasks: [],
          chargers: [],
        },
      },
    };
    const withoutCap = hydrateFromSnapshot(createInitialWorldState("R-SOC"), snap);
    expect(withoutCap.vehicles["S006-V01"]?.socUnknown).toBe(true);

    const ctx = buildHydrateContextFromScenario({
      shift_length_min: 480,
      vehicles: [
        {
          vehicle_id: "S006-V01",
          battery_capacity_kwh: 150,
        },
      ],
    });
    const withCap = hydrateFromSnapshot(createInitialWorldState("R-SOC"), snap, ctx);
    expect(withCap.vehicles["S006-V01"]?.socPct).toBe(80);
    expect(withCap.vehicles["S006-V01"]?.socUnknown).toBe(false);

    // Valid SOC events (charge.started, soc.low, soc.critical) clear socUnknown while soc.invalid preserves quality fault
    const afterChargeStart = apply(withoutCap, {
      seq: 10,
      t: 26,
      type: "charge.started",
      entity: "S006-V01",
      payload: {
        vehicle_id: "S006-V01",
        charger_id: "S006-C01",
        start_min: 26,
        wait_min: 0,
        soc_before_pct: 31.5,
        planned_end_min: 45,
      },
    });
    expect(afterChargeStart.vehicles["S006-V01"]?.socPct).toBe(31.5);
    expect(afterChargeStart.vehicles["S006-V01"]?.socUnknown).toBe(false);

    const afterSocLow = apply(withoutCap, {
      seq: 10,
      t: 26,
      type: "soc.low",
      entity: "S006-V01",
      payload: { soc_pct: 28, threshold_pct: 30 },
    });
    expect(afterSocLow.vehicles["S006-V01"]?.socPct).toBe(28);
    expect(afterSocLow.vehicles["S006-V01"]?.socUnknown).toBe(false);
    expect(afterSocLow.vehicles["S006-V01"]?.socAlert).toBe("low");

    const afterSocCritical = apply(withoutCap, {
      seq: 10,
      t: 26,
      type: "soc.critical",
      entity: "S006-V01",
      payload: { soc_pct: 12, reserve_pct: 15 },
    });
    expect(afterSocCritical.vehicles["S006-V01"]?.socPct).toBe(12);
    expect(afterSocCritical.vehicles["S006-V01"]?.socUnknown).toBe(false);
    expect(afterSocCritical.vehicles["S006-V01"]?.socAlert).toBe("critical");
  });
});
