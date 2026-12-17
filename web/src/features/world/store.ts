// Ported and adapted from PortDB (优秀开源项目/PortDB/frontend/src/world.ts), Apache-2.0.
// External mutable store outside React with 0.25s playout buffer, clock calibration,
// seq deduplication, out-of-order reorder buffer, replay pump, and 10 Hz HUD throttling.

import { useSyncExternalStore } from "react";

import type { EventPage } from "@/shared/api/generated/event-page.v1";
import type { SimEvent } from "@/shared/api/generated/sim-event.v1";
import type { Snapshot } from "@/shared/api/generated/snapshot.v1";
import type { StatsFrame, WsFrame } from "@/shared/api/generated/ws-frame.v1";

import { apply, createInitialWorldState, hydrateFromSnapshot } from "./apply";
import type {
  SnapshotHydrateContext,
  SnapshotLike,
  WorldClock,
  WorldMode,
  WorldState,
} from "./types";

/** Playout delay in real seconds so trajectory segments arrive before they start. */
export const PLAYOUT_S = 0.25;
/** Default HUD notification coalescing window (10 Hz). */
export const HUD_THROTTLE_MS = 100;
/** Default grace period to wait for out-of-order sequence gaps before advancing. */
export const DEFAULT_REORDER_GRACE_MS = 50;

export interface ReplayFetcher {
  readRunSnapshot(
    runId: string,
    options?: { atMin?: number; snapshotSeq?: number },
  ): Promise<Snapshot | null>;
  readRunEvents(runId: string, afterSeq?: number, limit?: number): Promise<EventPage>;
}

export interface WorldStoreOptions {
  nowMs?: () => number;
  notifyIntervalMs?: number;
  reorderGraceMs?: number;
  playoutDelayS?: number;
  hydrateContext?: SnapshotHydrateContext;
  onGoLive?: (runId: string | null) => void;
}

interface BufferedReorder {
  event: SimEvent;
  arrivedAt: number;
}

interface ReplayState {
  queue: SimEvent[];
  fetchedSeq: number;
  hasMore: boolean;
  busy: boolean;
  timer: ReturnType<typeof setInterval> | null;
  gen: number;
  paused: boolean;
}

export function dueAt(event: SimEvent): number {
  return event.type === "vehicle.departed" ? event.payload.depart_min : event.t;
}

function compareDue(a: SimEvent, b: SimEvent): number {
  return a.seq - b.seq;
}

export class WorldStore {
  state: WorldState;
  clock: WorldClock;
  mode: WorldMode = "live";
  liveT = 0;
  connected = false;
  version = 0;
  lastStats: StatsFrame | null = null;
  lastError: { code: string; message: string } | null = null;
  preferredSpeed = 1;

  private readonly nowMs: () => number;
  private readonly notifyIntervalMs: number;
  private readonly reorderGraceMs: number;
  private readonly playoutDelayS: number;
  private hydrateContext: SnapshotHydrateContext;
  private readonly onGoLiveCallback?: (runId: string | null) => void;

  private readonly listeners = new Set<() => void>();
  private notifyPending = false;
  private notifyTimer: ReturnType<typeof setTimeout> | null = null;
  private rafId: number | null = null;

  private due: SimEvent[] = [];
  private seenSeqs = new Set<number>();
  private floorSeq = 0;
  private contiguousSeq = 0;
  private reorderBuffer = new Map<number, BufferedReorder>();
  private eventLog: readonly SimEvent[] = [];

  private readonly replay: ReplayState = {
    queue: [],
    fetchedSeq: 0,
    hasMore: false,
    busy: false,
    timer: null,
    gen: 0,
    paused: false,
  };

  constructor(options: WorldStoreOptions = {}) {
    this.nowMs = options.nowMs ?? (() => performance.now());
    this.notifyIntervalMs = options.notifyIntervalMs ?? HUD_THROTTLE_MS;
    this.reorderGraceMs = options.reorderGraceMs ?? DEFAULT_REORDER_GRACE_MS;
    this.playoutDelayS = options.playoutDelayS ?? PLAYOUT_S;
    this.hydrateContext = options.hydrateContext ?? {};
    this.onGoLiveCallback = options.onGoLive;
    this.state = createInitialWorldState();
    this.clock = { t: 0, at: this.nowMs(), speed: 1, paused: true, rate: 1 };
  }

