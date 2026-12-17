import { Card, Table, Tabs, Tag, Typography } from "antd";

import {
  COMMAND_ACTION_LABEL,
  JOB_OP_LABEL,
  JOB_STATUS_LABEL,
  OBSERVATION_FIELD_LABEL,
} from "@/shared/labels";

import type {
  AuditCommandItem,
  AuditJobItem,
  RunAuditResponse,
  UserActionItem,
} from "@/shared/api/client";

export interface AuditTrailPanelProps {
  audit: RunAuditResponse | null;
  loading?: boolean;
}

const COMMAND_STATUS_LABELS: Record<string, string> = {
  queued: "排队中",
  acknowledged: "已受理入队",
  rejected: "已拒绝",
  failed: "投递失败",
};

const ACTION_LABELS: Record<string, string> = {
  approve: "采纳",
  modify: "修改",
  reject: "拒绝",
};

const OUTCOME_LABELS: Record<string, string> = {
  applied: "已采信",
  quarantined: "已隔离",
  stale: "已标过期",
  duplicate: "已去重",
};

const JOB_STATUS_TAG = (s: string) => {
  if (s === "completed") return { color: "green", text: "已完成" };
  if (s === "failed" || s === "abandoned") return { color: "red", text: JOB_STATUS_LABEL[s] ?? s };
  if (s === "running") return { color: "processing", text: "执行中" };
  return { color: "default", text: JOB_STATUS_LABEL[s] ?? s };
};

type CommandOrJobRow =
  | ({ rowKind: "command"; rowKey: string } & AuditCommandItem)
  | ({ rowKind: "job"; rowKey: string } & AuditJobItem);

export function AuditTrailPanel({ audit, loading = false }: AuditTrailPanelProps) {
  const commandAndJobRows: CommandOrJobRow[] = [
    ...(audit?.commands ?? []).map((cmd): CommandOrJobRow => ({
      ...cmd,
      rowKind: "command",
      rowKey: `cmd:${cmd.command_id}`,
    })),
    ...(audit?.jobs ?? []).map((job): CommandOrJobRow => ({
      ...job,
      rowKind: "job",
      rowKey: `job:${job.job_id}`,
    })),
  ];

  return (
    <Card
      size="small"
      data-testid="audit-trail-panel"
      title={`审计轨迹（命令 ${audit?.commands.length ?? 0} · 人工审批 ${audit?.user_actions.length ?? 0} · 观测回执 ${audit?.observation_receipts.length ?? 0} · 后台作业 ${audit?.jobs.length ?? 0}）`}
    >
      <Tabs
        size="small"
        items={[
          {
            key: "commands",
            label: `命令回执 (${audit?.commands.length ?? 0})`,
            children: (
              <Table<CommandOrJobRow>
                rowKey="rowKey"
                size="small"
                loading={loading}
                pagination={{ pageSize: 5, showSizeChanger: false }}
                scroll={{ x: "max-content" }}
                dataSource={commandAndJobRows}
                columns={[
                  {
                    title: "编号 / 类型",
                    key: "id",
                    width: 185,
                    render: (_v, r) =>
                      r.rowKind === "command" ? (
                        <Typography.Text code>{r.command_id}</Typography.Text>
                      ) : (
                        <Typography.Text code type="secondary">
                          {r.job_id}
                        </Typography.Text>
                      ),
                  },
                  {
                    title: "动作",
                    key: "action",
                    width: 150,
                    render: (_v, r) =>
                      r.rowKind === "command"
                        ? (COMMAND_ACTION_LABEL[r.action] ?? r.action)
                        : `后台任务 · ${JOB_OP_LABEL[r.op] ?? r.op} (${r.op})`,
                  },
                  {
                    title: "版本 / 时刻",
                    key: "rev",
                    width: 96,
                    render: (_v, r) =>
                      r.rowKind === "command"
                        ? `v${r.expected_revision}`
                        : `${r.sim_time_min.toFixed(1)}m`,
                  },
                  {
                    title: "状态",
                    key: "status",
                    width: 120,
                    render: (_v, r) => {
                      if (r.rowKind === "command") {
                        return (
                          <Tag
                            color={
                              r.status === "acknowledged"
                                ? "green"
                                : r.status === "rejected" || r.status === "failed"
                                  ? "red"
                                  : "blue"
                            }
                          >
                            {COMMAND_STATUS_LABELS[r.status] ?? r.status}
                          </Tag>
                        );
                      }
                      const tag = JOB_STATUS_TAG(r.status);
                      return <Tag color={tag.color}>{tag.text}</Tag>;
                    },
                  },
                  {
                    title: "执行结果 / 拒绝原因",
                    key: "detail",
                    render: (_v, r) => {
                      if (r.rowKind === "command") {
                        if (r.error) {
                          return <Typography.Text type="danger">{r.error}</Typography.Text>;
                        }
                        if (r.status === "queued") {
                          return (
                            <Typography.Text type="secondary">
                              仍在命令队列中，等待调度器受理
                            </Typography.Text>
                          );
                        }
                        return (
                          <Typography.Text type="secondary">
                            指令已受理（状态版本 v{r.revision ?? r.expected_revision}
                            ），实际生效情况请结合下方作业与回放事件核对
                          </Typography.Text>
                        );
                      }
                      if (r.error) {
                        return (
                          <Typography.Text type="danger">
                            {r.failure ? `[${r.failure}] ` : ""}
                            {r.error}
                          </Typography.Text>
                        );
                      }
                      return (
                        <Typography.Text type="secondary">
                          {r.finished_at ? "后台任务执行完成" : "后台执行中，请稍候…"}
                        </Typography.Text>
                      );
                    },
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
                scroll={{ x: "max-content" }}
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
                    width: 130,
                    render: (a: string) => (
                      <Tag color={a === "approve" ? "green" : a === "reject" ? "red" : "blue"}>
                        {ACTION_LABELS[a] ?? a}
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
                scroll={{ x: "max-content" }}
                dataSource={audit?.observation_receipts ?? []}
                columns={[
                  { title: "来源", dataIndex: "source", width: 120 },
                  { title: "事件号", dataIndex: "event_id", width: 140 },
                  { title: "实体", dataIndex: "entity_id", width: 110 },
                  {
                    title: "字段",
                    dataIndex: "field",
                    width: 120,
                    render: (f: string) => OBSERVATION_FIELD_LABEL[f] ?? f,
                  },
                  {
                    title: "处置结果",
                    dataIndex: "outcome",
                    width: 150,
                    render: (o: string) => (
                      <Tag
                        color={
                          o === "applied" ? "green" : o === "quarantined" ? "purple" : "orange"
                        }
                      >
                        {OUTCOME_LABELS[o] ?? o}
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
