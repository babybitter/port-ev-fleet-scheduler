import { Card, Empty, Input, Space, Table, Tag, Tooltip, Typography } from "antd";
import { useMemo, useState } from "react";

import type { DispatchDecisionItem, DispatchDecisionPage } from "@/shared/api/client";

export interface DecisionRationalePanelProps {
  page: DispatchDecisionPage | null;
  loading?: boolean;
}

const ACTION_TYPE_LABELS: Record<string, string> = {
  assign: "安排任务",
  give_up: "未派单",
  charge: "安排充电",
  rebalance: "空车调拨",
  hold: "暂缓等待",
};

const CANDIDATE_OUTCOME_LABELS: Record<string, string> = {
  selected: "已选中",
  rejected: "未采用",
  candidate: "备选方案",
};

export function DecisionRationalePanel({ page, loading = false }: DecisionRationalePanelProps) {
  const [filterText, setFilterText] = useState("");

  const items = useMemo(() => page?.items ?? [], [page]);
  const total = page?.total ?? 0;

  const filtered = useMemo(() => {
    const q = filterText.trim().toLowerCase();
    if (!q) return items;
    return items.filter(
      (d) =>
        (d.vehicle_id ?? "").toLowerCase().includes(q) ||
        (d.task_id ?? "").toLowerCase().includes(q) ||
        d.rationale.toLowerCase().includes(q) ||
        d.trigger.toLowerCase().includes(q),
    );
  }, [items, filterText]);

  return (
    <Card
      size="small"
      data-testid="decision-rationale-panel"
      title={
        filterText.trim()
          ? `调度决策理由（匹配 ${filtered.length} / 已加载 ${items.length} · 共 ${total} 条）`
          : total > items.length
            ? `调度决策理由（显示最近 ${items.length} / 共 ${total} 条）`
            : `调度决策理由与候选对比（共 ${total} 条）`
      }
      extra={
        <Input
          aria-label="筛选决策理由"
          size="small"
          allowClear
          style={{ width: "100%", maxWidth: 190, minWidth: 0 }}
          placeholder="搜索车号/任务/理由..."
          value={filterText}
          onChange={(e) => setFilterText(e.target.value)}
        />
      }
    >
      <Typography.Text
        type="secondary"
        data-testid="decision-scope-hint"
        style={{ display: "block", fontSize: 11, marginBottom: 8 }}
      >
        筛选范围：仅在当前已加载的最近 {items.length} / 共 {total}{" "}
        条决策内按完整对象编号（车号、任务号）或理由检索；展开行最多展示前 6 项备选方案对比。
      </Typography.Text>
      {filtered.length === 0 && !loading ? (
        <Empty
          description={
            items.length === 0
              ? "尚无调度决策记录，可点击上方「推进下一步」或「推进 60 分钟」查看派单与充电安排。"
              : "当前筛选条件下暂无匹配决策，请清空筛选词后查看。"
          }
          image={Empty.PRESENTED_IMAGE_SIMPLE}
        />
      ) : (
        <Table<DispatchDecisionItem>
          rowKey="decision_seq"
          size="small"
          loading={loading}
          pagination={{ pageSize: 5, showSizeChanger: false }}
          scroll={{ x: "max-content" }}
          dataSource={filtered}
          expandable={{
            expandedRowRender: (rec) => (
              <div style={{ fontSize: 12, maxWidth: "100%", overflowX: "auto" }}>
                <Typography.Text type="secondary">
                  输入校验指纹 (inputs_hash)：<code>{rec.inputs_hash.slice(0, 16)}…</code> ·
                  计算用时 {rec.compute_ms.toFixed(2)} ms · 备选方案对比 ({rec.candidates.length}
                  {rec.candidates.length > 6 ? "，仅展示前 6 项" : ""})
                </Typography.Text>
                {rec.candidates.length > 0 && (
                  <Space orientation="vertical" size={2} style={{ display: "flex", marginTop: 6 }}>
                    {rec.candidates.slice(0, 6).map((c, idx) => (
                      <Typography.Text key={idx} style={{ fontSize: 11 }}>
                        <Tag>
                          {CANDIDATE_OUTCOME_LABELS[String(c.outcome ?? "candidate")] ??
                            String(c.outcome ?? "备选方案")}
                        </Tag>
                        综合评分={typeof c.score === "number" ? c.score.toFixed(2) : "-"}{" "}
                        <code>{JSON.stringify(c.action ?? c)}</code>
                      </Typography.Text>
                    ))}
                  </Space>
                )}
              </div>
            ),
          }}
          columns={[
            {
              title: "#",
              dataIndex: "decision_seq",
              width: 52,
              render: (v: number) => <Typography.Text code>{v}</Typography.Text>,
            },
            {
              title: "时刻",
              dataIndex: "sim_time_min",
              width: 68,
              render: (t: number) => `${t.toFixed(1)}m`,
            },
            {
              title: "动作与对象",
              key: "subject",
              width: 170,
              render: (_v, r) => (
                <Space size={4} wrap>
                  <Tag color="blue">{ACTION_TYPE_LABELS[r.action_type] ?? r.action_type}</Tag>
                  {r.vehicle_id && <Tag>{r.vehicle_id}</Tag>}
                  {r.task_id && <Tag color="geekblue">{r.task_id}</Tag>}
                  {r.charger_id && <Tag color="cyan">{r.charger_id}</Tag>}
                </Space>
              ),
            },
            {
              title: "选择理由",
              dataIndex: "rationale",
              ellipsis: true,
              render: (text: string) => (
                <Tooltip title={text}>
                  <span>{text}</span>
                </Tooltip>
              ),
            },
          ]}
        />
      )}
    </Card>
  );
}
