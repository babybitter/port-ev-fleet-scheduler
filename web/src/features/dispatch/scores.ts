export type Option = {
  vehicle: string;
  task: string;
  charger?: string | null;
  late: number;
  wait: number;
  energy: number;
  finish: number;
  priority: number;
  soc?: number;
  score: number;
};
export function terms(o: Option) {
  const weight = o.priority === 1 ? 4 : o.priority === 2 ? 2 : 1;
  return [weight * o.late, 0.55 * o.wait, 0.04 * o.energy, 0.005 * o.finish, o.priority - 3];
}
export function verifiedOptions(records: Record<string, unknown>[]) {
  return records
    .flatMap((c) => {
      const o = c.outcome as {
        task_id: string;
        vehicle_id: string;
        tardiness_min: number;
        energy_kwh: number;
        finish_min: number;
        soc_after_pct?: number;
        charge?: { wait_min: number; charger_id: string };
      };
      if (
        !o ||
        typeof c.score !== "number" ||
        !Number.isFinite(c.score) ||
        typeof o.task_id !== "string" ||
        typeof o.vehicle_id !== "string" ||
        ![
          o.finish_min,
          o.tardiness_min,
          o.energy_kwh,
          ...(o.charge ? [o.charge.wait_min] : []),
        ].every(Number.isFinite)
      )
        return [];
      const option = {
        vehicle: String(o.vehicle_id),
        task: String(o.task_id),
        charger: o.charge?.charger_id,
        late: o.tardiness_min!,
        wait: o.charge?.wait_min ?? 0,
        energy: o.energy_kwh!,
        finish: o.finish_min!,
        soc: o.soc_after_pct,
        score: c.score,
      };
      const matches = [1, 2, 3]
        .map((priority) => ({ ...option, priority }))
        .filter((row) => Math.abs(terms(row).reduce((a, b) => a + b, 0) - row.score) < 1e-6);
      return matches.length === 1 ? matches : [];
    })
    .sort((a, b) => a.score - b.score)
    .slice(0, 6);
}
