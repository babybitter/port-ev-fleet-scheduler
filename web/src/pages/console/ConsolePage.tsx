import { Card, Typography } from "antd";

import { PortSceneView } from "@/features/scene3d";
import { usePageTitle } from "@/shared/usePageTitle";

export function ConsolePage() {
  usePageTitle("调度台");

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