  /** Set scenario context (e.g. battery capacities) used when hydrating snapshots. */
  setHydrateContext(context: SnapshotHydrateContext): void {
    this.hydrateContext = context;
  }

  /** Reset store for a new run. */
  reset(runId: string | null = null, shiftLengthMin?: number): void {
    const switchingRun = runId !== this.state.runId;
    this.stopReplayTimer();
    this.replay.gen++;
    this.replay.queue = [];
    this.replay.fetchedSeq = 0;
    this.replay.hasMore = false;
    this.replay.busy = false;
    this.due = [];
    this.seenSeqs.clear();
    this.floorSeq = 0;
    this.contiguousSeq = 0;
    this.reorderBuffer.clear();
    this.eventLog = [];
    this.lastStats = null;
    this.lastError = null;
    if (switchingRun) {
      this.hydrateContext = {};
    }
    this.mode = "live";
    this.liveT = 0;
    this.state = createInitialWorldState(runId, shiftLengthMin);
    this.clock = { t: 0, at: this.nowMs(), speed: this.preferredSpeed, paused: true, rate: 1 };
    this.changed();
  }

  /** Subscribe for React `useSyncExternalStore`. */
  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  getVersion = (): number => this.version;

  getState = (): WorldState => this.state;

  /** Highest sequence number already seen or applied (used for WS `after_seq`). */
  getHighWaterSeq(): number {
    let maxSeq = Math.max(this.state.lastSeq, this.contiguousSeq, this.floorSeq);
    for (const seq of this.reorderBuffer.keys()) {
      if (seq > maxSeq) maxSeq = seq;
    }
    return maxSeq;
  }

  /** All deduplicated events received for this run, ordered by `seq`. */
  getEventLog(): readonly SimEvent[] {
    return this.eventLog;
  }

  /** Pending playout queue size (for diagnostics & tests). */
  getPendingCount(): number {
    return this.due.length + this.reorderBuffer.size;
  }

  /** Coalesce bursts of state updates into one React notification per 100 ms (10 Hz). */
  changed(): void {
    this.version++;
    if (this.notifyPending) {
      return;
    }
    if (this.notifyIntervalMs <= 0) {
      this.flushNotifications();
      return;
    }
    this.notifyPending = true;
    this.notifyTimer = setTimeout(() => {
      this.notifyTimer = null;
      this.notifyPending = false;
      this.flushNotifications();
    }, this.notifyIntervalMs);
  }

  flushNotifications(): void {
    if (this.notifyTimer !== null) {
      clearTimeout(this.notifyTimer);
      this.notifyTimer = null;
    }
    this.notifyPending = false;
    for (const listener of this.listeners) {
      listener();
    }
  }

  /** Current interpolated simulation clock in shift minutes. */
  simNow(now = this.nowMs()): number {
    const c = this.clock;
    if (c.paused) {
      return Math.max(0, c.t);
    }
    return Math.max(0, c.t + ((now - c.at) / 1000) * c.speed * c.rate);
  }

  /**
   * Raw unclamped simulation clock (may be slightly negative during initial playout buffer)
   * used to gate playout queue entries cleanly.
   */
  private rawSimNow(now = this.nowMs()): number {
    const c = this.clock;
    return c.paused ? c.t : c.t + ((now - c.at) / 1000) * c.speed * c.rate;
  }

