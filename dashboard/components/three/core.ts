"use client";

/** Shared three.js pieces for the dashboard's 3D views (network, camera junction, virtual cameras).
 *
 *  Coordinates: the backend sends SUMO metres (x east, y north). In three.js x stays x, height is +y and
 *  SUMO y becomes -z. SUMO angles are degrees clockwise from north; a model built facing -z gets
 *  rotation.y = -angle. A SUMO vehicle position is its front bumper. */

import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { CSS2DObject, CSS2DRenderer } from "three/examples/jsm/renderers/CSS2DRenderer.js";
import { VCOLOR, VSIZE, type VType } from "@/lib/sumo";

export const COLORS = {
  sky: 0x1a2129,
  ground: 0x233026,
  asphalt: 0x30353b,
  junction: 0x34393f,
  sidewalk: 0x6b6f73,
  marking: 0xe9e6dc,
  centre: 0xe8c547,
  pole: 0x30363d,
  head: 0x0b0f14,
  lampOff: 0x1d242c,
  red: 0xff3b30,
  yellow: 0xffb020,
  green: 0x22d36b,
  emg: 0xc084fc,
};

export const LAMP_HEX: Record<string, number> = { red: COLORS.red, yellow: COLORS.yellow, green: COLORS.green };

/** SUMO (x, y) relative to an origin -> three.js vector on the ground */
export const v3 = (x: number, y: number, h = 0, o: [number, number] = [0, 0]) => new THREE.Vector3(x - o[0], h, -(y - o[1]));

export interface Stage {
  scene: THREE.Scene;
  camera: THREE.PerspectiveCamera;
  renderer: THREE.WebGLRenderer;
  labels: CSS2DRenderer;
  controls: OrbitControls | null;
  /** called every animation frame before rendering, with the time in ms */
  onFrame: Set<(now: number) => void>;
  dispose: () => void;
}

/** Renderer, camera, lights, label layer and a render loop in `host`. Orbit controls unless `fixed`. */
export function createStage(host: HTMLElement, opts: { fixed?: boolean; fov?: number } = {}): Stage {
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(COLORS.sky);
  scene.fog = new THREE.Fog(COLORS.sky, 400, 1600);

  const camera = new THREE.PerspectiveCamera(opts.fov ?? 45, 1, 0.5, 4000);
  const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.domElement.style.display = "block";
  host.appendChild(renderer.domElement);

  const labels = new CSS2DRenderer();
  labels.domElement.className = "three-labels";
  host.appendChild(labels.domElement);

  scene.add(new THREE.HemisphereLight(0xdfe8f2, 0x2a3324, 1.3));
  const sun = new THREE.DirectionalLight(0xfff4e0, 2.2);
  sun.position.set(120, 220, 90);
  sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048);
  sun.shadow.bias = -0.0005;
  scene.add(sun, sun.target);
  (scene.userData as { sun: THREE.DirectionalLight }).sun = sun;

  let controls: OrbitControls | null = null;
  if (!opts.fixed) {
    controls = new OrbitControls(camera, labels.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.maxPolarAngle = Math.PI * 0.47;
    controls.screenSpacePanning = false;
  } else {
    labels.domElement.style.pointerEvents = "none";
  }

  const resize = () => {
    const w = host.clientWidth || 1;
    const h = host.clientHeight || 1;
    renderer.setSize(w, h, false);
    renderer.domElement.style.width = "100%";
    renderer.domElement.style.height = "100%";
    labels.setSize(w, h);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
  };
  resize();
  const ro = new ResizeObserver(resize);
  ro.observe(host);

  // render only while the view is on screen
  let visible = true;
  const io = new IntersectionObserver(([e]) => (visible = e.isIntersecting));
  io.observe(host);

  const onFrame = new Set<(now: number) => void>();
  let raf = 0;
  const loop = (now: number) => {
    raf = requestAnimationFrame(loop);
    if (!visible) return;
    onFrame.forEach((f) => f(now));
    controls?.update();
    renderer.render(scene, camera);
    labels.render(scene, camera);
  };
  raf = requestAnimationFrame(loop);

  return {
    scene,
    camera,
    renderer,
    labels,
    controls,
    onFrame,
    dispose: () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
      io.disconnect();
      controls?.dispose();
      scene.traverse((o) => {
        const m = o as THREE.Mesh;
        m.geometry?.dispose();
        const mat = m.material as THREE.Material | THREE.Material[] | undefined;
        (Array.isArray(mat) ? mat : mat ? [mat] : []).forEach((x) => x.dispose());
      });
      renderer.dispose();
      renderer.forceContextLoss();
      renderer.domElement.remove();
      labels.domElement.remove();
    },
  };
}

