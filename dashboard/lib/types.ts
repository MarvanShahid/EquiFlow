export type Approach = "North" | "East" | "South" | "West";
export const APPROACHES: Approach[] = ["North", "East", "South", "West"];
export type LampColor = "red" | "yellow" | "green";
export type Mode = "NORMAL" | "PREEMPT" | "RECOVERY";

export interface SourceInfo {
  kind: string;
  ok: boolean;
  error: string | null;
  fps: number;
}

export interface Signal {
  id: string;
  name: string;
  lat: number | null;
  lng: number | null;
  controller: string;
  mode: Mode;
  stage: "GREEN" | "YELLOW" | "ALL_RED";
  current: Approach | null;
  active_preempt: Approach | null;
  stage_elapsed_s: number;
  stage_remaining_s: number | null;
  lamps: Record<Approach, LampColor>;
  ambulance: Record<Approach, boolean>;
  vehicles: Record<Approach, number>;
  waiting_s: Record<Approach, number>;
  recovery_plan: Approach[];
  detections_total: number;
  stats: {
    preemptions: number;
    total_preempt_s: number;
    latency_last_s: number | null;
    latency_avg_s: number | null;
    latency_max_s: number | null;
  };
  sources: Record<Approach, SourceInfo>;
  queues?: Record<Approach, number | null>;
  lanes?: Record<Approach, Record<string, LaneQueue> | null>;
  /** simulated sources only: where each vehicle is along the approach (s 0 = far end of the view, 1 = stop line) */
  positions?: Record<Approach, VehPos[] | null>;
  output?: SignalOutput;
}

export interface VehPos {
  id: number;
  s: number;
  lane: number;
  /** s per second */
  v: number;
  type: "car" | "ambulance";
  confirmed: boolean;
  color: string;
  /** past the camera's view: driving on through the junction and up the far arm (not in the counts) */
  exiting?: boolean;
}

/** Calibrated lane-level queue (backend/app/vision/lanes.py). queue_m is null without a ground calibration. */
export interface LaneQueue {
  vehicles: number;
  queued: number;
  queue_m: number | null;
}

/** Signal output behind the conflict monitor (backend/app/signals/). */
export interface SignalOutput {
  /** driver name plus driver-specific fields; the simulated controller adds latency_s, writes, stuck, link_down */
  driver: { driver: string; latency_s?: number; flashing?: boolean; writes?: number; stuck?: Record<string, string>; link_down?: boolean; [k: string]: unknown };
  flashing: boolean;
  fault: { kind: string; detail: string } | null;
  faults_total: number;
  commands: number;
  resets: number;
}

export interface Metrics {
  uptime_s: number;
  mode: "live" | "sim";
  mode_reason: string;
  controller: string;
  intersections?: number;
  ambulance_detections: number;
  preemptions: number;
  active_preemptions: number;
  preempt_latency_avg_s: number | null;
  preempt_latency_last_s: number | null;
  preempt_latency_max_s: number | null;
  total_vehicles: number;
  max_wait_s: number;
}

export interface AmbulanceRec {
  id: string;
  intersection_id: string;
  approach: Approach;
  track_id: number;
  confidence: number;
  first_seen: number;
  last_seen: number;
  cx: number;
  cy: number;
  status: "active" | "cleared";
}

export interface Snapshot {
  ts: number;
  mode: "live" | "sim";
  intersections: Signal[];
  ambulances: AmbulanceRec[];
  metrics: Metrics;
}

export interface EquiEvent {
  id: number;
  ts: number;
  type: string;
  intersection_id?: string;
  approach?: Approach;
  [key: string]: unknown;
}
