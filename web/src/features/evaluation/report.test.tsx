import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Providers } from "@/app/providers";
import { checkTrials, reportLines } from "./reportData";
import { ReportDashboard } from "./ReportDashboard";
import { pdf, renderPdf } from "./pdf";
import type { PairedDeltaRow } from "./evaluationHelpers";
import type { EvaluationDetailResponse } from "@/shared/api/client";

const head =
  "scenario_id,policy_id,seed,on_time_completion_rate_pct,mean_tardiness_min,mean_charge_wait_min_per_session,energy_per_completed_task_kwh,completion_rate_pct,reserve_violations,energy_cost,unassigned_tasks";
const base = "S001,A,1,100,0,0,0,100,1,0,1";
const candidate = "S001,B,1,80,1,0,0,80,1,1,1";
const csv = [head, base, candidate, candidate.replace(",B,", ",C,")].join("\n");
const job = {
  job_id: "job1",
  suite: "班组",
  status: "completed",
  seeds: [1],
  scenario_ids: ["S001"],
  lease_until: null,
  progress: { total_trials: 3, completed_trials: 3, pending_trials: 0, progress_pct: 100 },
  policies: ["A", "B", "C"],
  report: { fingerprint: { code: "42" } },
} as EvaluationDetailResponse;
const row: PairedDeltaRow = {
  pair: "B-vs-A",
  metric: "on_time_completion_rate_pct",
  label: "准时率",
  unit: "%",
  group: "all",
  mean: -20,
  p90: -20,
  min: -20,
  max: -20,
  n: 1,
  unfavorable: true,
};
const rows = [row, { ...row, pair: "C-vs-A", unfavorable: false, unit: "分钟", label: "延误" }];
afterEach(() => vi.unstubAllGlobals());
it("validates exact samples even with the same row count, retaining all unfavorable items", () => {
  const report = checkTrials(csv, "A", "B", 1);
  expect(report.issues[0]).toContain(
    "准时率下降、延误增加、完成率下降、安全余量违规、电费增加、未派单",
  );
  for (const malformed of [
    csv.replace("B,1", "B,2"),
    csv.replace("B,1", "B,"),
    csv.replace("B,1,80", "B,1,"),
    csv + "\n" + base,
    head,
    [head, base].join("\n"),
  ])
    expect(() => checkTrials(malformed, "A", "B", 1)).toThrow();
  expect(() => checkTrials(csv, "A", "B", 2)).toThrow(/不匹配/);
  const text = reportLines("A", "suite", "a", "b", rows, report, "fp").join("");
  expect(text).toContain("退步");
  expect(text).toContain("百分点");
  expect(text).toContain("金额待同步");
});
function canvas() {
  const fillText = vi.fn();
  const context = {
    fillRect: vi.fn(),
    fillText,
    scale: vi.fn(),
    measureText: (s: string) => ({ width: s.length * 10 }),
  };
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
    context as unknown as CanvasRenderingContext2D,
  );
  const toBlob = vi
    .spyOn(HTMLCanvasElement.prototype, "toBlob")
    .mockImplementation((cb) => cb(new Blob(["JPEG"])));
  return { toBlob, fillText };
}
it("writes multipage A4 with correct byte offsets, long Chinese copy and encoding errors", async () => {
  const { toBlob, fillText } = canvas();
  const doc = await renderPdf(
    reportLines(
      "job",
      "中文".repeat(64),
      "a",
      "b",
      rows,
      { keys: Array(78).fill("S001 / 42"), issues: [] },
      "复现",
    ),
    rows,
  );
  expect(doc.type).toBe("application/pdf");
  expect(toBlob.mock.calls.length).toBeGreaterThan(2);
  expect(fillText.mock.calls.some((call) => String(call[0]).includes("本次配对未发现"))).toBe(true);
  const blob = pdf([new Blob(["x"]), new Blob(["yy"])]);
  const raw = await new Promise<string>((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.readAsText(blob);
  });
  const start = Number(raw.split("startxref\n")[1]!.split("\n")[0]);
  expect(raw.slice(start, start + 4)).toBe("xref");
  const offsets = [...raw.matchAll(/(\d{10}) 00000 n/g)];
  expect(offsets).toHaveLength(8);
  offsets.forEach(([, at], i) =>
    expect(raw.slice(Number(at))).toMatch(new RegExp("^" + (i + 1) + " 0 obj")),
  );
  toBlob.mockImplementation((cb) => cb(null));
  await expect(renderPdf([], [])).rejects.toThrow();
});
it("isolates review, retry and offline export by job and selected candidate", async () => {
  const { toBlob } = canvas();
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(new Response("", { status: 409 }))
    .mockImplementation(() => Promise.resolve(new Response(csv)));
  vi.stubGlobal("fetch", fetch);
  Object.defineProperty(URL, "createObjectURL", {
    value: vi.fn(() => "blob:report"),
    configurable: true,
  });
  Object.defineProperty(URL, "revokeObjectURL", { value: vi.fn(), configurable: true });
  const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  const { rerender } = render(
    <Providers>
      <ReportDashboard job={job} rows={rows} baseline="A" />
    </Providers>,
  );
  fireEvent.click(await screen.findByText("重新核对"));
  await screen.findByText(/核验 1 对/);
  const download = screen.getByTestId("eval-export-pdf");
  fireEvent.click(download);
  await waitFor(() => expect(click).toHaveBeenCalledTimes(1));
  fireEvent.change(screen.getByLabelText("候选策略"), { target: { value: "C" } });
  await screen.findByText(/核验 1 对/);
  expect(fetch).toHaveBeenCalledTimes(3);
  toBlob.mockImplementation((cb) => cb(null));
  fireEvent.click(download);
  await screen.findByText(/PDF 生成失败/);
  rerender(
    <Providers>
      <ReportDashboard
        key="other"
        job={{ ...job, job_id: "new", policies: ["A"] }}
        rows={[]}
        baseline="A"
      />
    </Providers>,
  );
  expect(screen.getByText(/没有可配对/)).toBeDefined();
  expect((screen.getByTestId("eval-export-pdf") as HTMLButtonElement).disabled).toBe(true);
});
