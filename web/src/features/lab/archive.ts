import raw from "./trials.csv?raw";
import archiveUrl from "./trials.csv?url";

export { archiveUrl };
export const metricKeys = [
  "mean_tardiness_min",
  "mean_charge_wait_min_per_session",
  "energy_per_completed_task_kwh",
  "on_time_completion_rate_pct",
  "completed_tasks",
] as const;
type Pair = { id: string; group: string; seed: string; a: number[]; b: number[] };

// The frozen base-30 extract has only identifiers and decimal fields, never quoted text.
export function pairedArchive(csv: string): Pair[] {
  const [header, ...lines] = csv.trim().split(/\r?\n/);
  const keys = header!.split(",");
  const groups = new Map<string, Partial<Pair>>();
  for (const line of lines) {
    const cells = line.split(",");
    const value = (name: string) => cells[keys.indexOf(name)];
    const id = value("scenario_id")!,
      group = value("load_regime")!,
      seed = value("seed")!;
    const policy = value("policy_id");
    const side = policy === "fcfs_baseline" ? "a" : policy === "rolling_heuristic" ? "b" : null;
    const row = groups.get(id) ?? { id, seed, group };
    const metrics = metricKeys.map((k) => Number(value(k) || NaN));
    if (
      !side ||
      !/^S\d{3}$/.test(id) ||
      !seed ||
      !group ||
      row[side] ||
      row.group !== group ||
      row.seed !== seed ||
      !metrics.every(Number.isFinite)
    )
      throw Error("历史实验存在重复或无效配对");
    row[side] = metrics;
    groups.set(id, row);
  }
  return [...groups.values()].map((row) => {
    if (!row.a || !row.b) throw Error("历史实验配对缺失");
    return row as Pair;
  });
}
export const pairs = pairedArchive(raw);
