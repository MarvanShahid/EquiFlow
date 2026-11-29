"use client";

import { useEffect, useRef } from "react";
import * as THREE from "three";
import { APPROACHES, type Approach, type Signal } from "@/lib/types";
import { COLORS, Ribbons, aimSun, createStage, flashSiren, label, signalHead, v3, vehicleModel, type SignalHead, type Stage } from "./core";

/** The camera junction (a four-arm junction, left-hand traffic) in 3D, driven by the live snapshot: each
 *  approach's signal head shows its lamp (flashing red in fail-safe, emergency lamp when an ambulance is
 *  confirmed). Where the camera source reports where each vehicle is (the backend's simulated cameras), the
 *  vehicles drive along the approach at those positions and speeds. Otherwise (camera pipeline: counts only)
 *  each approach shows as many cars as its camera counts, lined up from the stop line, the queued ones first.
 *
 *  `view` "orbit" is the overview you can turn; an approach name renders that approach's camera viewpoint
 *  (above the stop line, looking up the approach). */
export default function Junction3D({ signal, view = "orbit", className }: { signal: Signal; view?: "orbit" | Approach; className?: string }) {
  const host = useRef<HTMLDivElement>(null);
  const world = useRef<ReturnType<typeof build> | null>(null);

  useEffect(() => {
    if (!host.current) return;
    const stage = createStage(host.current, { fixed: view !== "orbit", fov: view === "orbit" ? 45 : 62 });
    world.current = build(stage, view);
    return () => {
      world.current = null;
      stage.dispose();
    };
  }, [view]);

  useEffect(() => {
    world.current?.update(signal);
  }, [signal, view]);

  return (
    <div
      ref={host}
      className={`three-host ${className ?? ""}`}
      role="img"
      aria-label={view === "orbit" ? `3D view of junction ${signal.id}: signals and the vehicles counted on each approach` : `3D view from the ${view} approach camera position`}
    />
  );
}

const LANE = 3.5;
const HALF = 2 * LANE; // two lanes each way
const BOX = HALF + 1.5; // junction box half-size
const STOP = BOX + 4.5; // stop line, behind the zebra crossing
const ARM = 95;
const WALK = 3.2;
const SLOT = 6.6; // queued car spacing (4.5 m car + gap)
const MOVING = 12; // spacing of counted cars that are not queued
const PER_LANE = 11;
/** road length the simulated camera's view covers, from its far edge to the stop line */
const VIEW_M = 60;
/** STOP_LINE_S of the simulated camera: where its front vehicle's centre stops on red */
const SIM_STOP_S = 0.88;
const PALETTE = ["#e8e8e8", "#b9bec4", "#2b2f33", "#8a1c1c", "#1f4e8c", "#d0d4d8", "#55606b", "#f2f2f2", "#6b4b2a"];

/** unit vector from the centre towards where the approach's traffic comes from (SUMO x east, y north) */
const DIR: Record<Approach, [number, number]> = { North: [0, 1], East: [1, 0], South: [0, -1], West: [-1, 0] };