  /**
   * Calibrate client clock to follow server `sim_time_min` less playout delay without stepping.
   * Small drifts are steered smoothly within ±10%; large jumps or pause/speed changes snap.
   */
  syncClock(serverT: number, speed: number, paused: boolean, now = this.nowMs()): void {
    const c = this.clock;
    const targetT = serverT - (paused ? 0 : this.playoutDelayS * speed);
    const current = this.rawSimNow(now);
    const err = targetT - current;
    const maxDrift = Math.max(2, speed * 0.5);
    if (speed !== c.speed || paused !== c.paused || Math.abs(err) > maxDrift) {
      this.clock = { t: targetT, at: now, speed, paused, rate: 1 };
      return;
    }
    this.clock = {
      t: current,
      at: now,
      speed,
      paused,
      rate: 1 + Math.max(-0.1, Math.min(0.1, err * 0.5)),
    };
  }

  setConnected(connected: boolean): void {
    if (this.connected !== connected) {
      this.connected = connected;
      this.changed();
    }
  }

  /** Handle a validated `WsFrame` from `/ws`. */
  handleWsFrame(frame: WsFrame): void {
    switch (frame.type) {
      case "hello":
      case "pong":
        return;

      case "error":
        this.lastError = { code: frame.code, message: frame.message };
        this.changed();
        return;

      case "snapshot":
        if (this.mode === "live") {
          this.applySnapshotFrame(frame);
        }
        return;

      case "events": {
        const events = frame.events as unknown as SimEvent[];
        if (events.length > 0) {
          this.eventLog = appendImmutableEventLog(this.eventLog, events);
        }
        if (this.mode === "live") {
          this.ingestEvents(events);
        }
        return;
      }

      case "stats": {
        this.lastStats = frame;
        this.liveT = frame.sim_time_min;
        if (this.mode === "live") {
          const paused =
            !frame.running ||
            frame.status === "paused" ||
            frame.status === "finished" ||
            frame.status === "cancelled" ||
            frame.status === "failed";
          this.state = {
            ...this.state,
            runId: frame.run_id,
            status: frame.status,
            outcome: frame.outcome,
            running: frame.running,
            revision: frame.revision,
            simTimeMin: Math.max(this.state.simTimeMin, frame.sim_time_min),
          };
          this.syncClock(frame.sim_time_min, this.preferredSpeed, paused);
        }
        this.changed();
        return;
      }
    }
  }

  /** Hydrate state from a REST `Snapshot` or WS `SnapshotFrame`. */
  applySnapshotFrame(snapshot: SnapshotLike): void {
    const snapSeq = snapshot.last_event_seq ?? snapshot.last_seq ?? 0;
    if (
      this.state.runId === snapshot.run_id &&
      snapSeq <= this.state.lastSeq &&
      this.state.snapshotSeq >= snapshot.snapshot_seq
    ) {
      return;
    }
    if (this.state.runId !== null && this.state.runId !== snapshot.run_id) {
      this.reset(snapshot.run_id);
    }
    this.due = [];
    this.reorderBuffer.clear();
    this.floorSeq = Math.max(this.floorSeq, snapSeq);
    this.contiguousSeq = Math.max(this.contiguousSeq, snapSeq);
    this.state = hydrateFromSnapshot(this.state, snapshot, this.hydrateContext);
    this.liveT = Math.max(this.liveT, snapshot.sim_time_min);
    this.syncClock(snapshot.sim_time_min, this.preferredSpeed, this.clock.paused);
    this.changed();
  }

  /**
   * Ingest live events with `seq` idempotency, out-of-order sequence reordering,
   * and playout buffer enqueueing.
   */
  ingestEvents(events: readonly SimEvent[], options: { immediate?: boolean } = {}): void {
    if (events.length === 0) {
      return;
    }
    const sorted = events.length === 1 ? events : [...events].sort((a, b) => a.seq - b.seq);
    const now = this.nowMs();
    let enqueuedAny = false;

    for (const event of sorted) {
      if (this.isDuplicateSeq(event.seq)) {
        continue;
      }
      this.seenSeqs.add(event.seq);
      this.eventLog = appendImmutableEventLog(this.eventLog, [event]);

      if (event.type === "run.started" || event.type === "run.resumed") {
        if (event.payload.speed > 0) {
          this.preferredSpeed = event.payload.speed;
        }
      }

      if (options.immediate) {
        this.contiguousSeq = Math.max(this.contiguousSeq, event.seq);
        this.state = apply(this.state, event);
        enqueuedAny = true;
        continue;
      }

      if (event.seq === this.contiguousSeq + 1) {
        this.contiguousSeq = event.seq;
        this.enqueueDue(event);
        enqueuedAny = true;
        while (this.reorderBuffer.has(this.contiguousSeq + 1)) {
          const next = this.reorderBuffer.get(this.contiguousSeq + 1)!;
          this.reorderBuffer.delete(this.contiguousSeq + 1);
          this.contiguousSeq = next.event.seq;
          this.enqueueDue(next.event);
        }
      } else if (event.seq > this.contiguousSeq + 1) {
        this.reorderBuffer.set(event.seq, { event, arrivedAt: now });
      }
    }

    if (options.immediate && enqueuedAny) {
      this.changed();
    }
  }

