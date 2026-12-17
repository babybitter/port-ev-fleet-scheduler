import { afterEach, describe, expect, it, vi } from "vitest";

import { createInitialWorldState, WorldStore } from "@/features/world";
import type { SimEvent } from "@/shared/api/generated/sim-event.v1";

import { createCachedReplayFetcher } from "./cachedFetcher";
import {
  buildChargerTimelineIntervals,
  buildVehicleSocSeries,
  eventEntities,
  filterReplayEvents,
  inferEntityKind,
  sessionsForEntity,
  tasksForVehicle,
} from "./replayData";

const SAMPLE_EVENTS: SimEvent[] = [
  {
    seq: 1,
    t: 0,
    type: "vehicle.idle",
    entity: "V01",
    payload: { vehicle_id: "V01", node_id: "N00", since_min: 0, soc_pct: 80 },
  },
  {
    seq: 2,
    t: 2,
    type: "task.released",
    entity: "T001",
    payload: {
      task_id: "T001",
      vehicle_id: null,
      origin_node: "N00",
      destination_node: "N05",
      release_min: 2,
      deadline_min: 35,
      priority: 1,
    },
  },
  {
    seq: 3,
    t: 3,
    type: "task.assigned",
    entity: "T001",
    payload: {
      task_id: "T001",
      vehicle_id: "V01",
      plan_id: "P1",
      plan_version: 1,
      planned_start_min: 3,
      planned_finish_min: 18,
    },
  },
  {
    seq: 4,
    t: 4,
    type: "vehicle.departed",
    entity: "V01",
    payload: {
      vehicle_id: "V01",
      from_node: "N00",
      to_node: "N05",
      path: ["N00", "N02", "N05"],
      purpose: "loaded",
      depart_min: 4,
      arrive_min: 15,
      soc_pct: 78,
    },
  },
  {
    seq: 5,
    t: 15,
    type: "vehicle.arrived",
    entity: "V01",
    payload: {
      vehicle_id: "V01",
      node_id: "N05",
      arrive_min: 15,
      soc_pct: 64,
      distance_km: 1.8,
      task_id: "T001",
    },
  },
  {
    seq: 6,
    t: 20,
    type: "charge.started",
    entity: "V01",
    payload: {
      vehicle_id: "V01",
      charger_id: "C01",
      start_min: 20,
      wait_min: 0,
      soc_before_pct: 64,
      planned_end_min: 32,
    },
  },
  {
    seq: 7,
    t: 30,
    type: "charge.ended",
    entity: "V01",
    payload: {
      vehicle_id: "V01",
      charger_id: "C01",
      start_min: 20,
      end_min: 30,
      energy_kwh: 45,
      soc_before_pct: 64,
      soc_after_pct: 80,
      wait_min: 0,
      reason: "target_reached",
    },
  },
  {
    seq: 8,
    t: 40,
    type: "charger.outage",
    entity: "C01",
    payload: {
      until_min: 55,
    },
  },
];

