"use client";

/* Optional CARLA 3D co-simulation (cosim/README.md). Two local services, neither behind the backend:
   - the bridge (cosim/bridge.py, WSL): camera frames, the 3D overview stream, camera list
   - the detector (cosim/detect.py, Windows GPU): the vision pipeline's annotated feeds and its scores against
     SUMO's ground truth
   127.0.0.1, not localhost: on Windows "localhost" tries IPv6 first and stalls about 2 s per request. */

import { useEffect, useState } from "react";

export const CARLA_BRIDGE_URL = (process.env.NEXT_PUBLIC_CARLA_BRIDGE_URL ?? "http://127.0.0.1:8814").replace(/\/$/, "");
export const CARLA_DETECT_URL = (process.env.NEXT_PUBLIC_CARLA_DETECT_URL ?? "http://127.0.0.1:8815").replace(/\/$/, "");

export interface CarlaCamera {
  name: string;
  width: number;
  height: number;
  fov: number;
  location: [number, number, number];
  yaw: number;
}

export interface DetectScore {
  frames: number;
  true_positives: number;
  false_positives: number;
  missed: number;
  precision: number | null;
  recall: number | null;
  mean_iou: number | null;
  class_accuracy: number | null;
  ambulance_frames: number;
  ambulance_confirmed_frames: number;
  false_ambulance_frames: number;
  ambulance_mean_p: number | null;
  recall_small: number | null;
  recall_medium: number | null;
  recall_large: number | null;
  ms_per_frame: number | null;
  frames_skipped: number;
}

export interface DetectLatest {
  frame?: number;
  sim_time?: number;
  visible?: number;
  detections?: { id: number; cls: string; p: number; state: "ambulance" | "votes" | "vehicle"; box: number[] }[];
  missed?: string[];
}

export interface DetectStats {
  cameras: Record<string, { score: DetectScore; latest: DetectLatest }>;
  overall: DetectScore;
  iou_threshold: number;
  /** classifier run name, e.g. cls_v6_carla */
  classifier?: string;
  /** --drive-signals: confirmed ambulances sent to the backend */
  signals?: { enabled: boolean; sent: number; failed: number; last_error: string | null };
}

async function getJson<T>(url: string): Promise<T> {
  const r = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(4000) });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return (await r.json()) as T;
}

/** CARLA keeps rendering the overview camera between runs, so an overview older than this means the CARLA server
 *  stopped (window closed or crashed) while the bridge's web server is still up. */
const STALE_S = 6;

/** Polls the bridge (camera list and whether CARLA is still rendering) and, unless `detector` is false, the
 *  detector's statistics, while the component that uses it is mounted. */
export function useCarla(intervalMs = 2000, { detector = true }: { detector?: boolean } = {}) {
  const [cameras, setCameras] = useState<CarlaCamera[] | null>(null);
  const [bridgeUp, setBridgeUp] = useState<boolean | null>(null);
  const [rendering, setRendering] = useState<boolean | null>(null);
  const [stats, setStats] = useState<DetectStats | null>(null);
  const [detectorUp, setDetectorUp] = useState<boolean | null>(null);

  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      if (document.visibilityState !== "hidden") {
        await getJson<CarlaCamera[]>(`${CARLA_BRIDGE_URL}/cameras`)
          .then((c) => alive && (setCameras(c), setBridgeUp(true)))
          .catch(() => alive && (setBridgeUp(false), setCameras(null), setRendering(null)));
        await getJson<{ overview_age_s: number | null }>(`${CARLA_BRIDGE_URL}/status`)
          .then((st) => alive && setRendering(st.overview_age_s !== null && st.overview_age_s < STALE_S))
          .catch(() => alive && setRendering(null)); // an older bridge without /status: unknown
        if (detector)
          await getJson<DetectStats>(`${CARLA_DETECT_URL}/stats`)
            .then((s) => alive && (setStats(s), setDetectorUp(true)))
            .catch(() => alive && (setDetectorUp(false), setStats(null)));
      }
      if (alive) timer = setTimeout(tick, intervalMs);
    };
    tick();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [intervalMs, detector]);

  return { cameras, bridgeUp, rendering, stats, detectorUp };
}