  /**
   * Advance playout by draining expired reorder entries and applying due events
   * whose timestamp is at or before `simNow()`.
   */
  tick(now = this.nowMs()): number {
    if (this.mode !== "live") {
      return 0;
    }
    this.promoteExpiredReorder(now);
    const clockT = this.rawSimNow(now);
    let applied = 0;
    while (this.due.length > 0 && dueAt(this.due[0]!) <= clockT) {
      const next = this.due.shift()!;
      this.state = apply(this.state, next);
      applied++;
    }
    if (applied > 0) {
      this.changed();
    }
    return applied;
  }

  /** Force-apply all buffered reorder and playout events immediately (in `seq` order). */
  flush(options: { allowGaps?: boolean } = {}): number {
    if (options.allowGaps !== false && this.reorderBuffer.size > 0) {
      const remaining = [...this.reorderBuffer.values()]
        .map((item) => item.event)
        .sort((a, b) => a.seq - b.seq);
      this.reorderBuffer.clear();
      for (const ev of remaining) {
        this.contiguousSeq = Math.max(this.contiguousSeq, ev.seq);
        this.enqueueDue(ev);
      }
    }
    let applied = 0;
    while (this.due.length > 0) {
      const next = this.due.shift()!;
      this.state = apply(this.state, next);
      applied++;
    }
    if (applied > 0) {
      this.changed();
    }
    return applied;
  }

  startPlayoutLoop(): void {
    if (this.rafId !== null || typeof requestAnimationFrame === "undefined") {
      return;
    }
    const step = () => {
      this.tick();
      if (this.rafId !== null) {
        this.rafId = requestAnimationFrame(step);
      }
    };
    this.rafId = requestAnimationFrame(step);
  }

  stopPlayoutLoop(): void {
    if (this.rafId !== null && typeof cancelAnimationFrame !== "undefined") {
      cancelAnimationFrame(this.rafId);
    }
    this.rafId = null;
  }

