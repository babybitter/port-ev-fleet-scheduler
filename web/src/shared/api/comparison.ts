import type { Run } from "@/features/lab/model";
import type { Config } from "@/features/lab/replay";

export async function requestComparison(config: Config, signal: AbortSignal): Promise<Run> {
  const query = new URLSearchParams(Object.entries(config).map(([k, v]) => [k, String(v)]));
  const r = await fetch("/lab/compare?" + query, {
    signal: AbortSignal.any([signal, AbortSignal.timeout(30000)]),
    credentials: "omit",
  });
  const errors: Record<number, string> = {
    404: "场景不存在",
    409: "分叉前事件或决策不一致，已停止对比",
    422: "请核对模式、种子和扰动参数",
    429: "计算繁忙，请稍后重试",
    504: "对比仿真超时",
  };
  if (!r.ok) throw Error(errors[r.status] ?? "对比服务不可用，请检查 /lab/health");
  if (!r.headers.get("content-type")?.includes("application/json"))
    throw Error("对比代理配置错误，未收到 JSON");
  const result: Run = await r.json();
  if (
    result.version !== "1.0" ||
    result.sid !== config.sid ||
    result.seed !== config.seed ||
    result.mode !== config.mode ||
    [result.left, result.right].some(
      (s) =>
        !s?.replans ||
        s.events.at(-1)?.k !== "run.finished" ||
        s.events.some((e) => e.k === "task.completed" && !Number.isFinite(e.p.with_travel_kwh)),
    )
  )
    throw Error("对比版本或样本不完整，请核对服务");
  return result;
}
