// WebSocket client for `/ws` (`events-v1` subprotocol) with subscribe-before-catchup,
// REST snapshot + event gap-fill, seq-based cursor resume, and exponential backoff reconnect.

import { ApiError, readRunEvents, readRunSnapshot } from "@/shared/api/client";
import type { EventPage } from "@/shared/api/generated/event-page.v1";
import type { Snapshot } from "@/shared/api/generated/snapshot.v1";
import type { WsFrame } from "@/shared/api/generated/ws-frame.v1";
import type { WsRequest } from "@/shared/api/generated/ws-request.v1";

export const WS_PROTOCOL = "events-v1";
export const DEFAULT_BASE_BACKOFF_MS = 500;
export const DEFAULT_MAX_BACKOFF_MS = 15_000;
export const DEFAULT_PING_INTERVAL_MS = 25_000;

export interface WebSocketLike {
  readonly readyState: number;
  onopen: ((ev: Event) => void) | null;
  onmessage: ((ev: MessageEvent) => void) | null;
  onerror: ((ev: Event) => void) | null;
  onclose: ((ev: CloseEvent) => void) | null;
  send(data: string): void;
  close(code?: number, reason?: string): void;
}

export interface WsCatchupFetcher {
  readRunSnapshot(runId: string): Promise<Snapshot | null>;
  readRunEvents(runId: string, afterSeq: number, limit?: number): Promise<EventPage>;
}

export interface PortWsClientOptions {
  url?: string;
  subprotocol?: string | null;
  createSocket?: (url: string, protocols?: string | string[]) => WebSocketLike;
  fetcher?: WsCatchupFetcher;
  getAfterSeq?: (runId: string) => number;
  baseBackoffMs?: number;
  maxBackoffMs?: number;
  pingIntervalMs?: number;
  onFrame?: (frame: WsFrame) => void;
  onConnectionChange?: (connected: boolean) => void;
  onReconnectScheduled?: (delayMs: number, attempt: number) => void;
}

const WS_OPEN = 1;

export function defaultWsUrl(): string {
  if (typeof window === "undefined") {
    return "ws://127.0.0.1:8080/ws";
  }
  const scheme = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${scheme}//${window.location.host}/ws`;
}

const defaultFetcher: WsCatchupFetcher = {
  async readRunSnapshot(runId: string): Promise<Snapshot | null> {
    try {
      return await readRunSnapshot(runId);
    } catch (error: unknown) {
      if (error instanceof ApiError && error.status === 404) {
        return null;
      }
      throw error;
    }
  },
  readRunEvents(runId: string, afterSeq: number, limit = 2000): Promise<EventPage> {
    return readRunEvents(runId, afterSeq, limit);
  },
};

function isWsFrame(value: unknown): value is WsFrame {
  return (
    typeof value === "object" &&
    value !== null &&
    "type" in value &&
    typeof (value as { type: unknown }).type === "string"
  );
}

export class PortWsClient {
  connected = false;
  reconnectAttempt = 0;

  private readonly url: string;
  private readonly subprotocol: string | null;
  private readonly createSocket: (url: string, protocols?: string | string[]) => WebSocketLike;
  private readonly fetcher: WsCatchupFetcher;
  private readonly getAfterSeq: (runId: string) => number;
  private readonly baseBackoffMs: number;
  private readonly maxBackoffMs: number;
  private readonly pingIntervalMs: number;
  private readonly onFrame?: (frame: WsFrame) => void;
  private readonly onConnectionChange?: (connected: boolean) => void;
  private readonly onReconnectScheduled?: (delayMs: number, attempt: number) => void;

  private socket: WebSocketLike | null = null;
  private activeRunId: string | null = null;
  private intentionalClose = false;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private pingTimer: ReturnType<typeof setInterval> | null = null;
  private catchupGen = 0;

  constructor(options: PortWsClientOptions = {}) {
    this.url = options.url ?? defaultWsUrl();
    this.subprotocol = options.subprotocol === undefined ? WS_PROTOCOL : options.subprotocol;
    this.createSocket =
      options.createSocket ??
      ((url, protocols) =>
        protocols !== undefined ? new WebSocket(url, protocols) : new WebSocket(url));
    this.fetcher = options.fetcher ?? defaultFetcher;
    this.getAfterSeq = options.getAfterSeq ?? (() => 0);
    this.baseBackoffMs = options.baseBackoffMs ?? DEFAULT_BASE_BACKOFF_MS;
    this.maxBackoffMs = options.maxBackoffMs ?? DEFAULT_MAX_BACKOFF_MS;
    this.pingIntervalMs = options.pingIntervalMs ?? DEFAULT_PING_INTERVAL_MS;
    this.onFrame = options.onFrame;
    this.onConnectionChange = options.onConnectionChange;
    this.onReconnectScheduled = options.onReconnectScheduled;
  }

  getActiveRunId(): string | null {
    return this.activeRunId;
  }

