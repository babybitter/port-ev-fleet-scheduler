// Ported and adapted from port-logic (优秀开源项目/port-logic/frontend/src/ActionReceipt.tsx), Apache-2.0.
// Displays live command receipts (queued -> acknowledged/rejected/failed) and plan approval receipts with explicit rejection reasons.

import { Button, Space, Tag, Typography } from "antd";
import { useState } from "react";

export interface ActionReceiptEntry {
  id: string;
  kind: "command" | "plan_decision";
  title: string;
  status: string;
  detail: string;
  error?: string | null;
  revision?: number | null;
}

export interface ActionReceiptBarProps {
  receipts: readonly ActionReceiptEntry[];
}

const STATUS_COLORS: Record<string, string> = {
  queued: "processing",
  acknowledged: "success",
  approved: "success",
  rejected: "error",
  failed: "error",
};

const STATUS_LABELS: Record<string, string> = {
  queued: "已入队 (queued)",
  acknowledged: "已受理入队 (acknowledged)",
  approved: "已采纳 (approved)",
  rejected: "已拒绝 (rejected)",
  failed: "失败 (failed)",
};

export function ActionReceiptBar({ receipts }: ActionReceiptBarProps) {
  const [dismissedIds, setDismissedIds] = useState<Set<string>>(() => new Set());

  const visible = receipts.filter((r) => !dismissedIds.has(r.id)).slice(0, 5);
  if (visible.length === 0) {
    return null;
  }

  return (
    <div
      data-testid="action-receipt-bar"
      role="status"
      style={{ display: "flex", flexDirection: "column", gap: 6 }}
    >
      {visible.map((r) => {
        const isErr = r.status === "rejected" || r.status === "failed";
        return (
          <div
            key={r.id}
            data-testid={`action-receipt-${r.id}`}
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              gap: 10,
              padding: "8px 12px",
              borderRadius: 6,
              border: `1px solid ${isErr ? "#FCA5A5" : "#BAE6FD"}`,
              background: isErr ? "#FEF2F2" : "#F0F9FF",
            }}
          >
            <Space wrap size={8}>
              <Tag color={STATUS_COLORS[r.status] ?? "default"}>
                {STATUS_LABELS[r.status] ?? r.status}
              </Tag>
              <Typography.Text strong>{r.title}</Typography.Text>
              <Typography.Text type={isErr ? "danger" : "secondary"} style={{ fontSize: 12 }}>
                {r.error ? `拒绝原因：${r.error}` : r.detail}
              </Typography.Text>
              {r.revision !== null && r.revision !== undefined && <Tag>rev {r.revision}</Tag>}
            </Space>
            <Button
              size="small"
              type="text"
              aria-label="Dismiss action receipt"
              onClick={() =>
                setDismissedIds((prev) => {
                  const next = new Set(prev);
                  next.add(r.id);
                  return next;
                })
              }
            >
              ×
            </Button>
          </div>
        );
      })}
    </div>
  );
}
