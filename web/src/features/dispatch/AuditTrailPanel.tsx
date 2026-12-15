import { Card, Table, Tabs, Tag, Typography } from "antd";

import type { AuditCommandItem, RunAuditResponse, UserActionItem } from "@/shared/api/client";

export interface AuditTrailPanelProps {
  audit: RunAuditResponse | null;
  loading?: boolean;
}

export function AuditTrailPanel({ audit, loading = false }: AuditTrailPanelProps) {
  return (
    <Card
      size="small"
      data-testid="audit-trail-panel"
      title={`审计轨迹（命令 ${audit?.commands.length ?? 0} · 人工审批 ${audit?.user_actions.length ?? 0} · 观测回执 ${audit?.observation_receipts.length ?? 0}）`}
    >
      <Tabs
        size="small"
        items={[
          {
            key: "commands",
            label: `命令回执 (${audit?.commands.length ?? 0})`,
            children: (
              <Table<AuditCommandItem>
                rowKey="command_id"
                size="small"
                loading={loading}
                pagination={{ pageSize: 5, showSizeChanger: false }}
                dataSource={audit?.commands ?? []}
                columns={[
                  {
                    title: "命令号",
                    dataIndex: "command_id",
                    width: 170,
                    render: (v: string) => <Typography.Text code>{v}</Typography.Text>,
                  },
                  { title: "动作", dataIndex: "action", width: 150 },
                  {
                    title: "期望版本",
                    dataIndex: "expected_revision",
                    width: 88,
                    render: (r: number) => `rev ${r}`,
                  },
                  {
                    title: "状态",
                    dataIndex: "status",
                    width: 110,
                    render: (s: string) => (
                      <Tag
                        color={
                          s === "acknowledged"
                            ? "green"
                            : s === "rejected" || s === "failed"
                              ? "red"
                              : "blue"
                        }
                      >
                        {s}
                      </Tag>
                    ),
                  },
                  {
                    title: "结果 / 拒绝原因",
                    key: "detail",
                    render: (_v, r) =>
                      r.error ? (
                        <Typography.Text type="danger">{r.error}</Typography.Text>
                      ) : (
                        <Typography.Text type="secondary">
                          已应用（rev {r.revision ?? r.expected_revision}）
                        </Typography.Text>
                      ),
                  },
                ]}
              />
            ),
          },
          {
            key: "user_actions",
            label: `人工审批记录 (${audit?.user_actions.length ?? 0})`,
            children: (
              <Table<UserActionItem>
                rowKey="action_id"
                size="small"
                loading={loading}
                pagination={{ pageSize: 5, showSizeChanger: false }}
                dataSource={audit?.user_actions ?? []}
                columns={[
                  {
                    title: "审计号",
                    dataIndex: "action_id",
                    width: 150,
                    render: (v: string) => <Typography.Text code>{v}</Typography.Text>,
                  },
                  {
                    title: "决策",
                    dataIndex: "action",
                    width: 90,
                    render: (a: string) => (
                      <Tag color={a === "approve" ? "green" : a === "reject" ? "red" : "blue"}>
                        {a}
                      </Tag>
                    ),
                  },
                  { title: "目标计划", dataIndex: "target", ellipsis: true },
                  { title: "原因", dataIndex: "reason", render: (v: string | null) => v ?? "-" },
                  {
                    title: "差异",
                    dataIndex: "diff",
                    render: (v: Record<string, unknown> | null) =>
                      v ? <code>{JSON.stringify(v)}</code> : "-",
                  },
                ]}
              />
            ),
          },
          {
            key: "observations",
            label: `观测回执 (${audit?.observation_receipts.length ?? 0})`,
            children: (
              <Table
                rowKey="receipt_id"
                size="small"
                loading={loading}
                pagination={{ pageSize: 5, showSizeChanger: false }}
                dataSource={audit?.observation_receipts ?? []}
                columns={[
                  { title: "来源", dataIndex: "source", width: 120 },
                  { title: "事件号", dataIndex: "event_id", width: 140 },
                  { title: "实体", dataIndex: "entity_id", width: 90 },
                  { title: "字段", dataIndex: "field", width: 100 },
                  {
                    title: "处置结果",
                    dataIndex: "outcome",
                    width: 110,
                    render: (o: string) => (
                      <Tag
                        color={
                          o === "applied" ? "green" : o === "quarantined" ? "purple" : "orange"
                        }
                      >
                        {o}
                      </Tag>
                    ),
                  },
                ]}
              />
            ),
          },
        ]}
      />
    </Card>
  );
}
