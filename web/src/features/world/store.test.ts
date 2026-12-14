import { act, render } from "@testing-library/react";
import { createElement } from "react";
import { describe, expect, it, vi } from "vitest";

import { simEventExamples } from "@/shared/api/generated/examples";
import type { EventPage } from "@/shared/api/generated/event-page.v1";
import type { SimEvent } from "@/shared/api/generated/sim-event.v1";
import type { Snapshot } from "@/shared/api/generated/snapshot.v1";

import { apply, createInitialWorldState } from "./apply";
import { PLAYOUT_S, type ReplayFetcher, useWorldSelect, useWorldState, WorldStore } from "./store";

function makeEvents(count: number, startSeq = 1): SimEvent[] {
  const out: SimEvent[] = [];
  for (let i = 0; i < count; i++) {
    const seq = startSeq + i;
    const t = Number(((i * 480) / count).toFixed(4));
    const vIdx = (i % 10) + 1;
    const vehicleId = `S003-V${String(vIdx).padStart(2, "0")}`;
    const fromNode = `N${String(i % 12).padStart(2, "0")}`;
    const toNode = `N${String((i + 1) % 12).padStart(2, "0")}`;
    if (i % 2 === 0) {
      out.push({
        seq,
        t,
        type: "vehicle.departed",
        entity: vehicleId,
        payload: {
          vehicle_id: vehicleId,
          from_node: fromNode,
          to_node: toNode,
          path: [fromNode, toNode],
          purpose: i % 4 === 0 ? "loaded" : "empty",
          depart_min: t,
          arrive_min: t + 0.02,
          soc_pct: Math.max(18, 80 - (i % 50)),
        },
      });
    } else {
      out.push({
        seq,
        t,
        type: "vehicle.arrived",
        entity: vehicleId,
        payload: {
          vehicle_id: vehicleId,
          node_id: toNode,
          arrive_min: t,
          soc_pct: Math.max(18, 80 - (i % 50)),
          distance_km: 0.65,
          task_id: null,
        },
      });
    }
  }
  return out;
}

