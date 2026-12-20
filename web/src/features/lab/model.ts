import type { Option } from "@/features/dispatch/scores";
export type Audit = {
  seq: number;
  t: number;
  phase: string;
  direct: string[];
  reopened: string[];
  retained: string[];
  released: string[];
  locked: string[];
  introduced: string[];
  assignments: number[];
  cancellations: number[];
  releases: number[];
  road_factor: number;
};
export type E = {
  seq: number;
  t: number;
  k: string;
  id: string;
  p: {
    vehicle_id: string;
    task_id: string;
    charger_id: string;
    node_id: string;
    path: string[];
    arrive_min: number;
    wait_min: number;
    tardiness_min: number;
    energy_kwh: number;
    with_travel_kwh: number;
    planned_finish_min: number;
  };
};
export type Side = {
  events: E[];
  replans: Audit[];
  scores: { seq: number; t: number; options: Option[] }[];
  timings: [number, number, number][];
};
export type Run = {
  version: string;
  sid: string;
  seed: number;
  mode: string;
  event: null | {
    event_id: string;
    start_min: number;
    duration_min: number;
    target_id: string;
    magnitude: number;
    event_type: string;
  };
  left: Side;
  right: Side;
  nodes: { node_id: string; grid_row: string; grid_col: string }[];
  edges: { from_node: string; to_node: string }[];
  chargers: { node_id: string; charger_id: string }[];
};
export const initial = {
  sid: "S006",
  seed: 42,
  kind: 1,
  at: 130,
  count: 5,
  mode: "dual",
  charger: 3,
};