  /**
   * Seek to arbitrary shift minute `tMin` in replay mode using snapshot + incremental events,
   * guarded by a generation counter to discard stale responses during rapid scrubbing.
   */
  async seek(
    runId: string,
    tMin: number,
    fetcher: ReplayFetcher,
    context?: SnapshotHydrateContext,
  ): Promise<boolean> {
    const gen = ++this.replay.gen;
    if (context !== undefined) {
      this.hydrateContext = context;
    }

    const rawSnap = await fetcher.readRunSnapshot(runId, { atMin: tMin });
    if (gen !== this.replay.gen) {
      return false;
    }
    // Never hydrate from a snapshot newer than the requested replay timestamp.
    const snap = rawSnap !== null && rawSnap.sim_time_min <= tMin ? rawSnap : null;

    const snapSeq = snap ? snap.last_event_seq : 0;
    const page = await fetcher.readRunEvents(runId, snapSeq, 2000);
    if (gen !== this.replay.gen) {
      return false;
    }

    this.mode = "replay";
    this.due = [];
    this.reorderBuffer.clear();

    let nextState = createInitialWorldState(runId, this.hydrateContext.shiftLengthMin);
    if (snap !== null) {
      nextState = hydrateFromSnapshot(nextState, snap, this.hydrateContext);
    }

    const incoming = page.events as unknown as SimEvent[];
    const tail: SimEvent[] = [];
    for (const ev of incoming) {
      if (ev.t <= tMin) {
        nextState = apply(nextState, ev);
      } else {
        tail.push(ev);
      }
    }

    this.state = { ...nextState, simTimeMin: Math.max(nextState.simTimeMin, tMin) };
    this.floorSeq = snapSeq;
    this.contiguousSeq = nextState.lastSeq;
    this.seenSeqs.clear();
    for (const ev of incoming) {
      this.seenSeqs.add(ev.seq);
    }
    this.eventLog = appendImmutableEventLog(this.eventLog, incoming);

    const lastFetchedSeq = incoming.length > 0 ? incoming[incoming.length - 1]!.seq : snapSeq;
    this.replay.queue = tail;
    this.replay.fetchedSeq = lastFetchedSeq;
    this.replay.hasMore = lastFetchedSeq < page.last_seq;
    this.replay.busy = false;

    const speed = this.clock.speed > 0 ? this.clock.speed : 1;
    this.clock = { t: tMin, at: this.nowMs(), speed, paused: this.replay.paused, rate: 1 };

    this.stopReplayTimer();
    this.replay.timer = setInterval(() => {
      void this.pumpReplay(runId, fetcher);
    }, 100);
    this.changed();
    return true;
  }

  /** Advance replay queue to `simNow()` and prefetch subsequent event pages. */
  async pumpReplay(runId: string, fetcher: ReplayFetcher): Promise<number> {
    if (this.mode !== "replay") {
      return 0;
    }
    const now = this.simNow();
    const lookAheadT = now + 8 * Math.max(1, this.clock.speed);
    const tailLastT =
      this.replay.queue.length > 0 ? this.replay.queue[this.replay.queue.length - 1]!.t : now;

    if (!this.replay.busy && this.replay.hasMore && tailLastT < lookAheadT) {
      this.replay.busy = true;
      const gen = this.replay.gen;
      try {
        const page = await fetcher.readRunEvents(runId, this.replay.fetchedSeq, 2000);
        if (gen === this.replay.gen) {
          const events = page.events as unknown as SimEvent[];
          if (events.length > 0) {
            this.replay.queue.push(...events);
            this.replay.fetchedSeq = events[events.length - 1]!.seq;
            this.eventLog = appendImmutableEventLog(this.eventLog, events);
          }
          this.replay.hasMore = this.replay.fetchedSeq < page.last_seq && events.length > 0;
        }
      } finally {
        this.replay.busy = false;
      }
    }

    let applied = 0;
    while (this.replay.queue.length > 0 && this.replay.queue[0]!.t <= now) {
      const next = this.replay.queue.shift()!;
      this.state = apply(this.state, next);
      applied++;
    }
    if (applied > 0) {
      this.changed();
    }
    return applied;
  }

  setReplayClock(patch: Partial<Pick<WorldClock, "speed" | "paused" | "t">>): void {
    const now = this.nowMs();
    const currentT = patch.t !== undefined ? patch.t : this.simNow(now);
    const nextPaused = patch.paused ?? this.clock.paused;
    const nextSpeed = patch.speed ?? this.clock.speed;
    this.replay.paused = nextPaused;
    if (nextSpeed > 0) {
      this.preferredSpeed = nextSpeed;
    }
    this.clock = {
      t: currentT,
      at: now,
      speed: nextSpeed,
      paused: nextPaused,
      rate: 1,
    };
    this.changed();
  }

  goLive(): void {
    this.replay.gen++;
    this.stopReplayTimer();
    this.replay.queue = [];
    this.mode = "live";
    this.onGoLiveCallback?.(this.state.runId);
    this.changed();
  }

  /** Invalidate any in-flight `seek()` promises and stop the replay timer without resetting live subscriptions. */
  invalidatePendingSeeks(): void {
    this.replay.gen++;
    this.stopReplayTimer();
  }

  /** Inspect current replay generation so callers can detect stale async follow-ups. */
  getReplayGen(): number {
    return this.replay.gen;
  }