  connect(): void {
    if (this.socket !== null) {
      return;
    }
    this.intentionalClose = false;
    this.clearReconnectTimer();

    const ws =
      this.subprotocol !== null
        ? this.createSocket(this.url, this.subprotocol)
        : this.createSocket(this.url);
    this.socket = ws;

    ws.onopen = () => {
      if (this.socket !== ws) {
        return;
      }
      this.reconnectAttempt = 0;
      this.setConnected(true);
      this.startPingTimer();
      if (this.activeRunId !== null) {
        this.send({
          op: "subscribe",
          run_id: this.activeRunId,
          after_seq: this.getAfterSeq(this.activeRunId),
        });
      }
    };

    ws.onmessage = (event: MessageEvent) => {
      if (this.socket !== ws || typeof event.data !== "string") {
        return;
      }
      let parsed: unknown;
      try {
        parsed = JSON.parse(event.data);
      } catch {
        return;
      }
      if (isWsFrame(parsed)) {
        this.onFrame?.(parsed);
      }
    };

    ws.onerror = () => {
      // Close event handles reconnect scheduling.
    };

    ws.onclose = () => {
      if (this.socket !== ws) {
        return;
      }
      this.socket = null;
      this.stopPingTimer();
      this.setConnected(false);
      if (!this.intentionalClose) {
        this.scheduleReconnect();
      }
    };
  }

  disconnect(): void {
    this.intentionalClose = true;
    this.catchupGen++;
    this.clearReconnectTimer();
    this.stopPingTimer();
    const ws = this.socket;
    this.socket = null;
    this.setConnected(false);
    ws?.close(1000, "client disconnect");
  }

  send(request: WsRequest): boolean {
    if (this.socket === null || this.socket.readyState !== WS_OPEN) {
      return false;
    }
    this.socket.send(JSON.stringify(request));
    return true;
  }

  ping(): boolean {
    return this.send({ op: "ping" });
  }

  /**
   * Subscribe to `runId`, sending the WebSocket `subscribe` frame before any optional
   * REST snapshot/events catchup so concurrent commits are buffered rather than missed.
   */
  async subscribe(
    runId: string,
    options: { afterSeq?: number; catchup?: boolean } = {},
  ): Promise<void> {
    if (this.activeRunId !== null && this.activeRunId !== runId) {
      this.send({ op: "unsubscribe", run_id: this.activeRunId });
    }
    this.activeRunId = runId;
    const afterSeq = options.afterSeq ?? this.getAfterSeq(runId);

    if (this.socket === null) {
      this.connect();
    } else if (this.socket.readyState === WS_OPEN) {
      this.send({ op: "subscribe", run_id: runId, after_seq: afterSeq });
    }

    if (options.catchup) {
      await this.catchUpFromRest(runId, afterSeq);
    }
  }

  unsubscribe(runId?: string): void {
    const target = runId ?? this.activeRunId;
    if (target === null) {
      return;
    }
    if (this.activeRunId === target) {
      this.activeRunId = null;
      this.catchupGen++;
    }
    this.send({ op: "unsubscribe", run_id: target });
  }

  /**
   * Backfill snapshot (when `afterSeq === 0`) and missing events after `cursor` via REST.
   * Safe to invoke after WS `subscribe`: frames emitted twice are deduplicated by `seq`.
   */
  async catchUpFromRest(runId: string, afterSeq = 0): Promise<number> {
    const gen = ++this.catchupGen;
    let cursor = afterSeq;

    if (afterSeq === 0) {
      const snap = await this.fetcher.readRunSnapshot(runId);
      if (gen !== this.catchupGen) {
        return 0;
      }
      if (snap !== null) {
        this.onFrame?.({
          type: "snapshot",
          run_id: snap.run_id,
          snapshot_seq: snap.snapshot_seq,
          sim_time_min: snap.sim_time_min,
          last_seq: snap.last_event_seq,
          state: snap.state,
        });
        cursor = Math.max(cursor, snap.last_event_seq);
      }
    }

    let delivered = 0;
    while (gen === this.catchupGen) {
      const page = await this.fetcher.readRunEvents(runId, cursor, 2000);
      if (gen !== this.catchupGen) {
        return delivered;
      }
      if (page.events.length === 0) {
        break;
      }
      const [first, ...rest] = page.events;
      if (first !== undefined) {
        this.onFrame?.({
          type: "events",
          run_id: runId,
          first_seq: first.seq,
          events: [first, ...rest],
        });
        delivered += page.events.length;
        cursor = page.events[page.events.length - 1]!.seq;
      }
      if (cursor >= page.last_seq) {
        break;
      }
    }
    return delivered;
  }

  private setConnected(next: boolean): void {
    if (this.connected !== next) {
      this.connected = next;
      this.onConnectionChange?.(next);
    }
  }

  private scheduleReconnect(): void {
    this.clearReconnectTimer();
    const attempt = this.reconnectAttempt;
    const delayMs = Math.min(this.maxBackoffMs, this.baseBackoffMs * 2 ** attempt);
    this.reconnectAttempt = attempt + 1;
    this.onReconnectScheduled?.(delayMs, this.reconnectAttempt);
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      if (!this.intentionalClose) {
        this.connect();
      }
    }, delayMs);
  }

  private clearReconnectTimer(): void {
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }

  private startPingTimer(): void {
    this.stopPingTimer();
    if (this.pingIntervalMs <= 0) {
      return;
    }
    this.pingTimer = setInterval(() => {
      this.ping();
    }, this.pingIntervalMs);
  }

  private stopPingTimer(): void {
    if (this.pingTimer !== null) {
      clearInterval(this.pingTimer);
      this.pingTimer = null;
    }
  }
}
