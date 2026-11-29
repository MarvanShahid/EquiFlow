"use client";

/* eslint-disable @next/next/no-img-element */
import { Box, Cctv, Gauge, Network, ScanSearch, Server, Siren, Target } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { CARLA_BRIDGE_URL, CARLA_DETECT_URL, useCarla, type DetectScore } from "@/lib/carla";
import { useLive } from "@/lib/live";
import { Badge, Banner, Card, Empty, Kpi, PageHeader } from "../ui";

const pct = (v: number | null | undefined) => (v === null || v === undefined ? "–" : `${Math.round(v * 100)}%`);
const num = (v: number | null | undefined, d = 2) => (v === null || v === undefined ? "–" : v.toFixed(d));

/** An MJPEG stream that shows a clear placeholder instead of a broken image when the source is not there. */
function Stream({ src, alt, offline }: { src: string; alt: string; offline: string }) {
  const [failed, setFailed] = useState(false);
  const [key, setKey] = useState(0);
  if (failed)
    return (
      <div className="cam-empty" role="status">
        <span>{offline}</span>
        <button type="button" className="btn sm" onClick={() => (setFailed(false), setKey((k) => k + 1))}>
          Retry
        </button>
      </div>
    );
  return <img key={key} src={src} alt={alt} onError={() => setFailed(true)} />;
}

