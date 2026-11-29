"use client";

import { Box, Siren, Video, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { APPROACHES, type Approach, type Signal } from "@/lib/types";
import Camera from "../Camera";
import { Card } from "../ui";
import { Junction3D, ViewSwitch, useViewChoice } from "./views";

const CAM_MODES = ["feed", "3d", "auto"] as const;

/** The four approach cameras as the backend's annotated video or as the 3D junction seen from each camera's
 *  position. Opens on 3D while every source is simulated (there is no real video then), else on the video. */
export default function CameraFeeds({ signal, linkUp, title, icon, minWidth = 260, extra }: {
  signal: Signal;
  linkUp: boolean;
  title: string;
  icon: LucideIcon;
  minWidth?: number;
  extra?: ReactNode;
}) {
  const [pref, setPref] = useViewChoice<(typeof CAM_MODES)[number]>("eq.view.cams", "auto", CAM_MODES);
  const allSim = APPROACHES.every((a) => signal.sources[a]?.kind === "sim");
  const mode = pref === "auto" ? (allSim ? "3d" : "feed") : pref;
  const tracked = APPROACHES.some((a) => signal.positions?.[a]);
  return (
    <Card
      title={title}
      icon={icon}
      sub={
        mode === "3d"
          ? tracked
            ? "3D render from each camera's position: live lamps, and every vehicle at the place and speed its source reports."
            : "3D render from each camera's position: live lamps; cars show the camera's count (no positions from this source)."
          : "Annotated feed from the backend; boxes are drawn by the detector and tracker."
      }
      actions={
        <div className="row">
          <ViewSwitch
            label="Camera view"
            value={mode}
            onChange={setPref}
            options={[
              { value: "feed", label: "Backend feed", icon: Video, title: "The backend's annotated MJPEG stream per approach" },
              { value: "3d", label: "3D", icon: Box, title: "The 3D junction seen from each approach camera's position" },
            ]}
          />
          {extra}
        </div>
      }
    >
      <div className="camgrid" style={{ gridTemplateColumns: `repeat(auto-fill, minmax(min(100%, ${minWidth}px), 1fr))` }}>
        {APPROACHES.map((a) => (mode === "3d" ? <Camera3D key={a} signal={signal} approach={a} /> : <Camera key={a} signal={signal} approach={a} linkUp={linkUp} />))}
      </div>
    </Card>
  );
}

/** One approach camera's viewpoint in the 3D junction (a render, not video). */
function Camera3D({ signal, approach }: { signal: Signal; approach: Approach }) {
  const lamp = signal.output?.flashing ? "red" : signal.lamps[approach];
  const amb = signal.ambulance[approach];
  const tracked = !!signal.positions?.[approach];
  return (
    <figure className={`cam${amb ? " cam-amb" : ""}`}>
      <Junction3D signal={signal} view={approach} className="three-cam" />
      <div className="cam-top">
        {amb && (
          <span className="cam-badge">
            <Siren size={11} aria-hidden="true" style={{ verticalAlign: -1 }} /> Emergency vehicle
          </span>
        )}
      </div>
      <figcaption>
        <span className={`chip chip-${lamp}`} aria-hidden="true" />
        <span className="cam-name">{approach}</span>
        <span className="cam-tag">{lamp}{signal.output?.flashing ? " (flashing)" : ""}</span>
        <span className="cam-tag">
          · 3D, {signal.vehicles[approach]} {tracked ? "tracked" : "counted"}
        </span>
      </figcaption>
    </figure>
  );
}