/** Point the sun's shadow camera at an area of `radius` metres around `centre`. */
export function aimSun(scene: THREE.Scene, centre: THREE.Vector3, radius: number) {
  const sun = (scene.userData as { sun?: THREE.DirectionalLight }).sun;
  if (!sun) return;
  sun.position.copy(centre).add(new THREE.Vector3(radius * 0.5, radius * 1.2, radius * 0.4));
  sun.target.position.copy(centre);
  const c = sun.shadow.camera;
  c.left = c.bottom = -radius;
  c.right = c.top = radius;
  c.near = 1;
  c.far = radius * 4;
  c.updateProjectionMatrix();
}

/** A text label that floats in the scene (HTML, so it stays crisp and themable). */
export function label(text: string, className = "") {
  const el = document.createElement("div");
  el.className = `three-label ${className}`;
  el.textContent = text;
  const obj = new CSS2DObject(el);
  obj.center.set(0.5, 1);
  return obj;
}

/* ---------- flat geometry built from polylines ---------- */

type P2 = [number, number];

/** Collects flat ribbons (polyline + width) into one mesh. Points are SUMO metres. */
export class Ribbons {
  private pos: number[] = [];
  private idx: number[] = [];
  constructor(private origin: P2, private h: number) {}

  /** ribbon along `pts`, from `off - w/2` to `off + w/2` to the left of the direction of travel */
  add(pts: P2[], w: number, off = 0) {
    if (pts.length < 2) return;
    const base = this.pos.length / 3;
    for (let i = 0; i < pts.length; i++) {
      const a = pts[Math.max(0, i - 1)];
      const b = pts[Math.min(pts.length - 1, i + 1)];
      const dx = b[0] - a[0];
      const dy = b[1] - a[1];
      const d = Math.hypot(dx, dy) || 1;
      const nx = -dy / d;
      const ny = dx / d;
      const [x, y] = pts[i];
      for (const s of [off - w / 2, off + w / 2]) {
        this.pos.push(x + nx * s - this.origin[0], this.h, -(y + ny * s - this.origin[1]));
      }
      if (i > 0) {
        const k = base + (i - 1) * 2;
        this.idx.push(k, k + 2, k + 1, k + 1, k + 2, k + 3);
      }
    }
  }

  /** dashed version of `add`: `on` metres painted, `gap` metres not */
  addDashed(pts: P2[], w: number, off: number, on: number, gap: number) {
    for (const seg of dashes(offset(pts, off), on, gap)) this.add(seg, w, 0);
  }

  mesh(color: number, opts: { emissive?: boolean; receiveShadow?: boolean } = {}) {
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.Float32BufferAttribute(this.pos, 3));
    g.setIndex(this.idx);
    g.computeVertexNormals();
    const mat = new THREE.MeshStandardMaterial({ color, roughness: 0.9, side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: -1 });
    if (opts.emissive) {
      mat.emissive = new THREE.Color(color);
      mat.emissiveIntensity = 0.15;
    }
    const m = new THREE.Mesh(g, mat);
    m.receiveShadow = opts.receiveShadow ?? true;
    return m;
  }
}

/** polyline shifted `off` metres to its left */
export function offset(pts: P2[], off: number): P2[] {
  if (!off) return pts;
  return pts.map((p, i) => {
    const a = pts[Math.max(0, i - 1)];
    const b = pts[Math.min(pts.length - 1, i + 1)];
    const d = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
    return [p[0] - ((b[1] - a[1]) / d) * off, p[1] + ((b[0] - a[0]) / d) * off];
  });
}

/** split a polyline into dashes */
export function dashes(pts: P2[], on: number, gap: number): P2[][] {
  const out: P2[][] = [];
  let cur: P2[] = [pts[0]];
  let drawing = true;
  let left = on;
  for (let i = 1; i < pts.length; i++) {
    let [ax, ay] = pts[i - 1];
    const [bx, by] = pts[i];
    let d = Math.hypot(bx - ax, by - ay);
    while (d > left) {
      const f = left / d;
      const p: P2 = [ax + (bx - ax) * f, ay + (by - ay) * f];
      if (drawing) {
        cur.push(p);
        out.push(cur);
      } else cur = [p];
      drawing = !drawing;
      d -= left;
      ax = p[0];
      ay = p[1];
      left = drawing ? on : gap;
    }
    left -= d;
    if (drawing) cur.push([bx, by]);
  }
  if (drawing && cur.length > 1) out.push(cur);
  return out;
}

/** flat polygon (junction area) */
export function polygon(shape: P2[], origin: P2, h: number, color: number) {
  const s = new THREE.Shape(shape.map(([x, y]) => new THREE.Vector2(x - origin[0], y - origin[1])));
  const g = new THREE.ShapeGeometry(s);
  g.rotateX(-Math.PI / 2); // shape y (north) -> -z
  const m = new THREE.Mesh(g, new THREE.MeshStandardMaterial({ color, roughness: 0.95 }));
  m.position.y = h;
  m.receiveShadow = true;
  return m;
}

