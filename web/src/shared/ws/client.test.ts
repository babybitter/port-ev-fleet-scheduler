import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { simEventExamples } from "@/shared/api/generated/examples";
import type { EventPage } from "@/shared/api/generated/event-page.v1";
import type { SimEvent } from "@/shared/api/generated/sim-event.v1";
import type { Snapshot } from "@/shared/api/generated/snapshot.v1";

import { ApiError } from "@/shared/api/client";
import { json, refused, stubApi } from "@/test/api";

import { createWorldWsBridge, WorldStore } from "@/features/world";
import {
  defaultWsUrl,
  PortWsClient,
  type WebSocketLike,
  WS_PROTOCOL,
  type WsCatchupFetcher,
} from "./client";

class MockWebSocket implements WebSocketLike {
  readyState = 0;
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  sent: string[] = [];
  closedWith: { code?: number; reason?: string } | null = null;

  constructor(
    readonly url: string,
    readonly protocols?: string | string[],
  ) {}

  send(data: string): void {
    this.sent.push(data);
  }

  close(code?: number, reason?: string): void {
    this.readyState = 3;
    this.closedWith = { code, reason };
  }

  open(): void {
    this.readyState = 1;
    this.onopen?.(new Event("open"));
  }

  receive(payload: unknown): void {
    this.onmessage?.(
      new MessageEvent("message", {
        data: typeof payload === "string" ? payload : JSON.stringify(payload),
      }),
    );
  }

  dropConnection(): void {
    this.readyState = 3;
    this.onclose?.(new CloseEvent("close", { code: 1006 }));
  }
}

