import { PortWsClient, type PortWsClientOptions } from "@/shared/ws";

import type { WorldStore } from "./store";

export interface WorldWsBridge {
  client: PortWsClient;
  followRun: (runId: string, options?: { catchup?: boolean }) => Promise<void>;
  stop: () => void;
}

/** Connect a `WorldStore` to `/ws` (`events-v1`) with seq-resumable subscription. */
export function createWorldWsBridge(
  store: WorldStore,
  options: Omit<PortWsClientOptions, "onFrame" | "onConnectionChange" | "getAfterSeq"> = {},
): WorldWsBridge {
  const client = new PortWsClient({
    ...options,
    getAfterSeq: (runId) => (store.state.runId === runId ? store.getHighWaterSeq() : 0),
    onFrame: (frame) => store.handleWsFrame(frame),
    onConnectionChange: (connected) => store.setConnected(connected),
  });

  return {
    client,
    async followRun(runId: string, subOptions?: { catchup?: boolean }) {
      if (store.state.runId !== runId) {
        store.reset(runId);
      }
      store.startPlayoutLoop();
      await client.subscribe(runId, {
        afterSeq: store.getHighWaterSeq(),
        catchup: subOptions?.catchup,
      });
    },
    stop() {
      store.stopPlayoutLoop();
      client.disconnect();
    },
  };
}