function build(stage: Stage, view: "orbit" | Approach) {
  const { scene, camera, controls } = stage;
  const o: [number, number] = [0, 0];
  scene.fog = new THREE.Fog(COLORS.sky, 140, 320);

  const ground = new THREE.Mesh(new THREE.PlaneGeometry(600, 600), new THREE.MeshStandardMaterial({ color: COLORS.ground, roughness: 1 }));
  ground.rotation.x = -Math.PI / 2;
  ground.position.y = -0.05;
  ground.receiveShadow = true;
  scene.add(ground);

  const road = new Ribbons(o, 0);
  const walk = new Ribbons(o, 0.15);
  const paint = new Ribbons(o, 0.02);
  const yellow = new Ribbons(o, 0.021);
  road.add([[0, -ARM], [0, ARM]], 2 * HALF);
  road.add([[-ARM, 0], [ARM, 0]], 2 * HALF);
  for (const a of APPROACHES) {
    const [dx, dy] = DIR[a];
    // arm polyline from the box edge outwards; its left side is the inbound (towards the centre) side's right
    const out: [number, number][] = [[dx * BOX, dy * BOX], [dx * ARM, dy * ARM]];
    const inLine: [number, number][] = [[dx * STOP, dy * STOP], [dx * ARM, dy * ARM]];
    // travelling outwards, left-hand traffic keeps left: outbound lanes are on the left, inbound on the right
    yellow.add(inLine, 0.15, 0.12);
    yellow.add(inLine, 0.15, -0.12);
    paint.addDashed(inLine, 0.13, LANE, 3, 5);
    paint.addDashed(inLine, 0.13, -LANE, 3, 5);
    paint.add(out, 0.15, HALF - 0.3);
    paint.add(out, 0.15, -HALF + 0.3);
    // stop line on the inbound half (to the right when looking outwards)
    paint.add([[dx * (STOP - 0.25), dy * (STOP - 0.25)], [dx * (STOP + 0.25), dy * (STOP + 0.25)]], HALF, -HALF / 2);
    // zebra crossing
    for (let s = -HALF + 0.6; s < HALF; s += 1.4) paint.add([[dx * (BOX + 0.6), dy * (BOX + 0.6)], [dx * (STOP - 0.9), dy * (STOP - 0.9)]], 0.7, s + 0.35);
    // sidewalks on both sides of the arm
    walk.add(out, WALK, HALF + WALK / 2);
    walk.add(out, WALK, -HALF - WALK / 2);
  }
  // corner pavements
  for (const [sx, sy] of [[1, 1], [1, -1], [-1, 1], [-1, -1]]) {
    walk.add([[sx * HALF, sy * (HALF + WALK / 2)], [sx * (HALF + WALK), sy * (HALF + WALK / 2)]], WALK);
  }
  scene.add(road.mesh(COLORS.asphalt), walk.mesh(COLORS.sidewalk), paint.mesh(COLORS.marking, { emissive: true }), yellow.mesh(COLORS.centre, { emissive: true }));

  // surroundings: low buildings and trees in the four corners (scenery only)
  const rnd = mulberry(7);
  const bmat = [0x8c8577, 0x9c9488, 0x7a7f86, 0xa89f8f, 0x6f6a63].map((c) => new THREE.MeshStandardMaterial({ color: c, roughness: 0.85 }));
  const roof = new THREE.MeshStandardMaterial({ color: 0x4a4440, roughness: 0.9 });
  for (const [sx, sy] of [[1, 1], [1, -1], [-1, 1], [-1, -1]]) {
    for (let i = 0; i < 5; i++) {
      for (const along of [0, 1]) {
        const w = 9 + rnd() * 7;
        const d = 8 + rnd() * 6;
        const h = 5 + rnd() * 9;
        const t = HALF + WALK + 4 + i * 17 + rnd() * 3;
        const s = HALF + WALK + 3 + d / 2;
        const [x, y] = along ? [sx * t, sy * s] : [sx * s, sy * t];
        if (i === 0 && along) continue;
        const b = new THREE.Mesh(new THREE.BoxGeometry(along ? w : d, h, along ? d : w), bmat[Math.floor(rnd() * bmat.length)]);
        b.position.copy(v3(x, y, h / 2));
        b.castShadow = b.receiveShadow = true;
        scene.add(b);
        const r = new THREE.Mesh(new THREE.BoxGeometry((along ? w : d) + 0.4, 0.4, (along ? d : w) + 0.4), roof);
        r.position.copy(v3(x, y, h + 0.2));
        scene.add(r);
      }
    }
    for (let i = 0; i < 6; i++) {
      const t = HALF + WALK + 6 + i * 14;
      for (const along of [0, 1]) {
        const s = HALF + WALK - 0.8;
        const [x, y] = along ? [sx * t, sy * s] : [sx * s, sy * t];
        scene.add(tree(x, y, 0.85 + rnd() * 0.4));
      }
    }
  }

  // signal heads: on the kerb at the driver's left, just before the stop line, facing the traffic
  const heads = {} as Record<Approach, SignalHead>;
  const tags = {} as Record<Approach, HTMLElement>;
  for (const a of APPROACHES) {
    const [dx, dy] = DIR[a];
    // inbound travel is -DIR; the driver's left is (-uy, ux) with u = -DIR -> (dy, -dx)
    const [lx, ly] = [dy, -dx];
    const h = signalHead(-2.2, 5.2); // facing DIR, local -x is the driver's right: the arm reaches over the road
    h.group.position.copy(v3(dx * (STOP + 0.8) + lx * (HALF + 0.8), dy * (STOP + 0.8) + ly * (HALF + 0.8), 0.15));
    // face the incoming traffic (direction DIR)
    h.group.rotation.y = -Math.atan2(dx, dy);
    h.set("red");
    scene.add(h.group);
    heads[a] = h;
    if (view === "orbit") {
      const t = label(a, "three-tag");
      t.position.copy(v3(dx * (ARM * 0.55) + lx * (HALF / 2), dy * (ARM * 0.55) + ly * (HALF / 2), 7));
      scene.add(t);
      tags[a] = t.element;
    }
  }

  // cameras
  if (view === "orbit") {
    // above the South arm, so the arm (not a corner building) is between the camera and the junction;
    // further back on tall, narrow views so all four arms stay in frame
    const k = Math.max(1, 1 / Math.max(0.35, camera.aspect)) ** 0.8;
    camera.position.set(14 * k, 58 * k, 82 * k);
    controls!.target.set(0, 0, 0);
    controls!.maxDistance = 320;
    controls!.minDistance = 10;
  } else {
    const [dx, dy] = DIR[view];
    camera.position.copy(v3(dx * (BOX + 1), dy * (BOX + 1), 6.5));
    camera.lookAt(v3(dx * 48, dy * 48, 0));
  }
  aimSun(scene, new THREE.Vector3(0, 0, 0), 110);

  // Vehicles. With positions (the simulated cameras report each vehicle's place and speed along the approach)
  // every vehicle drives at its own position, moved on between snapshots at its reported speed. Without them
  // (camera pipeline) each approach shows its counted vehicles lined up from the stop line.
  const fleets = {} as Record<Approach, { key: string; group: THREE.Group }>;
  type Mover = { g: THREE.Group; a: Approach; s: number; v: number; lane: number; t0: number; corr: number; amb: boolean };
  const movers = new Map<string, Mover>();
  let latest: Signal | null = null;
  const place = (m: Mover, now: number) => {
    const dt = (now - m.t0) / 1000;
    const s = m.s + m.v * dt + m.corr * Math.exp(-dt * 6); // ease out the small jump at each new snapshot
    const [dx, dy] = DIR[m.a];
    // the simulated camera stops the front vehicle with its centre at SIM_STOP_S (backend/app/vision/sim.py),
    // which puts it about 0.5 m behind the stop line here
    const along = STOP + 2.8 + (SIM_STOP_S - s) * VIEW_M;
    // to the driver's left: lane 0 is the kerb lane, 1 the inner one; an ambulance (0.5) drives between them
    const side = -LANE * (1.5 - m.lane);
    const [rx, ry] = [-dy, dx];
    // past the stop line `along` goes through zero (the centre) and negative: the vehicle carries straight on,
    // keeping its side of the road, so it leaves on the outbound lanes of the opposite arm
    m.g.position.copy(v3(dx * along + rx * side, dy * along + ry * side, 0));
    m.g.visible = s > -0.08 && along > -ARM + 2;
  };
  stage.onFrame.add((now) => {
    const s = latest;
    if (!s) return;
    const flashing = !!s.output?.flashing;
    for (const a of APPROACHES) heads[a].set(s.lamps[a] ?? "red", { flashing, emg: !!s.ambulance[a], now });
    for (const a of APPROACHES) fleets[a]?.group.children.forEach((c) => flashSiren(c, now));
    for (const m of movers.values()) {
      place(m, now);
      if (m.amb) flashSiren(m.g, now);
    }
  });

  return {
    update(s: Signal) {
      latest = s;
      const now = performance.now();
      const seen = new Set<string>();
      for (const a of APPROACHES) {
        const pos = s.positions?.[a];
        const n = Math.max(0, Math.round(s.vehicles[a] ?? 0));
        const qRaw = s.queues?.[a];
        const amb = !!s.ambulance[a];
        if (pos) {
          if (fleets[a]) {
            scene.remove(fleets[a].group);
            delete (fleets as Partial<typeof fleets>)[a];
          }
          const [dx, dy] = DIR[a];
          const heading = (Math.atan2(-dx, -dy) * 180) / Math.PI;
          for (const p of pos) {
            const key = `${a}|${p.type}|${p.id}`;
            seen.add(key);
            let m = movers.get(key);
            if (!m) {
              const g = vehicleModel(p.type === "ambulance" ? "ambulance" : "car", p.type === "ambulance" ? undefined : p.color);
              g.rotation.y = (-heading * Math.PI) / 180;
              scene.add(g);
              m = { g, a, s: p.s, v: p.v, lane: p.lane, t0: now, corr: 0, amb: p.type === "ambulance" };
              movers.set(key, m);
            } else {
              const dt = (now - m.t0) / 1000;
              const shown = m.s + m.v * dt + m.corr * Math.exp(-dt * 6);
              m.corr = Math.abs(shown - p.s) < 0.05 ? shown - p.s : 0;
              m.s = p.s;
              m.v = p.v;
              m.lane = p.lane;
              m.t0 = now;
            }
            place(m, now);
          }
        } else {
          const q = qRaw === null || qRaw === undefined ? n : Math.min(n, qRaw);
          const key = `${n}|${q}|${amb}`;
          if (fleets[a]?.key !== key) {
            if (fleets[a]) scene.remove(fleets[a].group);
            fleets[a] = { key, group: fleet(a, n, q, amb) };
            scene.add(fleets[a].group);
          }
        }
        const el = tags[a];
        if (el) {
          const lamp = s.output?.flashing ? "flashing red" : s.lamps[a];
          const shown = Math.min(n, 2 * PER_LANE);
          el.textContent = pos
            ? `${a} · ${lamp} · ${n} tracked`
            : `${a} · ${lamp} · ${n} counted${qRaw !== null && qRaw !== undefined ? `, ${qRaw} queued` : ""}${shown < n ? ` (${shown} drawn)` : ""}`;
          el.className = `three-label three-tag${amb ? " is-emg" : s.lamps[a] === "green" && !s.output?.flashing ? " is-go" : ""}`;
        }
      }
      for (const [k, m] of movers) {
        if (!seen.has(k)) {
          scene.remove(m.g);
          movers.delete(k);
        }
      }
    },
  };
}

