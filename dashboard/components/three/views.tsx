/* eslint-disable @next/next/no-img-element */
"use client";

import { Box, Map as MapIcon, MonitorPlay } from "lucide-react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useEffect, useState } from "react";
import { CARLA_BRIDGE_URL, useCarla } from "@/lib/carla";
import type { Frame, Geometry } from "@/lib/sumo";
import NetworkCanvas from "../sumo/NetworkCanvas";

/* three.js is loaded only when a 3D view is shown, never on the server. */
const loading3d = () => <div className="three-host three-loading netcanvas" role="status">Loading 3D view…</div>;
export const Network3D = dynamic(() => import("./Network3D"), { ssr: false, loading: loading3d });
export const Junction3D = dynamic(() => import("./Junction3D"), {
  ssr: false,
  loading: () => <div className="three-host three-loading" role="status">Loading 3D view…</div>,
});

/** A view choice remembered per browser (falls back to the default when storage is unavailable). */
export function useViewChoice<T extends string>(key: string, initial: T, allowed: readonly T[]): [T, (v: T) => void] {
  const [v, setV] = useState<T>(initial);
  useEffect(() => {
    try {
      const s = localStorage.getItem(key) as T | null;
      if (s && allowed.includes(s)) setV(s);
    } catch {
      /* storage blocked: keep the default */
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  const set = (x: T) => {
    setV(x);
    try {
      localStorage.setItem(key, x);
    } catch {
      /* ignore */
    }
  };
  return [v, set];
}

/** Compact segmented switch for a card header. */
export function ViewSwitch<T extends string>({ label, value, options, onChange }: {
  label: string;
  value: T;
  options: { value: T; label: string; title?: string; icon?: typeof Box; disabled?: boolean }[];
  onChange: (v: T) => void;
}) {
  return (
    <div className="seg-btns viewswitch" role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o.value} type="button" title={o.title} aria-pressed={value === o.value} disabled={o.disabled} onClick={() => onChange(o.value)}>
          {o.icon && <o.icon size={13} aria-hidden="true" />}
          {o.label}
        </button>
      ))}
    </div>
  );
}

export type NetMode = "2d" | "3d" | "carla";
const NET_MODES = ["2d", "3d", "carla"] as const;

/** Which network view to show: the 2D canvas, the browser 3D view, or (while the run is mirrored in CARLA)
 *  CARLA's own render of the same run. Returns the mode and a switch to put in the card header. */
export function useNetMode(carla: boolean) {
  const [pref, setMode] = useViewChoice<NetMode>("eq.view.network", "3d", NET_MODES);
  const mode: NetMode = pref === "carla" && !carla ? "3d" : pref;
  const toggle = (
    <ViewSwitch
      label="Map view"
      value={mode}
      onChange={setMode}
      options={[
        { value: "2d", label: "2D", icon: MapIcon, title: "Top-down map" },
        { value: "3d", label: "3D", icon: Box, title: "3D view in the browser: SUMO geometry, vehicles and signals" },
        {
          value: "carla",
          label: "CARLA",
          icon: MonitorPlay,
          disabled: !carla,
          title: carla ? "CARLA's render of this run (the bridge's overview camera)" : "Available while a run is mirrored in CARLA (tick Mirror in CARLA 3D when starting)",
        },
      ]}
    />
  );
  return { mode, toggle };
}

export function NetworkView({ mode, geometry, frame, selected, onSelect, cameraRange }: {
  mode: NetMode;
  geometry: Geometry;
  frame: Frame | null;
  selected: string | null;
  onSelect: (id: string) => void;
  cameraRange: number;
}) {
  if (mode === "2d") return <NetworkCanvas geometry={geometry} frame={frame} selected={selected} onSelect={onSelect} cameraRange={cameraRange} />;
  if (mode === "carla") return <CarlaOverview />;
  return (
    <div className="netwrap">
      <Network3D geometry={geometry} frame={frame} selected={selected} onSelect={onSelect} />
      <p className="three-hint">Drag to orbit · right-drag to pan · scroll to zoom · click a junction to inspect it</p>
    </div>
  );
}

/** CARLA's overview camera of the mirrored run, straight from the bridge. */
export function CarlaOverview() {
  const [broken, setBroken] = useState(false);
  const [n, setN] = useState(0);
  const { bridgeUp, rendering } = useCarla(3000, { detector: false });
  const down = broken || bridgeUp === false || rendering === false;
  return (
    <div className="netwrap">
      {down ? (
        <div className="three-host netcanvas three-loading" role="status">
          <span>
            {rendering === false
              ? "CARLA has stopped rendering (its window was closed or it crashed). Start CARLA and the bridge again;"
              : "No picture from the CARLA bridge. Start it"}{" "}
            as described on the <Link href="/carla">3D View (CARLA)</Link> page.
          </span>
          <button type="button" className="btn sm" onClick={() => (setBroken(false), setN(n + 1))}>
            Retry
          </button>
        </div>
      ) : (
        <img key={n} className="netcanvas carla-stream" src={`${CARLA_BRIDGE_URL}/stream/overview.mjpg`} alt="CARLA render of the run: the same vehicles and signal states as SUMO" onError={() => setBroken(true)} />
      )}
    </div>
  );
}
