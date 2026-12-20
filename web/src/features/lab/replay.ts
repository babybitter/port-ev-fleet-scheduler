import { initial, type E, type Run, type Side } from "./model";
export type Config = typeof initial;
export const historyKey = "comparison-v1";
export function readHistory(): Config[] {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(historyKey) ?? "[]");
    if (Array.isArray(parsed))
      return parsed
        .filter(
          (c) =>
            c &&
            typeof c.sid === "string" &&
            ["dual", "branch"].includes(c.mode) &&
            [c.seed, c.kind, c.count, c.charger, c.at].every(Number.isInteger),
        )
        .slice(0, 10);
  } catch {
    return [];
  }
  return [];
}
export function remember(c: Config) {
  const list = [c, ...readHistory().filter((v) => JSON.stringify(v) !== JSON.stringify(c))].slice(
    0,
    10,
  );
  try {
    localStorage.setItem(historyKey, JSON.stringify(list));
  } catch {
    return list;
  }
  return list;
}
export function configFor(search: string, command: boolean) {
  const p = new URLSearchParams(search);
  const sid = p.get("case");
  if (p.get("show") === "1" || command) return { ...initial, mode: "branch" };
  return sid && /^S(00[1-9]|0[12][0-9]|030)$/.test(sid)
    ? { ...initial, sid, kind: -1, seed: Number(p.get("seed") ?? 42) }
    : null;
}
export function costInputs(events: E[]) {
  const done = events.filter((e) => e.k === "task.completed");
  return {
    ids: done
      .map((e) => e.id)
      .sort()
      .join(","),
    energy: done.reduce((v, e) => v + e.p.with_travel_kwh, 0),
    delay: done.reduce((v, e) => v + e.p.tardiness_min, 0),
    hours: events.reduce((v, e) => v + (e.k === "charge.started" ? e.p.wait_min / 60 : 0), 0),
  };
}
export function traceEvents(events: E[], side: Side) {
  const releases = new Set(side.replans.flatMap((a) => a.releases));
  return events.map(({ seq, k, t, id, p }) => ({
    seq,
    t,
    entity: id,
    type: releases.has(seq) ? "task.recalled" : k,
    payload: p,
  }));
}
export function activeAssignments(side: Side, t: number, until = Infinity) {
  const map = new Map<string, E>();
  const releases = new Set(side.replans.flatMap((a) => a.releases));
  for (const e of side.events) {
    if (e.t > t || e.seq >= until) break;
    if (e.k === "task.assigned") map.set(e.id, e);
    if (releases.has(e.seq) || e.k === "task.unassigned") map.delete(e.id);
  }
  return map;
}
// Compare the state at every decision instant, so a later reassignment cannot erase the first split.
export function firstDifference(run: Run) {
  const start = run.mode === "branch" ? run.event!.start_min : 0;
  const times = new Set(
    [...run.left.events, ...run.right.events]
      .filter((e) => e.t >= start && e.k === "task.assigned")
      .map((e) => e.t),
  );
  for (const t of [...times].sort((a, b) => a - b)) {
    const l = activeAssignments(run.left, t),
      r = activeAssignments(run.right, t);
    for (const id of new Set([...l.keys(), ...r.keys()])) {
      const a = l.get(id),
        b = r.get(id);
      if (
        !a ||
        !b ||
        a.p.vehicle_id !== b.p.vehicle_id ||
        a.t !== b.t ||
        Math.abs(a.p.planned_finish_min - b.p.planned_finish_min) > 1e-6
      )
        return { id, t, a, b };
    }
  }
  return null;
}
