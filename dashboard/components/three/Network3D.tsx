"use client";

import { useEffect, useRef } from "react";
import * as THREE from "three";
import { VSIZE, VTYPES, type Frame, type Geometry, type VType } from "@/lib/sumo";
import { COLORS, LAMP_HEX, Ribbons, aimSun, createStage, flashSiren, label, polygon, signalHead, v3, vehicleModel, type Lamp, type SignalHead, type Stage } from "./core";

type P2 = [number, number];
const MODE_CLASS: Record<string, string> = { NORMAL: "", PREEMPT: "is-emg", RECOVERY: "is-warn" };

/** The SUMO network in 3D: roads, lane lines, stop lines and signal heads from the run's geometry, and every
 *  vehicle of every SUMO frame at its SUMO pose (moved smoothly between frames). Drag to orbit, right-drag to
 *  pan, scroll to zoom, click a junction to inspect it. */
export default function Network3D({
  geometry,
  frame,
  selected,
  onSelect,
}: {
  geometry: Geometry;
  frame: Frame | null;
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const world = useRef<ReturnType<typeof build> | null>(null);
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;

  // the scene is rebuilt for each network (run)
  useEffect(() => {
    if (!host.current) return;
    const stage = createStage(host.current);
    const w = build(stage, geometry, (id) => onSelectRef.current(id));
    world.current = w;
    return () => {
      world.current = null;
      stage.dispose();
    };
  }, [geometry]);

  useEffect(() => {
    if (frame && frame.run_id === geometry.run_id) world.current?.update(frame);
  }, [frame, geometry.run_id]);

  useEffect(() => {
    world.current?.select(selected);
  }, [selected, geometry]);

  return <div ref={host} className="three-host netcanvas" role="img" aria-label="3D view of the SUMO network with live vehicles and signals" />;
}

function build(stage: Stage, geo: Geometry, onPick: (id: string) => void) {
  const { scene, camera, controls, renderer } = stage;
  const [x0, y0, x1, y1] = geo.boundary;
  const origin: P2 = [(x0 + x1) / 2, (y0 + y1) / 2];
  const span = Math.max(80, x1 - x0, y1 - y0);

  // ground
  const ground = new THREE.Mesh(new THREE.PlaneGeometry(span * 12, span * 12), new THREE.MeshStandardMaterial({ color: COLORS.ground, roughness: 1 }));
  ground.rotation.x = -Math.PI / 2;
  ground.position.y = -0.05;
  ground.receiveShadow = true;
  scene.add(ground);
  scene.fog = new THREE.Fog(COLORS.sky, span * 1.5, span * 3.5);

  // roads: every lane at its width, junction areas, sidewalks on the kerb side
  const road = new Ribbons(origin, 0);
  const inner = new Ribbons(origin, 0.005);
  const walk = new Ribbons(origin, 0.15);
  const lines = new Ribbons(origin, 0.02);
  const centre = new Ribbons(origin, 0.021);
  for (const l of geo.lanes) (l.internal ? inner : road).add(l.shape, l.width + 0.05);

  const byEdge = new Map<string, Geometry["lanes"]>();
  for (const l of geo.lanes) {
    if (l.internal) continue;
    const arr = byEdge.get(l.edge) ?? [];
    arr.push(l);
    byEdge.set(l.edge, arr);
  }
  const laneIndex = (id: string) => Number(id.slice(id.lastIndexOf("_") + 1)) || 0;
  /** +1 when the kerb is to the left of the direction of travel (left-hand networks), per edge */
  const kerbSide = new Map<string, number>();
  for (const [edge, lanes] of byEdge) {
    lanes.sort((a, b) => laneIndex(a.id) - laneIndex(b.id));
    const l0 = lanes[0];
    // which side of lane 0 lane 1 lies on decides where the kerb (lane 0's far side) is
    let side = 1; // EquiFlow's networks are left-hand: lane 0 is the kerb lane, to the driver's left
    if (lanes.length > 1) {
      const [a, b] = [l0.shape[0], l0.shape[1]];
      const p = lanes[1].shape[0];
      const cross = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]);
      side = cross > 0 ? -1 : 1;
    }
    kerbSide.set(edge, side);
    lanes.forEach((l, i) => {
      // boundary towards the kerb: solid line at the kerb, dashed between lanes
      const toKerb = (side * l.width) / 2;
      if (i === 0) {
        lines.add(l.shape, 0.15, toKerb - side * 0.25);
        walk.add(l.shape, 2.6, toKerb + side * 1.3);
      } else lines.addDashed(l.shape, 0.13, toKerb, 3, 5);
      if (i === lanes.length - 1) centre.add(l.shape, 0.14, -toKerb - side * 0.1);
    });
  }
  scene.add(road.mesh(COLORS.asphalt), inner.mesh(COLORS.junction), walk.mesh(COLORS.sidewalk), lines.mesh(COLORS.marking, { emissive: true }), centre.mesh(COLORS.centre, { emissive: true }));
  for (const j of geo.junctions) if (j.shape.length >= 3 && j.type !== "dead_end") scene.add(polygon(j.shape, origin, 0.004, COLORS.junction));

  // signal heads: one per approach, on the kerb at the stop line, facing the traffic
  const heads = new Map<string, { head: SignalHead; tls: string; approach: string; bar: THREE.MeshBasicMaterial }[]>();
  const pickables: THREE.Mesh[] = [];
  const rings = new Map<string, THREE.Mesh>();
  const tags = new Map<string, HTMLElement>();
  const laneById = new Map(geo.lanes.map((l) => [l.id, l]));
  for (const t of geo.tls) {
    const list: { head: SignalHead; tls: string; approach: string; bar: THREE.MeshBasicMaterial }[] = [];
    for (const a of t.approaches) {
      const lanes = a.lanes.map((id) => laneById.get(id)).filter(Boolean) as Geometry["lanes"];
      const side = kerbSide.get(a.edge) ?? 1;
      const kerbLane = lanes.sort((p, q) => laneIndex(p.id) - laneIndex(q.id))[0];
      // stop line across the approach's lanes, coloured by its signal so the state reads from far away
      const stop = new Ribbons(origin, 0.03);
      for (const l of lanes) {
        const n = l.shape.length;
        const e = l.shape[n - 1];
        const pr = l.shape[n - 2];
        const d = Math.hypot(e[0] - pr[0], e[1] - pr[1]) || 1;
        const [ex, ey] = [(e[0] - pr[0]) / d, (e[1] - pr[1]) / d];
        stop.add([[e[0] - ex * 0.9, e[1] - ey * 0.9], [e[0] - ex * 0.1, e[1] - ey * 0.1]], l.width);
      }
      const tmp = stop.mesh(COLORS.red);
      tmp.material.dispose();
      const bar = new THREE.MeshBasicMaterial({ color: COLORS.red, side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: -2 });
      scene.add(new THREE.Mesh(tmp.geometry, bar));
      const sh = kerbLane?.shape ?? [[a.stop[0], a.stop[1]]];
      const end = sh[sh.length - 1];
      const h = (a.heading * Math.PI) / 180;
      const [ux, uy] = [Math.sin(h), Math.cos(h)];
      const off = (kerbLane?.width ?? 3.2) / 2 + 0.9;
      // left of travel = (-uy, ux)
      const px = end[0] - uy * off * side - ux * 1.2;
      const py = end[1] + ux * off * side - uy * 1.2;
      const head = signalHead();
      head.group.position.copy(v3(px, py, 0.15, origin));
      head.group.rotation.y = -h + Math.PI; // face the oncoming traffic
      head.set("red");
      scene.add(head.group);
      list.push({ head, tls: t.id, approach: a.id, bar });
    }
    heads.set(t.id, list);

    // a clickable disc and a label per signalised junction
    const c = v3(t.x, t.y, 0.05, origin);
    const r = Math.max(10, ...t.approaches.map((a) => Math.hypot(a.stop[0] - t.x, a.stop[1] - t.y) + 3));
    const disc = new THREE.Mesh(new THREE.CircleGeometry(r, 40), new THREE.MeshBasicMaterial({ visible: false }));
    disc.rotation.x = -Math.PI / 2;
    disc.position.copy(c);
    disc.userData.tls = t.id;
    scene.add(disc);
    pickables.push(disc);
    const ring = new THREE.Mesh(new THREE.RingGeometry(r - 0.6, r, 64), new THREE.MeshBasicMaterial({ color: 0xa7aeb4, transparent: true, opacity: 0.55, depthWrite: false }));
    ring.rotation.x = -Math.PI / 2;
    ring.position.copy(c).setY(0.06);
    scene.add(ring);
    rings.set(t.id, ring);
    const tag = label(t.id, "three-tag");
    tag.position.copy(c).setY(9);
    scene.add(tag);
    tags.set(t.id, tag.element);
  }

  // camera
  const centreV = new THREE.Vector3(0, 0, 0);
  camera.position.set(span * 0.35, span * 0.55, span * 0.75);
  camera.near = 0.5;
  camera.far = span * 8;
  camera.updateProjectionMatrix();
  controls!.target.copy(centreV);
  controls!.maxDistance = span * 3;
  controls!.minDistance = 8;
  aimSun(scene, centreV, span * 0.75);

  // click a junction (a click is a press and release without a drag)
  let down: { x: number; y: number } | null = null;
  const el = stage.labels.domElement;
  const ray = new THREE.Raycaster();
  const onDown = (e: PointerEvent) => (down = { x: e.clientX, y: e.clientY });
  const onUp = (e: PointerEvent) => {
    if (!down || Math.hypot(e.clientX - down.x, e.clientY - down.y) > 4) return;
    const r = el.getBoundingClientRect();
    ray.setFromCamera(new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1), camera);
    const hit = ray.intersectObjects(pickables)[0];
    if (hit) onPick(hit.object.userData.tls as string);
  };
  el.addEventListener("pointerdown", onDown);
  el.addEventListener("pointerup", onUp);
  void renderer;

  // vehicles: one model per SUMO vehicle, moved from its previous to its current pose between frames
  type Pose = { x: number; y: number; a: number };
  const cars = new Map<string, { g: THREE.Group; type: VType; from: Pose; to: Pose }>();
  let tFrame = 0;
  let gap = 200;
  let snap: Frame["junctions"] = [];
  const pose = (x: number, y: number, a: number, type: VType): Pose => {
    // SUMO gives the front bumper; the model is centred on its footprint
    const len = VSIZE[type][0];
    const r = (a * Math.PI) / 180;
    return { x: x - Math.sin(r) * (len / 2), y: y - Math.cos(r) * (len / 2), a };
  };

  stage.onFrame.add((now) => {
    const f = Math.min(1, (now - tFrame) / gap);
    for (const c of cars.values()) {
      const da = ((c.to.a - c.from.a + 540) % 360) - 180;
      const x = c.from.x + (c.to.x - c.from.x) * f;
      const y = c.from.y + (c.to.y - c.from.y) * f;
      c.g.position.set(x - origin[0], 0, -(y - origin[1]));
      c.g.rotation.y = (-(c.from.a + da * f) * Math.PI) / 180;
      if (c.type === "ambulance") flashSiren(c.g, now);
    }
    for (const j of snap) {
      for (const h of heads.get(j.id) ?? []) {
        const lamp = (j.lamps[h.approach] ?? "red") as Lamp;
        const lit = lamp in LAMP_HEX ? lamp : "red";
        h.head.set(lit, { emg: !!j.ambulance[h.approach], now });
        h.bar.color.setHex(j.ambulance[h.approach] && Math.floor(now / 500) % 2 === 0 ? COLORS.emg : LAMP_HEX[lit]);
      }
    }
  });

  return {
    update(fr: Frame) {
      const now = performance.now();
      if (tFrame) gap = Math.min(1000, Math.max(60, gap * 0.7 + (now - tFrame) * 0.3));
      tFrame = now;
      snap = fr.junctions;
      const seen = new Set<string>();
      for (const [id, x, y, angle, ti] of fr.vehicles) {
        seen.add(id);
        const type = VTYPES[ti] ?? "car";
        const p = pose(x, y, angle, type);
        let c = cars.get(id);
        if (!c || c.type !== type) {
          if (c) scene.remove(c.g);
          const g = vehicleModel(type);
          scene.add(g);
          c = { g, type, from: p, to: p };
          cars.set(id, c);
        } else {
          c.from = { ...c.to };
          c.to = p;
        }
      }
      for (const [id, c] of cars) {
        if (!seen.has(id)) {
          scene.remove(c.g);
          cars.delete(id);
        }
      }
      for (const j of fr.junctions) {
        const el = tags.get(j.id);
        if (el) el.className = `three-label three-tag ${MODE_CLASS[j.mode] ?? ""}${el.dataset.sel ? " is-sel" : ""}`;
        const ring = rings.get(j.id);
        if (ring) (ring.material as THREE.MeshBasicMaterial).color.setHex(j.mode === "PREEMPT" ? COLORS.emg : j.mode === "RECOVERY" ? COLORS.yellow : 0xa7aeb4);
      }
    },
    select(id: string | null) {
      for (const [k, el] of tags) {
        if (k === id) el.dataset.sel = "1";
        else delete el.dataset.sel;
        el.classList.toggle("is-sel", k === id);
      }
      for (const [k, ring] of rings) (ring.material as THREE.MeshBasicMaterial).opacity = k === id ? 1 : 0.55;
    },
  };
}
