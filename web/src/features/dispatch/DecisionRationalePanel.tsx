import { Card, Empty, Input, Space, Table, Tag, Typography } from "antd";
import { useMemo, useState } from "react";

import type { DispatchDecisionItem, DispatchDecisionPage } from "@/shared/api/client";

export interface DecisionRationalePanelProps {
  page: DispatchDecisionPage | null;
  loading?: boolean;
}

export function DecisionRationalePanel({ page, loading = false }: DecisionRationalePanelProps) {
  const [filterText, setFilterText] = useState("");

  const filtered = useMemo(() => {
    const items = page?.items ?? [];
    const q = filterText.trim().toLowerCase();
    if (!q) return items;
    return items.filter(
      (d) =>
        (d.vehicle_id ?? "").toLowerCase().includes(q) ||
        (d.task_id ?? "").toLowerCase().includes(q) ||
        d.rationale.toLowerCase().includes(q) ||
        d.trigger.toLowerCase().includes(q),
    );
  }, [page, filterText]);

  return (
    <Card
      size="small"
      data-testid="decision-rationale-panel"
      title={`调度决策理由与候选对比（共 ${page?.total ?? 0} 条）`}
      extra={
        <Input
          aria-label="筛选决策理由"
          size="small"
          allowClear
          style={{ width: 190 }}
          placeholder="筛选车号/任务/理由..."
          value={filterText}
          onChange={(e) => setFilterText(e.target.value)}
        />
      }
    >
      {filtered.length === 0 && !loading ? (
        <Empty description="暂无派单与充电决策记录" image={Empty.PRESENTED_IMAGE_SIMPLE} />
      ) : (
        <Table<DispatchDecisionItem>
          rowKey="decision_seq"
          size="small"
          loading={loading}
          pagination={{ pageSize: 5, showSizeChanger: false }}
          dataSource={filtered}
          expandable={{
            expandedRowRender: (rec) => (
              <div style={{ fontSize: 12 }}>
                <Typography.Text type="secondary">
                  inputs_hash: <code>{rec.inputs_hash.slice(0, 16)}…</code> · 耗时{" "}
                  {rec.compute_ms.toFixed(2)} ms · 排除候选 ({rec.candidates.length})
                </Typography.Text>
                {rec.candidates.length > 0 && (
                  <Space orientation="vertical" size={2} style={{ display: "flex", marginTop: 6 }}>
                    {rec.candidates.slice(0, 6).map((c, idx) => (
                      <Typography.Text key={idx} style={{ fontSize: 11 }}>
                        <Tag>{String(c.outcome ?? "candidate")}</Tag>
                        score={typeof c.score === "number" ? c.score.toFixed(2) : "-"}{" "}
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
              title: "动作与主体",
              key: "subject",
              width: 150,
              render: (_v, r) => (
                <Space size={4} wrap>
                  <Tag color="blue">{r.action_type}</Tag>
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
            },
          ]}
        />
      )}
    </Card>
  );
}