describe("WorldStore", () => {
  it("reorders out-of-order arrivals by seq and ignores duplicate events", () => {
    let now = 1000;
    const storeA = new WorldStore({ nowMs: () => now, notifyIntervalMs: 0, reorderGraceMs: 50 });
    const storeB = new WorldStore({ nowMs: () => now, notifyIntervalMs: 0, reorderGraceMs: 50 });

    const sample = (simEventExamples as readonly SimEvent[]).slice(0, 10);

    // Baseline sequential ingestion.
    storeA.ingestEvents(sample, { immediate: true });

    // Out-of-order + duplicate ingestion across separate bursts.
    storeB.ingestEvents([sample[0]!, sample[2]!]);
    expect(storeB.getHighWaterSeq()).toBe(3);
    storeB.syncClock(100, 1, false, now);
    now += 10;
    // seq 2 hasn't arrived yet and grace window (50ms) hasn't expired -> seq 3 stays buffered.
    storeB.tick(now);
    expect(storeB.state.lastSeq).toBe(1);

    // Duplicate seq 1 & seq 3 + missing seq 2 + rest out-of-order.
    storeB.ingestEvents([sample[0]!, sample[2]!, sample[1]!, sample[5]!, sample[4]!, sample[3]!]);
    storeB.ingestEvents([sample[7]!, sample[6]!, sample[9]!, sample[8]!, sample[9]!]);
    now += 1000;
    storeB.syncClock(500, 1, false, now);
    storeB.tick(now);

    expect(storeB.state.lastSeq).toBe(sample[9]!.seq);
    expect(storeB.state.vehicles).toEqual(storeA.state.vehicles);
    expect(storeB.state.tasks).toEqual(storeA.state.tasks);
    expect(storeB.state.plans).toEqual(storeA.state.plans);
    expect(storeB.getEventLog().map((e) => e.seq)).toEqual(sample.map((e) => e.seq));
  });

  it("releases permanently missing sequence gaps once reorderGraceMs elapses", () => {
    let now = 0;
    const store = new WorldStore({ nowMs: () => now, notifyIntervalMs: 0, reorderGraceMs: 50 });
    const e1 = simEventExamples[0]!;
    const e3 = simEventExamples[2]!;

    store.ingestEvents([e1, e3]);
    store.syncClock(10, 1, false, now);
    store.tick(now);
    expect(store.state.lastSeq).toBe(1);

    now += 60;
    // Also buffer e4 arriving at t=60 so promoteExpiredReorder drains e3 -> contiguous e4!
    store.ingestEvents([
      {
        seq: 4,
        t: 162.99300000000002,
        type: "charger.restored",
        entity: "C01",
        payload: { restored_min: 162.99300000000002 },
      },
      {
        seq: 5,
        t: 162.993,
        type: "charger.restored",
        entity: "C02",
        payload: { restored_min: 162.993 },
      },
    ]);
    store.syncClock(200, 1, false, now);
    store.tick(now);
    expect(store.state.lastSeq).toBe(5);
  });

  it("maintains 0.25s playout delay and calibrates clock smoothly without snapping on small drift", () => {
    let now = 0;
    const store = new WorldStore({ nowMs: () => now, notifyIntervalMs: 0 });
    store.syncClock(10, 2, false, now);

    // At t=0ms, client clock is 0.25s * 2 = 0.5 behind server (9.5).
    expect(store.simNow(now)).toBeCloseTo(10 - PLAYOUT_S * 2, 5);

    const e1: SimEvent = {
      seq: 1,
      t: 9.8,
      type: "charger.restored",
      entity: "C01",
      payload: { restored_min: 9.8 },
    };
    store.ingestEvents([e1]);
    store.tick(now);
    expect(store.state.lastSeq).toBe(0); // Held in 0.25s playout buffer

    // Advance 200ms -> clock moves to 9.9 -> event at 9.8 is applied.
    now += 200;
    store.tick(now);
    expect(store.state.lastSeq).toBe(1);

    // Small drift nudges rate within ±10% instead of snapping.
    store.syncClock(10.6, 2, false, now);
    expect(store.clock.rate).toBeGreaterThan(1);
    expect(store.clock.rate).toBeLessThanOrEqual(1.1);

    // Large drift or pause snaps cleanly.
    store.syncClock(50, 2, true, now);
    expect(store.clock.paused).toBe(true);
    expect(store.clock.t).toBe(50);
  });

  it("coalesces burst updates into 10 Hz HUD notifications via useSyncExternalStore", () => {
    vi.useFakeTimers();
    try {
      const store = new WorldStore({ notifyIntervalMs: 100 });
      let renders = 0;
      let observedSeq = 0;

      function HudProbe() {
        renders++;
        const state = useWorldState(store);
        const seq = useWorldSelect((s) => s.lastSeq, store);
        observedSeq = Math.max(state.lastSeq, seq);
        return createElement("div", null, String(observedSeq));
      }

      render(createElement(HudProbe));
      expect(renders).toBe(1);

      act(() => {
        for (const ev of (simEventExamples as readonly SimEvent[]).slice(0, 15)) {
          store.ingestEvents([ev], { immediate: true });
        }
      });

      // Throttled: still 1 render until 100ms timer fires.
      expect(renders).toBe(1);

      act(() => {
        vi.advanceTimersByTime(100);
      });
      expect(renders).toBe(2);
      expect(observedSeq).toBe(15);
    } finally {
      vi.useRealTimers();
    }
  });

  it("discards stale replay seek responses via generation counter and pumps subsequent pages", async () => {
    vi.useFakeTimers();
    try {
      let now = 0;
      const onGoLive = vi.fn();
      const store = new WorldStore({
        nowMs: () => now,
        notifyIntervalMs: 0,
        onGoLive,
      });

      const allEvents = makeEvents(10, 1);
      const snapA: Snapshot = {
        run_id: "RUN-R",
        snapshot_seq: 1,
        sim_time_min: 0,
        last_event_seq: 0,
        state: { world: { vehicles: [], tasks: [], chargers: [] } },
      };

      let resolveSlow!: (s: Snapshot) => void;
      const slowSnap = new Promise<Snapshot>((r) => {
        resolveSlow = r;
      });

      let seekCalls = 0;
      const fetcher: ReplayFetcher = {
        readRunSnapshot: vi.fn(async () => {
          seekCalls++;
          if (seekCalls === 1) return slowSnap;
          return snapA;
        }),
        readRunEvents: vi.fn(async (_runId, afterSeq = 0): Promise<EventPage> => {
          if (afterSeq === 0) {
            return {
              run_id: "RUN-R",
              after_seq: 0,
              last_seq: 10,
              events: allEvents.slice(0, 6) as unknown as EventPage["events"],
            };
          }
          return {
            run_id: "RUN-R",
            after_seq: afterSeq,
            last_seq: 10,
            events: allEvents.slice(6) as unknown as EventPage["events"],
          };
        }),
      };

      const firstSeek = store.seek("RUN-R", 100, fetcher);
      const secondSeek = store.seek("RUN-R", 200, fetcher);

      const secondWon = await secondSeek;
      expect(secondWon).toBe(true);
      expect(store.mode).toBe("replay");
      expect(store.simNow(now)).toBe(200);

      // Now the slow first seek resolves and must be ignored.
      resolveSlow(snapA);
      expect(await firstSeek).toBe(false);
      expect(store.simNow(now)).toBe(200);

      // Advance clock and pump remaining page (events 7..10).
      store.setReplayClock({ speed: 60, paused: false });
      now += 5000; // +300 minutes at 60x -> past 480
      await store.pumpReplay("RUN-R", fetcher);
      expect(store.state.lastSeq).toBe(10);

      store.goLive();
      expect(store.mode).toBe("live");
      expect(onGoLive).toHaveBeenCalledWith("RUN-R");
    } finally {
      vi.useRealTimers();
    }
  });

  it("handles a 20,000 events/min synthetic stream cleanly with exact final state", () => {
    const TOTAL_EVENTS = 20_000;
    const events = makeEvents(TOTAL_EVENTS, 1);

    let expected = createInitialWorldState("RUN-STRESS");
    for (const ev of events) {
      expected = apply(expected, ev);
    }

    let now = 0;
    const store = new WorldStore({ nowMs: () => now, notifyIntervalMs: 100 });
    store.reset("RUN-STRESS");

    const startedAt = performance.now();
    // Simulate 60 seconds at ~333 events/sec in 100-event bursts.
    const chunkSize = 100;
    for (let i = 0; i < events.length; i += chunkSize) {
      const chunk = events.slice(i, i + chunkSize);
      const chunkLastT = chunk[chunk.length - 1]!.t;
      store.ingestEvents(chunk);
      now += 300;
      store.syncClock(chunkLastT + 10, 60, false, now);
      store.tick(now);
    }
    store.flush();
    const elapsedMs = performance.now() - startedAt;

    expect(elapsedMs).toBeLessThan(2000);
    expect(store.state.lastSeq).toBe(TOTAL_EVENTS);
    expect(store.state.vehicles).toEqual(expected.vehicles);
    expect(store.getPendingCount()).toBe(0);
    store.dispose();
  });

  it("handles WS frames, snapshot run switching, playout RAF loop, and out-of-order log insertion", async () => {
    const now = 0;
    const rafQueue: FrameRequestCallback[] = [];
    vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => {
      rafQueue.push(cb);
      return rafQueue.length;
    });
    vi.stubGlobal("cancelAnimationFrame", vi.fn());

    const store = new WorldStore({ nowMs: () => now, notifyIntervalMs: 0 });
    store.setHydrateContext({ shiftLengthMin: 480 });
    store.startPlayoutLoop();
    store.startPlayoutLoop(); // idempotent

    // WS error, snapshot, stats, duplicate snapshot skip, and run switch
    store.handleWsFrame({ type: "error", code: "not_found", message: "missing" });
    expect(store.lastError).toEqual({ code: "not_found", message: "missing" });

    store.handleWsFrame({
      type: "snapshot",
      run_id: "RUN-A",
      snapshot_seq: 1,
      sim_time_min: 0,
      last_seq: 0,
      state: { world: { vehicles: [], tasks: [], chargers: [] } },
    });
    // Duplicate older snapshot ignored
    store.applySnapshotFrame({
      run_id: "RUN-A",
      snapshot_seq: 1,
      sim_time_min: 0,
      last_seq: 0,
      state: {},
    });
    // Switching to RUN-B resets prior state
    store.applySnapshotFrame({
      run_id: "RUN-B",
      snapshot_seq: 1,
      sim_time_min: 5,
      last_seq: 2,
      state: {},
    });
    expect(store.state.runId).toBe("RUN-B");

    store.handleWsFrame({
      type: "stats",
      run_id: "RUN-B",
      status: "finished",
      outcome: "completed",
      sim_time_min: 480,
      last_seq: 10,
      running: false,
      revision: 3,
    });
    expect(store.state.status).toBe("finished");
    expect(store.clock.paused).toBe(true);

    // Out-of-order log insertion & flush(allowGaps=false)
    store.reset("RUN-C");
    store.ingestEvents([simEventExamples[4]!, simEventExamples[2]!]);
    expect(store.flush({ allowGaps: false })).toBe(0);
    expect(store.flush({ allowGaps: true })).toBe(2);
    expect(store.getEventLog().map((e) => e.seq)).toEqual([3, 5]);

    // Step RAF loop once, then stop
    rafQueue.shift()?.(16);
    store.stopPlayoutLoop();

    // Seek with null snapshot and superseded during readRunEvents
    let resolveEvents!: (p: EventPage) => void;
    let eventCalls = 0;
    const fetcher: ReplayFetcher = {
      readRunSnapshot: vi.fn(async () => null),
      readRunEvents: vi.fn(async (): Promise<EventPage> => {
        eventCalls++;
        if (eventCalls === 1) {
          return new Promise<EventPage>((resolve) => {
            resolveEvents = resolve;
          });
        }
        return { run_id: "RUN-C", after_seq: 0, last_seq: 0, events: [] };
      }),
    };
    const s1 = store.seek("RUN-C", 50, fetcher, { shiftLengthMin: 480 });
    await vi.waitFor(() => expect(eventCalls).toBe(1));
    const s2 = store.seek("RUN-C", 60, fetcher);
    expect(await s2).toBe(true);
    resolveEvents({ run_id: "RUN-C", after_seq: 0, last_seq: 0, events: [] });
    expect(await s1).toBe(false);

    // Replay mode ignores live snapshot & live event mutation while recording log
    store.handleWsFrame({
      type: "snapshot",
      run_id: "RUN-C",
      snapshot_seq: 2,
      sim_time_min: 70,
      last_seq: 5,
      state: {},
    });
    store.handleWsFrame({
      type: "events",
      run_id: "RUN-C",
      first_seq: 7,
      events: [simEventExamples[6]!],
    });
    expect(store.state.lastSeq).toBe(0);
    expect(store.getEventLog().some((e) => e.seq === 7)).toBe(true);

    store.dispose();
    vi.unstubAllGlobals();
  });
});