export default function Carla() {
  const { cameras, bridgeUp, rendering, stats, detectorUp } = useCarla();
  const status = useLive((s) => s.sumo.status);
  const frame = useLive((s) => s.sumo.frame);
  const run = status?.run;
  const carlaRun = !!run?.carla && ["starting", "running", "paused"].includes(status?.state ?? "");
  const waiting = carlaRun && !frame;
  const o = stats?.overall;
  const names = cameras?.map((c) => c.name).sort() ?? [];

  return (
    <div className="page">
      <PageHeader
        title="3D view (CARLA)"
        description="The running SUMO simulation mirrored in CARLA, step for step: the same vehicles and the signal states your controller commands, on a 3D model of the same junction. Four approach cameras feed EquiFlow's own vision pipeline (YOLO + ByteTrack + ambulance classifier), scored against SUMO's ground truth."
      />

      <section className="grid g-kpi" aria-label="Co-simulation status">
        <Kpi
          label="SUMO run"
          icon={Network}
          tone={carlaRun ? (waiting ? "warn" : "ok") : "neutral"}
          value={carlaRun ? (waiting ? "Waiting for bridge" : "Mirrored in 3D") : run ? "Not mirrored" : "Not running"}
          meta={run ? `${run.title} · ${run.scenario} · ${run.speed}× speed` : "Start one on the Simulation page"}
        />
        <Kpi
          label="CARLA bridge"
          icon={Box}
          tone={bridgeUp ? "ok" : bridgeUp === false ? "crit" : "neutral"}
          value={bridgeUp ? `${names.length} cameras` : bridgeUp === false ? "Offline" : "Checking"}
          meta={<span className="mono">{CARLA_BRIDGE_URL}</span>}
        />
        <Kpi
          label="Vision pipeline"
          icon={ScanSearch}
          tone={detectorUp ? "ok" : detectorUp === false ? "warn" : "neutral"}
          value={detectorUp ? `${o?.frames ?? 0} frames` : detectorUp === false ? "Not running" : "Checking"}
          meta={detectorUp ? `${num(o?.ms_per_frame, 0)} ms/frame · ${o?.frames_skipped ?? 0} skipped` : <span className="mono">{CARLA_DETECT_URL}</span>}
        />
        <Kpi
          label="Detection vs ground truth"
          icon={Target}
          tone={detectorUp && o?.recall != null ? "info" : "neutral"}
          value={detectorUp && o?.precision != null ? `P ${pct(o.precision)} · R ${pct(o.recall)}` : "–"}
          na={detectorUp ? null : "No scores yet"}
          meta={detectorUp ? `IoU ≥ ${stats?.iou_threshold ?? 0.5}, mean IoU ${num(o?.mean_iou)}` : undefined}
        />
      </section>

      {waiting && (
        <Banner tone="warn" title="This run waits for the CARLA bridge">
          SUMO advances only when the bridge has joined as the second TraCI client. Start it in WSL:{" "}
          <code>~/carla-venv/bin/python cosim/bridge.py --network {run?.network}</code>
        </Banner>
      )}

      {bridgeUp && rendering === false && (
        <Banner tone="crit" title="CARLA has stopped rendering">
          The bridge is still up, but the CARLA server sends no pictures: its window was closed or it crashed. Start CARLA
          again (<code>C:\CARLA_0.9.16\CarlaUE4.exe -quality-level=Low</code>), then restart the bridge in WSL (
          <code>~/carla-venv/bin/python cosim/bridge.py --network cross_signal</code>) and start a run with &ldquo;Mirror in
          CARLA 3D&rdquo;. A bridge that sees CARLA go away now exits by itself at the end of the run.
        </Banner>
      )}

      {bridgeUp === false ? (
        <Card title="Not running" icon={Box}>
          <Empty icon={Box} title="The CARLA bridge is not running">
            CARLA is optional; every other page works without it. To see this run in 3D: start CARLA on Windows
            (<code>C:\CARLA_0.9.16\CarlaUE4.exe -quality-level=Low</code>), start a simulation with &ldquo;Mirror in CARLA 3D&rdquo; on the{" "}
            <Link href="/simulation">Simulation</Link> page, then run the bridge in WSL (
            <code>~/carla-venv/bin/python cosim/bridge.py --network cross_signal</code>) and, for detections, the vision pipeline on
            Windows (<code>python cosim/detect.py</code>). Details: <code>cosim/README.md</code>.
          </Empty>
        </Card>
      ) : (
        <>
          <Card
            title="Junction in 3D"
            icon={Box}
            sub="CARLA's render of the junction built from the SUMO network. Vehicles and signal lamps are SUMO's, at every step."
          >
            <figure className="cam" style={{ maxWidth: 1100, margin: "0 auto" }}>
              <Stream src={`${CARLA_BRIDGE_URL}/stream/overview.mjpg`} alt="3D view of the junction from above the south arm" offline="No 3D view from the bridge" />
              <figcaption>
                <span className="cam-name">Overview</span>
                <span className="cam-tag">above the south arm, looking north</span>
              </figcaption>
            </figure>
          </Card>

          <Card
            title="Approach cameras"
            icon={Cctv}
            sub={
              detectorUp
                ? "Annotated by the vision pipeline: detector class, ByteTrack id and p(ambulance) on every box; red = confirmed ambulance; magenta outline = a visible vehicle the pipeline missed."
                : "Raw camera frames. Start cosim/detect.py for detections."
            }
          >
            {names.length === 0 ? (
              <Empty compact icon={Cctv} title="No cameras yet" />
            ) : (
              <div className="camgrid" style={{ gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 460px), 1fr))" }}>
                {names.map((n) => {
                  const c = stats?.cameras[n];
                  const amb = c?.latest.detections?.some((d) => d.state === "ambulance");
                  return (
                    <figure key={n} className={`cam${amb ? " cam-amb" : ""}`}>
                      <Stream
                        src={detectorUp ? `${CARLA_DETECT_URL}/annotated/${n}.mjpg` : `${CARLA_BRIDGE_URL}/stream/${n}.mjpg`}
                        alt={`${n} approach camera${detectorUp ? ", annotated by the vision pipeline" : ""}`}
                        offline="No frames from this camera"
                      />
                      {amb && (
                        <div className="cam-top">
                          <span className="cam-badge">
                            <Siren size={11} aria-hidden="true" style={{ verticalAlign: -1 }} /> Ambulance confirmed
                          </span>
                        </div>
                      )}
                      <figcaption>
                        <span className="cam-name">{n}</span>
                        {c ? (
                          <>
                            <span className="cam-tag">
                              {c.latest.detections?.length ?? 0} detected · {c.latest.visible ?? 0} visible
                            </span>
                            <span className="cam-fps">
                              P {pct(c.score.precision)} · R {pct(c.score.recall)}
                            </span>
                          </>
                        ) : (
                          <span className="cam-tag">raw</span>
                        )}
                      </figcaption>
                    </figure>
                  );
                })}
              </div>
            )}
          </Card>

          <Card
            title="Detection quality against SUMO's ground truth"
            icon={Gauge}
            flush
            sub="Every processed frame is scored: a pipeline box matches a vehicle's true box (the pixels it really occupies, from CARLA's instance segmentation) at IoU ≥ 0.5. Visible = at least half of the vehicle shows."
          >
            {!detectorUp || !stats ? (
              <Empty compact icon={ScanSearch} title="No scores">
                Run <code>python cosim/detect.py</code> on the machine with the GPU.
              </Empty>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <caption className="sr-only">Detection quality per camera</caption>
                  <thead>
                    <tr>
                      <th scope="col">Camera</th>
                      <th scope="col" className="r">Frames</th>
                      <th scope="col" className="r">Precision</th>
                      <th scope="col" className="r">Recall</th>
                      <th scope="col" className="r">Recall small / med / large</th>
                      <th scope="col" className="r">Mean IoU</th>
                      <th scope="col" className="r">Class accuracy</th>
                      <th scope="col" className="r">Ambulance confirmed / seen</th>
                      <th scope="col" className="r">p(amb) on ambulances</th>
                      <th scope="col" className="r">ms / frame</th>
                    </tr>
                  </thead>
                  <tbody>
                    {([...Object.entries(stats.cameras).sort(), ["All cameras", { score: stats.overall }]] as [string, { score: DetectScore }][]).map(
                      ([n, { score: s }]) => (
                        <tr key={n} style={n === "All cameras" ? { fontWeight: 600 } : undefined}>
                          <th scope="row">{n}</th>
                          <td className="r">{s.frames.toLocaleString()}</td>
                          <td className="r">{pct(s.precision)}</td>
                          <td className="r">{pct(s.recall)}</td>
                          <td className="r">
                            {pct(s.recall_small)} / {pct(s.recall_medium)} / {pct(s.recall_large)}
                          </td>
                          <td className="r">{num(s.mean_iou)}</td>
                          <td className="r">{pct(s.class_accuracy)}</td>
                          <td className="r">
                            {s.ambulance_confirmed_frames} / {s.ambulance_frames}
                            {s.false_ambulance_frames > 0 && <Badge tone="warn" icon={false}>{s.false_ambulance_frames} false</Badge>}
                          </td>
                          <td className="r">{num(s.ambulance_mean_p)}</td>
                          <td className="r">{num(s.ms_per_frame, 0)}</td>
                        </tr>
                      ),
                    )}
                  </tbody>
                </table>
              </div>
            )}
            <p className="chart-note" style={{ padding: "8px 16px 14px" }}>
              The tracker needs frames close together: run the simulation slower with more camera frames (bridge{" "}
              <code>--camera-fps 10</code>, speed 0.5×) for higher recall. The ambulance classifier was trained on Pakistani ambulances;
              CARLA only has a North American one, so a low p(ambulance) here is a domain gap, not a fault. These services run locally and
              are not behind the backend&apos;s sign-in.
            </p>
          </Card>
        </>
      )}
      <p className="chart-note">
        <Server size={12} aria-hidden="true" style={{ verticalAlign: -2 }} /> Bridge {CARLA_BRIDGE_URL} · vision pipeline {CARLA_DETECT_URL}
      </p>
    </div>
  );
}
