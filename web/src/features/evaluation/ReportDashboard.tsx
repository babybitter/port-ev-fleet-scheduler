import { useState, useRef } from "react";
import { Button, Space, Alert } from "antd";
import { policyLabel } from "@/shared/labels";
import { evaluationExportUrl, type EvaluationDetailResponse } from "@/shared/api/client";
import { regimeLabelZh, type PairedDeltaRow } from "./evaluationHelpers";
import { checkTrials, reportLines } from "./reportData";
import { renderPdf } from "./pdf";
import { useQuery } from "@tanstack/react-query";

export function ReportDashboard({
  job,
  rows,
  baseline,
}: {
  job: EvaluationDetailResponse;
  rows: PairedDeltaRow[];
  baseline: string;
}) {
  const panel = useRef<HTMLDivElement>(null);
  const candidates = job.policies.filter((p) => p !== baseline);
  const [selected, set] = useState(candidates[0] ?? "");
  const [error, fail] = useState("");
  const [busy, start] = useState(false);
  const group = rows.filter((r) => r.pair === selected + "-vs-" + baseline);
  const unfavorable = group.filter((r) => r.unfavorable);
  const expected = job.progress.total_trials / job.policies.length;
  const review = useQuery({
    queryKey: ["paired-report", job.job_id, baseline, selected],
    enabled: !!selected && group.length > 0,
    retry: false,
    staleTime: Infinity,
    queryFn: async ({ signal }) => {
      const response = await fetch(evaluationExportUrl(job.job_id, "trials_csv"), { signal });
      if (!response.ok) throw Error("试验明细下载失败");
      return checkTrials(await response.text(), baseline, selected, expected);
    },
  });
  async function download() {
    if (!review.data) return;
    start(true);
    fail("");
    try {
      const lines = reportLines(
        job.job_id,
        job.suite,
        baseline,
        selected,
        group,
        review.data,
        JSON.stringify(job.report?.fingerprint),
      );
      const blob = await renderPdf(
        lines,
        group.filter((r) => r.group === "all"),
      );
      if (!panel.current) return;
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "港区调度评估-" + job.job_id + "-" + selected + ".pdf";
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    } catch {
      fail("PDF 生成失败，请检查浏览器画布支持。");
    } finally {
      start(false);
    }
  }
  return (
    <div
      ref={panel}
      data-testid="paired-report"
      style={{ padding: 12, background: "#f1f8f7", borderRadius: 8 }}
    >
      <Space wrap>
        <b>配对评估仪表盘</b>
        {selected && (
          <label>
            候选策略{" "}
            <select
              value={selected}
              onChange={(e) => {
                set(e.target.value);
                fail("");
              }}
              disabled={busy}
            >
              {candidates.map((p) => (
                <option value={p} key={p}>
                  {policyLabel(p)}
                </option>
              ))}
            </select>
          </label>
        )}
        <Button
          size="small"
          data-testid="eval-export-pdf"
          disabled={!review.data}
          loading={busy}
          onClick={() => void download()}
        >
          导出离线 PDF
        </Button>
      </Space>
      {!group.length ? (
        <p>没有可配对的候选数据，仅展示已完成的单策略指标。</p>
      ) : (
        <>
          <p>
            对照 · {policyLabel(baseline)} ｜ {unfavorable.length} 项分组指标退步
          </p>
          {unfavorable.map((r) => (
            <div key={r.group + r.metric}>
              {regimeLabelZh(r.group)} · {r.label} {r.mean.toFixed(3)}{" "}
              {r.unit === "%" ? "百分点" : r.unit}
            </div>
          ))}
          {review.data && (
            <details>
              <summary>
                核验 {review.data.keys.length} 对样本 · {review.data.issues.length} 组含退化或异常
              </summary>
              {review.data.issues.map((s) => (
                <p key={s}>{s}</p>
              ))}
            </details>
          )}
          {review.isError && (
            <Alert
              type="warning"
              title={review.error.message}
              action={<Button onClick={() => void review.refetch()}>重新核对</Button>}
            />
          )}
          {error && <Alert type="error" title={error} />}
        </>
      )}
    </div>
  );
}
