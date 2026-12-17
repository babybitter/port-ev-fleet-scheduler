import { Typography } from "antd";

import { EvaluationWorkbench } from "@/features/evaluation";
import { usePageTitle } from "@/shared/usePageTitle";

export function EvaluationPage() {
  usePageTitle("评估实验室");

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div className="page-header-row">
        <Typography.Title level={2}>评估实验室</Typography.Title>
        <Typography.Text type="secondary">
          多场景 × 多调度策略批量模拟对比 · 直观查看各策略优劣并导出报告
        </Typography.Text>
      </div>
      <EvaluationWorkbench />
    </div>
  );
}