describe("replayData & cachedFetcher", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("extracts entity references and filters events by prefix, entity, text, and cutoff", () => {
    expect(eventEntities(SAMPLE_EVENTS[2]!)).toEqual(["T001", "V01", "P1"]);
    expect(filterReplayEvents(SAMPLE_EVENTS, { prefix: "task.", upToMin: 10 })).toHaveLength(2);
    expect(filterReplayEvents(SAMPLE_EVENTS, { entityQuery: "c01" })).toHaveLength(3);
    expect(filterReplayEvents(SAMPLE_EVENTS, { textQuery: "target_reached" })).toHaveLength(1);
    expect(filterReplayEvents(SAMPLE_EVENTS, { prefix: "all" })).toHaveLength(SAMPLE_EVENTS.length);
  });

  it("builds SOC trajectory, vehicle tasks, sessions, and charger timeline intervals", () => {
    const store = new WorldStore({ notifyIntervalMs: 0, playoutDelayS: 0 });
    store.reset("R1");
    store.ingestEvents(SAMPLE_EVENTS, { immediate: true });
    const state = store.getState();

    expect(inferEntityKind("V01", state)).toBe("vehicle");
    expect(inferEntityKind("C01", state)).toBe("charger");
    expect(inferEntityKind("T001", state)).toBe("task");
    expect(inferEntityKind("V99", createInitialWorldState())).toBe("vehicle");
    expect(inferEntityKind("C99", createInitialWorldState())).toBe("charger");
    expect(inferEntityKind("T99", createInitialWorldState())).toBe("task");
    expect(inferEntityKind("UNKNOWN", createInitialWorldState())).toBeNull();

    const soc = buildVehicleSocSeries(SAMPLE_EVENTS, "V01", state);
    expect(soc.map((p) => p.socPct)).toEqual([80, 78, 64, 64, 80]);
    expect(buildVehicleSocSeries([], "V01", state)).toHaveLength(1);

    // Unknown SOC vehicle must NOT emit fake 50% point in single-vehicle series
    const unknownState = {
      ...state,
      vehicles: {
        "V-UNK": {
          ...state.vehicles["V01"]!,
          vehicleId: "V-UNK",
          socPct: 50,
          socUnknown: true,
        },
      },
    };
    expect(buildVehicleSocSeries([], "V-UNK", unknownState)).toHaveLength(0);

    expect(tasksForVehicle(state, "V01").map((t) => t.taskId)).toEqual(["T001"]);
    expect(sessionsForEntity(state, SAMPLE_EVENTS, { vehicleId: "V01" })).toHaveLength(1);

    const intervals = buildChargerTimelineIntervals(SAMPLE_EVENTS, state, "C01");
    expect(intervals.map((i) => i.kind)).toEqual(["session", "outage"]);
    expect(intervals[1]!.label).toContain("停运");

    // Also cover active/planned charging sessions without charge.ended yet and charger filter
    const activeOnly = SAMPLE_EVENTS.slice(0, 6);
    const s2 = new WorldStore({ notifyIntervalMs: 0, playoutDelayS: 0 });
    s2.reset("R2");
    s2.ingestEvents(activeOnly, { immediate: true });
    const intervals2 = buildChargerTimelineIntervals(activeOnly, s2.getState(), "C01");
    expect(intervals2).toHaveLength(1);
    expect(intervals2[0]!.label).toContain("计划充电");
    expect(sessionsForEntity(state, SAMPLE_EVENTS, { chargerId: "C01" })).toHaveLength(1);
  });

  it("caches snapshots and paginates multi-page event streams cleanly", async () => {
    let calls = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        calls++;
        const rawUrl =
          typeof input === "string"
            ? input
            : input instanceof Request
              ? input.url
              : input.toString();
        const url = new URL(rawUrl, "http://localhost");
        if (url.pathname.endsWith("/snapshots")) {
          if (url.searchParams.get("at_min")?.startsWith("10")) {
            return new Response(
              JSON.stringify({
                run_id: "R-CACHE",
                snapshot_seq: 1,
                sim_time_min: 10,
                world: { vehicles: [], tasks: [], chargers: [] },
              }),
              { status: 200, headers: { "Content-Type": "application/json" } },
            );
          }
          return new Response(JSON.stringify({ error: { code: "not_found", message: "none" } }), {
            status: 404,
            headers: { "Content-Type": "application/json" },
          });
        }
        const afterSeq = Number(url.searchParams.get("after_seq") ?? "0");
        if (afterSeq === 0) {
          return new Response(
            JSON.stringify({
              run_id: "R-CACHE",
              after_seq: 0,
              last_seq: 2,
              events: [SAMPLE_EVENTS[0]],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response(
          JSON.stringify({
            run_id: "R-CACHE",
            after_seq: 1,
            last_seq: 2,
            events: [SAMPLE_EVENTS[1]],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }),
    );

    const fetcher = createCachedReplayFetcher();
    expect(await fetcher.readRunSnapshot("R-CACHE", { atMin: 5.4 })).toBeNull();
    // Repeated lookup in same minute bucket hits snapshotCache without fetch
    expect(await fetcher.readRunSnapshot("R-CACHE", { atMin: 5.9 })).toBeNull();
    const validSnap = await fetcher.readRunSnapshot("R-CACHE", { atMin: 10.2 });
    expect(validSnap?.snapshot_seq).toBe(1);
    expect((await fetcher.readRunSnapshot("R-CACHE", { atMin: 10.8 }))?.snapshot_seq).toBe(1);

    const page = await fetcher.readRunEvents("R-CACHE", 0, 2000);
    expect(page.events).toHaveLength(2);
    // Repeated lookup hits fullEventPages cache without additional network requests
    const cachedPage = await fetcher.readRunEvents("R-CACHE", 0, 2000);
    expect(cachedPage.events).toHaveLength(2);
    expect(calls).toBe(4);

    fetcher.clear("R-CACHE");
    fetcher.clear();
  });

  it("never reuses a future same-minute snapshot when scrubbing backward (25.8 -> 25.2) and never caches 500 errors as null", async () => {
    let snapCalls = 0;
    let fail500 = true;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const rawUrl =
          typeof input === "string"
            ? input
            : input instanceof Request
              ? input.url
              : input.toString();
        const url = new URL(rawUrl, "http://localhost");
        if (url.pathname.endsWith("/snapshots")) {
          snapCalls++;
          const atMin = Number(url.searchParams.get("at_min") ?? "0");
          if (atMin >= 25.5 && atMin < 26) {
            if (fail500) {
              return new Response(
                JSON.stringify({
                  error: { code: "internal", message: "db hiccup", request_id: "r" },
                }),
                { status: 500, headers: { "Content-Type": "application/json" } },
              );
            }
            return new Response(
              JSON.stringify({
                run_id: "R-BACK",
                snapshot_seq: 9,
                sim_time_min: 25.5,
                last_event_seq: 9,
                state: { world: { vehicles: [], tasks: [], chargers: [] } },
              }),
              { status: 200, headers: { "Content-Type": "application/json" } },
            );
          }
          return new Response(
            JSON.stringify({
              run_id: "R-BACK",
              snapshot_seq: 5,
              sim_time_min: 20,
              last_event_seq: 5,
              state: { world: { vehicles: [], tasks: [], chargers: [] } },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response(
          JSON.stringify({ run_id: "R-BACK", after_seq: 0, last_seq: 0, events: [] }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }),
    );

    const fetcher = createCachedReplayFetcher();
    // Transient 500 error must reject and NOT poison cache with null.
    await expect(fetcher.readRunSnapshot("R-BACK", { atMin: 25.8 })).rejects.toThrow("db hiccup");

    // Retry recovers cleanly and returns the 25.5m snapshot.
    fail500 = false;
    const snap258 = await fetcher.readRunSnapshot("R-BACK", { atMin: 25.8 });
    expect(snap258?.sim_time_min).toBe(25.5);
    expect(snap258?.snapshot_seq).toBe(9);
    expect(snapCalls).toBe(2);

    // Scrubbing backward within the same minute (25.2 < 25.5) MUST NOT reuse the future 25.5m snapshot.
    const snap252 = await fetcher.readRunSnapshot("R-BACK", { atMin: 25.2 });
    expect(snapCalls).toBe(3);
    expect(snap252?.sim_time_min).toBeLessThanOrEqual(25.2);
    expect(snap252?.snapshot_seq).toBe(5);

    // Latest and snapshotSeq paths + 404 caching + non-404 error propagation
    const latestSnap = await fetcher.readRunSnapshot("R-BACK");
    expect(latestSnap?.snapshot_seq).toBe(5);
    expect((await fetcher.readRunSnapshot("R-BACK"))?.snapshot_seq).toBe(5);

    const seqSnap = await fetcher.readRunSnapshot("R-BACK", { snapshotSeq: 5 });
    expect(seqSnap?.snapshot_seq).toBe(5);
    expect((await fetcher.readRunSnapshot("R-BACK", { snapshotSeq: 5 }))?.snapshot_seq).toBe(5);

    // Non-404 failure on latest & snapshotSeq rejects instead of caching null
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        return new Response(
          JSON.stringify({ error: { code: "internal", message: "boom", request_id: "r2" } }),
          { status: 500, headers: { "Content-Type": "application/json" } },
        );
      }),
    );
    const errFetcher = createCachedReplayFetcher();
    await expect(errFetcher.readRunSnapshot("R-ERR")).rejects.toThrow("boom");
    await expect(errFetcher.readRunSnapshot("R-ERR", { snapshotSeq: 1 })).rejects.toThrow("boom");
  });
});