/* ---------- vehicles ---------- */

const geoCache = new Map<string, THREE.BufferGeometry>();
const box = (w: number, h: number, l: number) => {
  const k = `${w}|${h}|${l}`;
  let g = geoCache.get(k);
  if (!g) {
    g = new THREE.BoxGeometry(w, h, l);
    geoCache.set(k, g);
  }
  return g;
};
const matCache = new Map<string, THREE.MeshStandardMaterial>();
const mat = (color: string | number, rough = 0.55, metal = 0.1) => {
  const k = `${color}|${rough}|${metal}`;
  let m = matCache.get(k);
  if (!m) {
    m = new THREE.MeshStandardMaterial({ color, roughness: rough, metalness: metal });
    matCache.set(k, m);
  }
  return m;
};
const GLASS = 0x18222c;
const lampMats: { head?: THREE.MeshStandardMaterial; tail?: THREE.MeshStandardMaterial } = {};

function part(g: THREE.BufferGeometry, m: THREE.Material, x: number, y: number, z: number) {
  const p = new THREE.Mesh(g, m);
  p.position.set(x, y, z);
  p.castShadow = true;
  return p;
}

/** A simple vehicle model of the SUMO type's size and colour, centred on its footprint, facing -z.
 *  `userData.siren` holds the light-bar materials of an ambulance (flashed by the caller). */
export function vehicleModel(type: VType, colour?: string): THREE.Group {
  const [len, wid] = VSIZE[type];
  const body = mat(colour ?? VCOLOR[type]);
  const glass = mat(GLASS, 0.2, 0.4);
  const tyre = mat(0x111111, 0.9, 0);
  const g = new THREE.Group();
  const wheel = (z: number, w = wid) => {
    for (const s of [-1, 1]) g.add(part(box(0.25, 0.6, 0.6), tyre, (s * (w - 0.1)) / 2, 0.3, z));
  };
  if (type === "motorcycle") {
    g.add(part(box(0.35, 0.5, len * 0.8), body, 0, 0.6, 0));
    g.add(part(box(0.45, 0.7, 0.45), mat(0x2b2b2b), 0, 1.15, len * 0.08)); // rider
    g.add(part(box(0.15, 0.55, 0.55), tyre, 0, 0.3, -len * 0.38));
    g.add(part(box(0.15, 0.55, 0.55), tyre, 0, 0.3, len * 0.38));
    return g;
  }
  if (type === "bus" || type === "truck") {
    const h = type === "bus" ? 3.0 : 3.4;
    if (type === "bus") {
      g.add(part(box(wid, h - 0.5, len), body, 0, 0.4 + (h - 0.5) / 2, 0));
      g.add(part(box(wid + 0.02, 0.8, len * 0.9), glass, 0, h - 0.9, 0.2));
    } else {
      const cab = 2.2;
      g.add(part(box(wid, 2.4, cab), mat(0x4a6fa5), 0, 1.6, -len / 2 + cab / 2));
      g.add(part(box(wid + 0.02, 0.7, 0.05), glass, 0, 2.2, -len / 2 - 0.01));
      g.add(part(box(wid, h - 0.6, len - cab - 0.3), body, 0, 0.5 + (h - 0.6) / 2, cab / 2 + 0.15));
    }
    wheel(-len / 2 + 1.4);
    wheel(len / 2 - 1.6);
    return g;
  }
  // car, ambulance
  const amb = type === "ambulance";
  const lowH = amb ? 1.2 : 0.75;
  g.add(part(box(wid, lowH, len), body, 0, 0.35 + lowH / 2, 0));
  const cabL = amb ? len * 0.78 : len * 0.5;
  const cabZ = amb ? len * 0.08 : len * 0.04;
  const cabH = amb ? 1.0 : 0.62;
  g.add(part(box(wid * 0.92, cabH, cabL), body, 0, 0.35 + lowH + cabH / 2, cabZ));
  // windscreen and side glass
  g.add(part(box(wid * 0.86, cabH * 0.75, 0.05), glass, 0, 0.35 + lowH + cabH / 2, cabZ - cabL / 2 - 0.01));
  g.add(part(box(wid * 0.93, cabH * 0.55, cabL * (amb ? 0.25 : 0.8)), glass, 0, 0.35 + lowH + cabH * 0.55, cabZ - (amb ? cabL * 0.35 : 0)));
  wheel(-len / 2 + 0.9);
  wheel(len / 2 - 0.9);
  // lamps
  const head = (lampMats.head ??= new THREE.MeshStandardMaterial({ color: 0xffffff, emissive: 0xfff2c0, emissiveIntensity: 0.6 }));
  const tail = (lampMats.tail ??= new THREE.MeshStandardMaterial({ color: 0x550000, emissive: 0xff2020, emissiveIntensity: 0.5 }));
  for (const s of [-1, 1]) {
    g.add(part(box(0.35, 0.15, 0.05), head, s * (wid / 2 - 0.3), 0.75, -len / 2 - 0.02));
    g.add(part(box(0.35, 0.15, 0.05), tail, s * (wid / 2 - 0.3), 0.8, len / 2 + 0.02));
  }
  if (amb) {
    g.add(part(box(wid + 0.01, 0.22, len * 0.96), mat(0xd62828), 0, 0.95, 0)); // red stripe
    const red = new THREE.MeshStandardMaterial({ color: 0x400000, emissive: 0xff2020, emissiveIntensity: 1 });
    const blue = new THREE.MeshStandardMaterial({ color: 0x000040, emissive: 0x3a6bff, emissiveIntensity: 1 });
    const top = 0.35 + lowH + cabH + 0.1;
    g.add(part(box(wid * 0.35, 0.18, 0.4), red, -wid * 0.22, top, cabZ - cabL / 2 + 0.3));
    g.add(part(box(wid * 0.35, 0.18, 0.4), blue, wid * 0.22, top, cabZ - cabL / 2 + 0.3));
    g.userData.siren = [red, blue];
  }
  return g;
}