/** `n` cars on the inbound lanes of approach `a`, the `q` queued ones nose to tail from the stop line, the
 *  rest spaced further back; an ambulance first when one is confirmed on the approach. */
function fleet(a: Approach, n: number, q: number, amb: boolean) {
  const g = new THREE.Group();
  const [dx, dy] = DIR[a];
  const [rx, ry] = [-dy, dx]; // the driver's right (inbound travel is -DIR)
  const heading = (Math.atan2(-dx, -dy) * 180) / Math.PI; // direction of travel, clockwise from north
  const lanes = [LANE * 1.5, LANE * 0.5]; // kerb lane first: lateral offset to the driver's left
  const dist = [STOP + 0.8, STOP + 0.8];
  for (let k = 0; k < Math.min(n, 2 * PER_LANE); k++) {
    const lane = amb && k === 0 ? 1 : k % 2;
    const isAmb = amb && k === 0;
    const len = isAmb ? 5.8 : 4.5;
    const queued = k < q;
    if (k >= q && k - 2 < q) dist[lane] += MOVING - SLOT;
    const along = dist[lane] + len / 2;
    dist[lane] += queued ? SLOT : MOVING;
    const side = -lanes[lane]; // to the driver's left = negative "right"
    const x = dx * along + rx * side;
    const y = dy * along + ry * side;
    const m = vehicleModel(isAmb ? "ambulance" : "car", isAmb ? undefined : PALETTE[(k * 7 + a.length) % PALETTE.length]);
    m.position.copy(v3(x, y, 0));
    m.rotation.y = (-heading * Math.PI) / 180;
    g.add(m);
  }
  return g;
}

function tree(x: number, y: number, s: number) {
  const t = new THREE.Group();
  const trunk = new THREE.Mesh(new THREE.CylinderGeometry(0.14 * s, 0.2 * s, 2.4 * s, 8), new THREE.MeshStandardMaterial({ color: 0x5a4632, roughness: 1 }));
  trunk.position.y = 1.2 * s;
  const crown = new THREE.Mesh(new THREE.IcosahedronGeometry(1.7 * s, 1), new THREE.MeshStandardMaterial({ color: 0x3f6b3a, roughness: 0.95, flatShading: true }));
  crown.position.y = 3.3 * s;
  trunk.castShadow = crown.castShadow = true;
  t.add(trunk, crown);
  t.position.copy(v3(x, y, 0.15));
  return t;
}

function mulberry(seed: number) {
  return () => {
    seed |= 0;
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