describe("PortWsClient", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("subscribes on events-v1 BEFORE REST catchup and deduplicates overlapping seqs", async () => {
    const sockets: MockWebSocket[] = [];
    const callOrder: string[] = [];
    const store = new WorldStore({ notifyIntervalMs: 0 });

    const sampleEvents = (simEventExamples as readonly SimEvent[]).slice(0, 6);
    const snap: Snapshot = {
      run_id: "RUN-7F3A",
      snapshot_seq: 1,
      sim_time_min: 0,
      last_event_seq: 2,
      state: { world: { vehicles: [], tasks: [], chargers: [] } },
    };

    let resolveEvents!: (page: EventPage) => void;
    const fetcher: WsCatchupFetcher = {
      readRunSnapshot: vi.fn(async () => {
        callOrder.push("rest:snapshot");
        return snap;
      }),
      readRunEvents: vi.fn(
        () =>
          new Promise<EventPage>((resolve) => {
            callOrder.push("rest:events");
            resolveEvents = resolve;
          }),
      ),
    };

    const bridge = createWorldWsBridge(store, {
      url: "ws://127.0.0.1:8080/ws",
      createSocket: (url, protocols) => {
        const ws = new MockWebSocket(url, protocols);
        sockets.push(ws);
        return ws;
      },
      fetcher,
      pingIntervalMs: 1000,
    });

    const subPromise = bridge.followRun("RUN-7F3A", { catchup: true });
    expect(sockets).toHaveLength(1);
    expect(sockets[0]!.protocols).toBe(WS_PROTOCOL);

    // Open socket: sends subscribe BEFORE rest catchup runs.
    sockets[0]!.open();
    callOrder.push("ws:opened");
    expect(sockets[0]!.sent.map((raw) => JSON.parse(raw))).toEqual([
      { op: "subscribe", run_id: "RUN-7F3A", after_seq: 0 },
    ]);

    // While REST events request is in-flight, WS pushes seq 4..6 live.
    await vi.waitFor(() => expect(callOrder).toContain("rest:events"));
    sockets[0]!.receive({ type: "hello", protocol: "events-v1" });
    sockets[0]!.receive({
      type: "events",
      run_id: "RUN-7F3A",
      first_seq: 4,
      events: sampleEvents.slice(3, 6),
    });

    // Now REST events returns seq 3..5 (overlapping seq 4..5 with WS!).
    resolveEvents({
      run_id: "RUN-7F3A",
      after_seq: 2,
      last_seq: 5,
      events: sampleEvents.slice(2, 5) as unknown as EventPage["events"],
    });
    await subPromise;

    store.flush();
    expect(store.state.lastSeq).toBe(6);
    expect(store.getEventLog().map((e) => e.seq)).toEqual([3, 4, 5, 6]);
    expect(callOrder.indexOf("rest:snapshot")).toBeLessThan(callOrder.indexOf("rest:events"));

    // Periodic ping keeps connection alive.
    vi.advanceTimersByTime(1000);
    expect(sockets[0]!.sent.some((raw) => JSON.parse(raw).op === "ping")).toBe(true);

    bridge.stop();
    expect(store.connected).toBe(false);
  });

  it("reconnects with exponential backoff and resumes subscription from last_seq", () => {
    const sockets: MockWebSocket[] = [];
    const delays: number[] = [];
    const store = new WorldStore({ notifyIntervalMs: 0 });

    const client = new PortWsClient({
      url: "ws://127.0.0.1:8080/ws",
      createSocket: (url, protocols) => {
        const ws = new MockWebSocket(url, protocols);
        sockets.push(ws);
        return ws;
      },
      getAfterSeq: () => store.getHighWaterSeq(),
      baseBackoffMs: 500,
      maxBackoffMs: 2000,
      pingIntervalMs: 0,
      onFrame: (frame) => store.handleWsFrame(frame),
      onConnectionChange: (connected) => store.setConnected(connected),
      onReconnectScheduled: (delay) => delays.push(delay),
    });

    void client.subscribe("RUN-REC");
    sockets[0]!.open();
    sockets[0]!.receive({
      type: "events",
      run_id: "RUN-REC",
      first_seq: 1,
      events: simEventExamples.slice(0, 4),
    });
    store.flush();
    expect(store.getHighWaterSeq()).toBe(4);

    // Drop #1 -> 500ms backoff; drop #2 -> 1000ms; drop #3 -> 2000ms cap.
    sockets[0]!.dropConnection();
    expect(store.connected).toBe(false);
    vi.advanceTimersByTime(500);
    expect(sockets).toHaveLength(2);

    sockets[1]!.dropConnection();
    vi.advanceTimersByTime(1000);
    expect(sockets).toHaveLength(3);

    sockets[2]!.dropConnection();
    vi.advanceTimersByTime(2000);
    expect(sockets).toHaveLength(4);
    expect(delays).toEqual([500, 1000, 2000]);

    // Reconnect succeeds -> resets backoff & re-subscribes from after_seq = 4!
    sockets[3]!.open();
    expect(store.connected).toBe(true);
    expect(client.reconnectAttempt).toBe(0);
    expect(JSON.parse(sockets[3]!.sent[0]!)).toEqual({
      op: "subscribe",
      run_id: "RUN-REC",
      after_seq: 4,
    });

    // Server delivers missed events 5..6 after reconnect.
    sockets[3]!.receive({
      type: "events",
      run_id: "RUN-REC",
      first_seq: 5,
      events: simEventExamples.slice(4, 6),
    });
    sockets[3]!.receive("not-json");
    sockets[3]!.receive({
      type: "stats",
      run_id: "RUN-REC",
      status: "running",
      outcome: null,
      sim_time_min: 1,
      last_seq: 6,
      running: true,
      revision: 1,
    });
    store.flush();
    expect(store.state.lastSeq).toBe(6);

    client.unsubscribe();
    expect(JSON.parse(sockets[3]!.sent[1]!)).toEqual({
      op: "unsubscribe",
      run_id: "RUN-REC",
    });
    client.disconnect();
    vi.advanceTimersByTime(5000);
    expect(sockets).toHaveLength(4);
  });

  it("handles run switching, multi-page REST catchup, cancellation, errors and default fetcher", async () => {
    const sockets: MockWebSocket[] = [];
    const store = new WorldStore({ notifyIntervalMs: 0 });
    const sampleEvents = (simEventExamples as readonly SimEvent[]).slice(0, 4);

    // defaultWsUrl uses ws:/wss: based on location.protocol
    expect(defaultWsUrl()).toMatch(/^wss?:\/\/.+\/ws$/);

    // Exercise defaultFetcher via stubApi (404 snapshot -> null, 500 -> throws, 200 -> pages)
    let snapMode: "404" | "500" | "ok" = "404";
    stubApi((req) => {
      const path = new URL(req.url).pathname;
      if (path.endsWith("/snapshots")) {
        if (snapMode === "404") return refused("not_found", "no snap", 404);
        if (snapMode === "500") return refused("internal_error", "boom", 500);
        return json({
          run_id: "RUN-1",
          snapshot_seq: 1,
          sim_time_min: 0,
          last_event_seq: 1,
          state: { world: { vehicles: [], tasks: [], chargers: [] } },
        });
      }
      const after = Number(new URL(req.url).searchParams.get("after_seq") ?? "0");
      if (after === 1) {
        return json({
          run_id: "RUN-1",
          after_seq: 1,
          last_seq: 4,
          events: sampleEvents.slice(1, 3),
        });
      }
      if (after === 3) {
        return json({
          run_id: "RUN-1",
          after_seq: 3,
          last_seq: 4,
          events: sampleEvents.slice(3, 4),
        });
      }
      return json({ run_id: "RUN-1", after_seq: after, last_seq: 4, events: [] });
    });

    const bridge = createWorldWsBridge(store, {
      createSocket: (url, protocols) => {
        const ws = new MockWebSocket(url, protocols);
        sockets.push(ws);
        return ws;
      },
      pingIntervalMs: 0,
    });

    // 404 snapshot is tolerated and falls back to event pagination.
    await bridge.followRun("RUN-1", { catchup: true });
    sockets[0]!.open();
    // Follow same run again does not reset store.
    await bridge.followRun("RUN-1", { catchup: false });

    // Switching to RUN-2 unsubscribes RUN-1 and subscribes RUN-2.
    snapMode = "ok";
    await bridge.followRun("RUN-2", { catchup: true });
    expect(sockets[0]!.sent.some((raw) => JSON.parse(raw).op === "unsubscribe")).toBe(true);
    expect(
      sockets[0]!.sent.some(
        (raw) => JSON.parse(raw).op === "subscribe" && JSON.parse(raw).run_id === "RUN-2",
      ),
    ).toBe(true);

    // Non-404 error propagates from defaultFetcher.
    snapMode = "500";
    await expect(bridge.client.catchUpFromRest("RUN-2", 0)).rejects.toBeInstanceOf(ApiError);

    // Non-string message, error callback, and closing edge cases do not throw.
    sockets[0]!.onmessage?.(new MessageEvent("message", { data: 123 }));
    sockets[0]!.onerror?.(new Event("error"));
    bridge.stop();
    expect(bridge.client.send({ op: "ping" })).toBe(false);
    bridge.client.unsubscribe("RUN-X");

    // Stale callbacks from old socket are ignored.
    const orphan = sockets[0]!;
    orphan.open();
    orphan.receive({ type: "pong" });
    orphan.dropConnection();

    // Unsubscribe when idle is a no-op; subprotocol=null + reconnect timer cleared on disconnect
    const plainClient = new PortWsClient({
      subprotocol: null,
      createSocket: (url, protocols) => {
        const ws = new MockWebSocket(url, protocols);
        sockets.push(ws);
        return ws;
      },
      pingIntervalMs: 0,
      fetcher: {
        readRunSnapshot: () => new Promise(() => undefined),
        readRunEvents: () => new Promise(() => undefined),
      },
    });
    plainClient.unsubscribe();
    expect(plainClient.getActiveRunId()).toBeNull();
    void plainClient.subscribe("RUN-CANCEL", { catchup: true });
    expect(plainClient.getActiveRunId()).toBe("RUN-CANCEL");
    sockets[sockets.length - 1]!.dropConnection();
    // Disconnect while reconnect timer & catchup are pending
    plainClient.disconnect();

    // Catchup aborted after snapshot & after events
    let resSnap!: (s: Snapshot | null) => void;
    let resEv!: (p: EventPage) => void;
    const cancelClient = new PortWsClient({
      createSocket: (url, protocols) => new MockWebSocket(url, protocols),
      fetcher: {
        readRunSnapshot: () => new Promise((r) => (resSnap = r)),
        readRunEvents: () => new Promise((r) => (resEv = r)),
      },
    });
    const p1 = cancelClient.catchUpFromRest("RUN-X", 0);
    cancelClient.disconnect();
    resSnap(null);
    expect(await p1).toBe(0);

    const p2 = cancelClient.catchUpFromRest("RUN-X", 5);
    cancelClient.disconnect();
    resEv({ run_id: "RUN-X", after_seq: 5, last_seq: 5, events: [] });
    expect(await p2).toBe(0);

    vi.unstubAllGlobals();
  });
});