/** flash an ambulance's light bar */
export function flashSiren(g: THREE.Object3D, now: number) {
  const s = g.userData.siren as THREE.MeshStandardMaterial[] | undefined;
  if (!s) return;
  const on = Math.floor(now / 250) % 2 === 0;
  s[0].emissiveIntensity = on ? 2.2 : 0.05;
  s[1].emissiveIntensity = on ? 0.05 : 2.2;
}

/* ---------- signal heads ---------- */

export type Lamp = "red" | "yellow" | "green";

export interface SignalHead {
  group: THREE.Group;
  /** set the lit lamp; `flashing` blinks red (fail-safe), `emg` lights the emergency lamp */
  set: (lamp: Lamp | null, opts?: { flashing?: boolean; emg?: boolean; now?: number }) => void;
}

/** A pole with a four-lamp head (emergency on top, then red, yellow, green), facing -z
 *  (turn it to face the oncoming traffic). `arm` reaches the head out sideways (metres along local x, either sign). */
export function signalHead(arm = 0, height = 4.6): SignalHead {
  const g = new THREE.Group();
  const pole = mat(COLORS.pole, 0.6, 0.4);
  g.add(part(new THREE.CylinderGeometry(0.09, 0.11, height, 10), pole, 0, height / 2, 0));
  if (arm) g.add(part(box(Math.abs(arm), 0.12, 0.12), pole, arm / 2, height - 0.2, 0));
  const head = new THREE.Group();
  head.position.set(arm, height - 0.2, 0);
  head.add(part(box(0.42, 1.55, 0.3), mat(COLORS.head, 0.5), 0, -0.55, 0));
  const lamps: Record<string, THREE.MeshStandardMaterial> = {};
  ["emg", "red", "yellow", "green"].forEach((k, i) => {
    const m = new THREE.MeshStandardMaterial({ color: COLORS.lampOff, emissive: 0x000000, roughness: 0.3 });
    lamps[k] = m;
    const lens = new THREE.Mesh(new THREE.CircleGeometry(0.13, 20), m);
    lens.position.set(0, 0.07 - i * 0.36, -0.16);
    lens.rotation.y = Math.PI; // face -z
    head.add(lens);
    const visor = part(box(0.34, 0.04, 0.16), mat(COLORS.head, 0.5), 0, 0.07 - i * 0.36 + 0.15, -0.23);
    visor.castShadow = false;
    head.add(visor);
  });
  g.add(head);
  const lit: Record<string, number> = { emg: COLORS.emg, red: COLORS.red, yellow: COLORS.yellow, green: COLORS.green };
  return {
    group: g,
    set: (lamp, o = {}) => {
      const blinkOn = Math.floor((o.now ?? performance.now()) / 500) % 2 === 0;
      for (const k of Object.keys(lamps)) {
        const on = k === "emg" ? !!o.emg && blinkOn : o.flashing ? k === "red" && blinkOn : k === lamp;
        lamps[k].color.setHex(on ? lit[k] : COLORS.lampOff);
        lamps[k].emissive.setHex(on ? lit[k] : 0x000000);
        lamps[k].emissiveIntensity = on ? 1.6 : 0;
      }
    },
  };
}
