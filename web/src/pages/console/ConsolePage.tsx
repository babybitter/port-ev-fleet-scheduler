import { Card, Typography } from "antd";
import { useEffect } from "react";

import { PortSceneView } from "@/features/scene3d";
import { type ReplayFetcher, worldStore } from "@/features/world";
import { readRunEvents, readRunSnapshot } from "@/shared/api/client";
import { usePageTitle } from "@/shared/usePageTitle";

const replayFetcher: ReplayFetcher = {
  async readRunSnapshot(runId, options) {
    try {
      return await readRunSnapshot(runId, options);
    } catch {
      return null;
    }
  },
  readRunEvents,
};

export function ConsolePage() {
  usePageTitle("调度台");

  useEffect(() => {
    if (typeof window === "undefined") {
      return;
    }
    const params = new URLSearchParams(window.location.search);
    const runId = params.get("run_id");
    if (!runId) {
      return;
    }
    const rawSpeed = Number(params.get("speed") ?? "1");
    const speed = Number.isFinite(rawSpeed) && rawSpeed > 0 ? Math.min(60, rawSpeed) : 1;
    const rawAt = Number(params.get("t") ?? "0");
    const atMin = Number.isFinite(rawAt) && rawAt >= 0 ? rawAt : 0;

    worldStore.reset(runId);
    worldStore.setReplayClock({ speed, paused: false, t: atMin });
    void worldStore.seek(runId, atMin, replayFetcher).catch(() => undefined);

    return () => {
      worldStore.setReplayClock({ paused: true });
    };
  }, []);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <Typography.Title level={2} style={{ margin: 0 }}>
        调度台
      </Typography.Title>
      <Card size="small" title="港区三维数字孪生（12 节点 · 17 边 · 3 充电位）">
        <PortSceneView height={460} />
      </Card>
    </div>
  );
}