  dispose(): void {
    this.stopPlayoutLoop();
    this.stopReplayTimer();
    if (this.notifyTimer !== null) {
      clearTimeout(this.notifyTimer);
      this.notifyTimer = null;
    }
    this.notifyPending = false;
    this.listeners.clear();
  }

  private stopReplayTimer(): void {
    if (this.replay.timer !== null) {
      clearInterval(this.replay.timer);
      this.replay.timer = null;
    }
  }

  private isDuplicateSeq(seq: number): boolean {
    return seq <= this.floorSeq || seq <= this.state.lastSeq || this.seenSeqs.has(seq);
  }

  private enqueueDue(event: SimEvent): void {
    const len = this.due.length;
    if (len === 0 || compareDue(this.due[len - 1]!, event) <= 0) {
      this.due.push(event);
      return;
    }
    let idx = len;
    while (idx > 0 && compareDue(this.due[idx - 1]!, event) > 0) {
      idx--;
    }
    this.due.splice(idx, 0, event);
  }

  private promoteExpiredReorder(now: number): void {
    if (this.reorderBuffer.size === 0) {
      return;
    }
    const ready: SimEvent[] = [];
    for (const [seq, item] of this.reorderBuffer.entries()) {
      if (now - item.arrivedAt >= this.reorderGraceMs) {
        ready.push(item.event);
        this.reorderBuffer.delete(seq);
      }
    }
    if (ready.length === 0) {
      return;
    }
    ready.sort((a, b) => a.seq - b.seq);
    for (const ev of ready) {
      this.contiguousSeq = Math.max(this.contiguousSeq, ev.seq);
      this.enqueueDue(ev);
    }
    while (this.reorderBuffer.has(this.contiguousSeq + 1)) {
      const next = this.reorderBuffer.get(this.contiguousSeq + 1)!;
      this.reorderBuffer.delete(this.contiguousSeq + 1);
      this.contiguousSeq = next.event.seq;
      this.enqueueDue(next.event);
    }
  }
}

function insertImmutableEvent(log: readonly SimEvent[], event: SimEvent): readonly SimEvent[] {
  const len = log.length;
  if (len === 0 || log[len - 1]!.seq < event.seq) {
    return [...log, event];
  }
  let lo = 0;
  let hi = len - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const midSeq = log[mid]!.seq;
    if (midSeq === event.seq) {
      return log;
    }
    if (midSeq < event.seq) {
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  return [...log.slice(0, lo), event, ...log.slice(lo)];
}

function appendImmutableEventLog(
  existing: readonly SimEvent[],
  incoming: readonly SimEvent[],
): readonly SimEvent[] {
  if (incoming.length === 0) {
    return existing;
  }
  if (incoming.length === 1) {
    return insertImmutableEvent(existing, incoming[0]!);
  }
  // Fast path: batch is strictly newer and strictly ascending in `seq`.
  const lastExistingSeq = existing.length > 0 ? existing[existing.length - 1]!.seq : -1;
  let strictlyNewer = incoming[0]!.seq > lastExistingSeq;
  if (strictlyNewer) {
    for (let i = 1; i < incoming.length; i++) {
      if (incoming[i]!.seq <= incoming[i - 1]!.seq) {
        strictlyNewer = false;
        break;
      }
    }
  }
  if (strictlyNewer) {
    return [...existing, ...incoming];
  }
  let next: readonly SimEvent[] = existing;
  for (const event of incoming) {
    next = insertImmutableEvent(next, event);
  }
  return next;
}

export const worldStore = new WorldStore();

export function useWorldVersion(store: WorldStore = worldStore): number {
  return useSyncExternalStore(store.subscribe, store.getVersion);
}

export function useWorldState(store: WorldStore = worldStore): WorldState {
  useWorldVersion(store);
  return store.getState();
}

export function useWorldSelect<T>(
  selector: (state: WorldState, store: WorldStore) => T,
  store: WorldStore = worldStore,
): T {
  return useSyncExternalStore(store.subscribe, () => selector(store.getState(), store));
}
