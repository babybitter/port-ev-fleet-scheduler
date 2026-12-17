import {
  Alert,
  Button,
  Card,
  Descriptions,
  Input,
  Modal,
  Radio,
  Space,
  Table,
  Tag,
  Typography,
} from "antd";
import { useState } from "react";

import type { PlanDecisionRequest, PlanItem, RunPlansResponse } from "@/shared/api/client";
import { policyLabel } from "@/shared/labels";

const PLAN_STATUS_META: Record<string, { color: string; label: string }> = {
  proposed: { color: "gold", label: "待审批" },
  approved: { color: "green", label: "已采纳" },
  executing: { color: "green", label: "执行中" },
  rejected: { color: "red", label: "已拒绝" },
  superseded: { color: "default", label: "已被新版本替代" },
};

export interface PlanApprovalPanelProps {
  plans: RunPlansResponse | null;
  loading?: boolean;
  canPropose?: boolean;
  onPropose?: () => Promise<void>;
  onDecide: (planId: string, body: PlanDecisionRequest) => Promise<void>;
}

export function PlanApprovalPanel({
  plans,
  loading = false,
  canPropose = false,
  onPropose,
  onDecide,
}: PlanApprovalPanelProps) {
  const [activePlan, setActivePlan] = useState<PlanItem | null>(null);
  const [action, setAction] = useState<"approve" | "modify" | "reject">("approve");
  const [reason, setReason] = useState("");
  const [diffText, setDiffText] = useState('{"charge_target_pct": 85}');
  const [submitting, setSubmitting] = useState(false);
  const [proposing, setProposing] = useState(false);
  const [proposeError, setProposeError] = useState<string | null>(null);
  const [modalError, setModalError] = useState<string | null>(null);

  const openModal = (plan: PlanItem) => {
    setActivePlan(plan);
    setAction("approve");
    setReason("");
    setModalError(null);
  };

  const handleConfirm = async () => {
    if (!activePlan) return;
    if (action === "reject" && !reason.trim()) {
      setModalError("拒绝计划必须填写原因。");
      return;
    }
    let modifications: Record<string, unknown> | null = null;
    if (action === "modify") {
      try {
        modifications = JSON.parse(diffText) as Record<string, unknown>;
      } catch {
        setModalError("修改内容必须是合法的 JSON 对象。");
        return;
      }
    }

    setSubmitting(true);
    setModalError(null);
    try {
      await onDecide(activePlan.plan_id, {
        action,
        expected_revision: activePlan.base_revision,
        reason: reason.trim() ? reason.trim() : null,
        modifications,
      });
      setActivePlan(null);
    } catch (err) {
      setModalError(
        err instanceof Error && err.message.trim()
          ? `提交审批失败：${err.message}。请核对当前状态版本后重试。`
          : "提交审批失败，请稍后重试。",
      );
    } finally {
      setSubmitting(false);
    }
  };

  const items = plans?.items ?? [];

  const handleProposeClick = () => {
    if (!onPropose) return;
    setProposing(true);
    setProposeError(null);
    void onPropose()
      .catch((err: unknown) => {
        setProposeError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => setProposing(false));
  };

  return (
    <>
      <Card
        size="small"
        data-testid="plan-approval-panel"
        title={`调度方案人工审批（共 ${items.length} 版 · 状态版本 v${plans?.run_revision ?? 0}）`}
        extra={
          onPropose && (
            <Button
              size="small"
              type="primary"
              ghost
              disabled={!canPropose}
              loading={proposing}
              data-testid="propose-plan-btn"
              onClick={handleProposeClick}
            >
              提交方案审批
            </Button>
          )
        }
      >
        {proposeError && (
          <Alert
            type="error"
            showIcon
            style={{ marginBottom: 10 }}
            data-testid="propose-plan-error"
            title="提交审批方案失败"
            description={proposeError}
            closable={{ onClose: () => setProposeError(null) }}
          />
        )}
        <Table<PlanItem>
          rowKey="plan_id"
          size="small"
          loading={loading}
          pagination={{ pageSize: 5, showSizeChanger: false }}
          scroll={{ x: "max-content" }}
          dataSource={items}
          columns={[
            {
              title: "方案版本",
              dataIndex: "plan_version",
              width: 76,
              render: (v: number) => <Tag color="blue">v{v}</Tag>,
            },
            { title: "方案编号", dataIndex: "plan_id", ellipsis: true },
            {
              title: "基于状态版本",
              dataIndex: "base_revision",
              width: 100,
              render: (r: number) => <Tag>v{r}</Tag>,
            },
            {
              title: "审批状态",
              dataIndex: "status",
              width: 112,
              render: (s: string) => {
                const meta = PLAN_STATUS_META[s] ?? { color: "gold", label: s };
                return <Tag color={meta.color}>{meta.label}</Tag>;
              },
            },
            {
              title: "决策数",
              key: "dec_count",
              width: 72,
              render: (_v, p) => p.decisions.length,
            },
            {
              title: "操作",
              key: "op",
              width: 110,
              render: (_v, p) => (
                <Button
                  size="small"
                  type={p.status === "proposed" ? "primary" : "default"}
                  disabled={p.status !== "proposed"}
                  data-testid={`approve-plan-btn-${p.plan_id}`}
                  onClick={() => openModal(p)}
                >
                  {p.status === "proposed" ? "审批确认" : "已处理"}
                </Button>
              ),
            },
          ]}
        />
      </Card>

      <Modal
        open={activePlan !== null}
        title={`方案审批确认 · ${activePlan?.plan_id ?? ""}`}
        okText="提交审批"
        cancelText="取消"
        confirmLoading={submitting}
        onOk={() => void handleConfirm()}
        onCancel={() => setActivePlan(null)}
        data-testid="plan-approval-modal"
      >
        {activePlan && (
          <Space orientation="vertical" size={12} style={{ width: "100%" }}>
            <Descriptions size="small" bordered column={2}>
              <Descriptions.Item label="调度策略">
                {policyLabel(activePlan.policy_id)}
              </Descriptions.Item>
              <Descriptions.Item label="基于状态版本">
                v{activePlan.base_revision}
              </Descriptions.Item>
              <Descriptions.Item label="决策摘要" span={2}>
                共 {activePlan.decisions.length} 条（
                {activePlan.decisions[0]?.rationale ?? "暂无决策摘要"}）
              </Descriptions.Item>
            </Descriptions>

            <Radio.Group
              value={action}
              onChange={(e) => setAction(e.target.value as "approve" | "modify" | "reject")}
            >
              <Space>
                <Radio value="approve">采纳 (Approve)</Radio>
                <Radio value="modify">修改 (Modify)</Radio>
                <Radio value="reject">拒绝 (Reject)</Radio>
              </Space>
            </Radio.Group>

            {action === "modify" && (
              <div>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  调整参数差异（JSON 格式，如目标充电电量百分比）：
                </Typography.Text>
                <Input.TextArea
                  rows={3}
                  aria-label="修改差异 JSON"
                  value={diffText}
                  onChange={(e) => setDiffText(e.target.value)}
                />
              </div>
            )}

            <div>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {action === "reject" ? "拒绝原因（必填）：" : "审批备注（可选）："}
              </Typography.Text>
              <Input.TextArea
                rows={2}
                aria-label="审批原因"
                placeholder={action === "reject" ? "请说明拒绝原因" : "可选说明"}
                value={reason}
                onChange={(e) => setReason(e.target.value)}
              />
            </div>

            {modalError && (
              <Alert type="error" showIcon title="审批未通过" description={modalError} />
            )}
          </Space>
        )}
      </Modal>
    </>
  );
}
