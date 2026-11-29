"""SUMO -> CARLA co-simulation bridge for EquiFlow.

SUMO stays the traffic simulator and EquiFlow's controller (adaptive or MARL) stays in charge of the signals:
the backend runs SUMO exactly as in a SUMO-only run, plus one extra TraCI client slot (a run started with
`carla: true`, see backend/app/sumo_live.py). This bridge joins that slot as client 2, so SUMO advances only after
both the controller and the bridge have stepped. After every SUMO step it

  * mirrors every vehicle into CARLA (spawned when it departs in SUMO, removed when it arrives), and
  * copies the signal state SUMO is showing (i.e. what EquiFlow's controller commanded) onto CARLA's traffic lights.

The CARLA map is generated from the same SUMO network (netconvert -> OpenDRIVE), so the roads, lanes and signals in
3D are the junction the controller runs on. Each OpenDRIVE signal is named <tls>_<link index> by netconvert, which
maps every CARLA traffic light to exactly one character of SUMO's signal state string.

Between two SUMO steps CARLA renders `--substeps` frames, moving each vehicle linearly from its previous to its
current SUMO pose (rendering only; the poses themselves all come from SUMO).

Run it with the Python 3.12 environment that has the `carla` client (cosim/README.md):
    ~/carla-venv/bin/python cosim/bridge.py --network cross_signal
"""
from __future__ import annotations

import argparse
import hashlib
import logging
import math
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import carla
import traci
from traci import constants as tc

from cameras import ApproachCameras
from scene import Scene, add_sidewalks

ROOT = Path(__file__).resolve().parents[1]
NETWORKS = ROOT / "sumo" / "networks"
MAP_CACHE = Path(__file__).resolve().parent / "maps"
XODR_MARK = "equiflow-cosim map v4: CARLA lights, junction controller references, poles on the kerb"

log = logging.getLogger("cosim")

# CARLA blueprints per SUMO vehicle type (sumo/build_islamabad.py vTypes). The first that exists in the running
# CARLA version is used; a vehicle always gets the same model (chosen from its id).
BLUEPRINTS = {
    "car": ["vehicle.toyota.prius", "vehicle.nissan.micra", "vehicle.mini.cooper_s", "vehicle.audi.a2",
            "vehicle.seat.leon", "vehicle.citroen.c3", "vehicle.lincoln.mkz_2020", "vehicle.dodge.charger_2020"],
    "motorcycle": ["vehicle.yamaha.yzf", "vehicle.kawasaki.ninja", "vehicle.vespa.zx125",
                   "vehicle.harley-davidson.low_rider"],
    "bus": ["vehicle.mitsubishi.fusorosa"],
    "truck": ["vehicle.carlamotors.european_hgv", "vehicle.carlamotors.carlacola", "vehicle.mercedes.sprinter",
              "vehicle.volkswagen.t2_2021"],
    "ambulance": ["vehicle.ford.ambulance"],
}
# base_type attribute used when none of the named models exists
BASE_TYPE = {"car": "car", "motorcycle": "motorcycle", "bus": "bus", "truck": "truck", "ambulance": "van"}

TL_STATE = {"G": carla.TrafficLightState.Green, "g": carla.TrafficLightState.Green,
            "y": carla.TrafficLightState.Yellow, "Y": carla.TrafficLightState.Yellow,
            "u": carla.TrafficLightState.Yellow,
            "r": carla.TrafficLightState.Red, "R": carla.TrafficLightState.Red,
            "s": carla.TrafficLightState.Red,
            "o": carla.TrafficLightState.Off, "O": carla.TrafficLightState.Off}


# --------------------------------------------------------------------------- map
def sumo_bin(name: str) -> str:
    try:
        import sumo
        p = Path(sumo.SUMO_HOME) / "bin" / name
        if p.exists():
            return str(p)
    except ImportError:
        pass
    home = os.environ.get("SUMO_HOME")
    if home and (Path(home) / "bin" / name).exists():
        return str(Path(home) / "bin" / name)
    return name


def make_xodr(network: str) -> Path:
    """OpenDRIVE version of the SUMO network the backend runs (cached; rebuilt when the network changes)."""
    net = NETWORKS / f"{network}_fixed.net.xml"
    if not net.is_file():
        sys.exit(f"no SUMO network {net}; run sumo/build_islamabad.py")
    MAP_CACHE.mkdir(exist_ok=True)
    out = MAP_CACHE / f"{network}.xodr"
    if not out.exists() or out.stat().st_mtime < net.stat().st_mtime or XODR_MARK not in out.read_text("utf-8"):
        log.info("converting %s to OpenDRIVE", net.name)
        subprocess.run([sumo_bin("netconvert"), "-s", str(net), "--opendrive-output", str(out),
                        "--no-warnings", "true"], check=True, capture_output=True)
        # netconvert writes every signal as an arrow signal (type 1000011, subtype = direction). CARLA reads those as
        # landmarks but only spawns traffic-light actors for its standard light, type 1000001. Re-type them; id
        # (<tls>_<link>) and position stay, so each CARLA light still shows exactly one SUMO link.
        x = out.read_text("utf-8")
        x, n = re.subn(r'type="1000011" subtype="-?\d+"', 'type="1000001" subtype="-1"', x)
        # netconvert puts each signal over its lane (t < 0, inside the carriageway), and CARLA stands the pole exactly
        # there: poles in the road, in front of the approach cameras. Stand them on the kerb instead (t > 0 is the
        # kerb side of netconvert's one-way roads), 2 m apart along the road, arms over the lanes. Ids are unchanged.
        def kerb_signals(road: re.Match) -> str:
            k = iter(range(100))
            return re.sub(r'(<signal [^>]*?)s="([\d.]+)" t="-?[\d.]+"',
                          lambda m: f'{m.group(1)}s="{float(m.group(2)) - 1.5 - 2.0 * next(k):.2f}" t="1.20"',
                          road.group(0))
        x = re.sub(r'<road [^>]*junction="-1"[^>]*>.*?</road>', kerb_signals, x, flags=re.S)
        # netconvert lists each signal controller (one per SUMO traffic light, named after it) but no junction refers
        # to it, so CARLA builds lights without a controller: their state cannot be set (and querying their group
        # crashes the 0.9.16 server). Add the junction -> controller reference OpenDRIVE expects.
        for cid in re.findall(r'<controller id="([^"]+)">', x):
            x = re.sub(rf'(<junction name="{re.escape(cid)}" id="[^"]+">)(.*?)(\n\s*</junction>)',
                       rf'\1\2\n        <controller id="{cid}" type="0" sequence="0"/>\3', x, count=1, flags=re.S)
        out.write_text(x.replace("<OpenDRIVE>", f"<OpenDRIVE>\n    <!-- {XODR_MARK} -->", 1), "utf-8")
        log.info("%d signals re-typed as CARLA traffic lights", n)
    return out


def default_carla_host() -> str:
    """In WSL2 (NAT networking) the Windows host, where CARLA renders on the GPU, is the default gateway."""
    try:
        if "microsoft" in Path("/proc/version").read_text().lower():
            route = subprocess.run(["ip", "route", "show", "default"], capture_output=True, text=True).stdout
            m = re.search(r"default via (\S+)", route)
            if m:
                return m.group(1)
    except OSError:
        pass
    return "localhost"


# --------------------------------------------------------------------------- poses
def carla_transform(x: float, y: float, angle: float, length: float, z: float) -> carla.Transform:
    """SUMO pose -> CARLA transform. SUMO reports the front bumper and an angle clockwise from north; CARLA wants
    the vehicle centre, in its left-handed frame (y flipped), with yaw 0 along +x."""
    rad = math.radians(angle)
    cx, cy = x - math.sin(rad) * length / 2.0, y - math.cos(rad) * length / 2.0
    return carla.Transform(carla.Location(x=cx, y=-cy, z=z), carla.Rotation(yaw=angle - 90.0))


def lerp_transform(a: carla.Transform, b: carla.Transform, f: float) -> carla.Transform:
    la, lb = a.location, b.location
    dyaw = (b.rotation.yaw - a.rotation.yaw + 180.0) % 360.0 - 180.0
    return carla.Transform(carla.Location(la.x + (lb.x - la.x) * f, la.y + (lb.y - la.y) * f,
                                          la.z + (lb.z - la.z) * f),
                           carla.Rotation(yaw=a.rotation.yaw + dyaw * f))


# --------------------------------------------------------------------------- bridge
IDLE_FPS = 10.0      # world ticks per second between runs


class Bridge:
    def __init__(self, args):
        self.args = args
        self.actors: dict[str, carla.Actor] = {}       # SUMO id -> CARLA actor
        self.prev: dict[str, carla.Transform] = {}
        self.cur: dict[str, carla.Transform] = {}
        self.vtype: dict[str, str] = {}
        self.length: dict[str, float] = {}
        self.failed_spawn: dict[str, int] = {}
        self.tls: dict[str, list] = {}               # SUMO traffic light ids shown in CARLA
        self.poles: list[dict] = []                  # {"tls", "links": SUMO link indices, "actors": CARLA lights}
        self.split_poles = 0
        self.original_settings = None
        self._z: dict[tuple[int, int], float] = {}
        self.cameras: ApproachCameras | None = None
        self.carla_gone = False
        self.idle_ticking = False     # set once the world is in synchronous mode (after the first run joined)
        self.sim_time = 0.0

    # ---- CARLA
    def connect_carla(self) -> None:
        a = self.args
        log.info("connecting to CARLA at %s:%d", a.carla_host, a.carla_port)
        self.client = carla.Client(a.carla_host, a.carla_port)
        self.client.set_timeout(120.0)
        log.info("CARLA server %s, client %s", self.client.get_server_version(), self.client.get_client_version())
        # CARLA opens its port before it has finished loading its start-up map; replacing the world that early can
        # hang the server. Wait until it serves its world and has rendered a few frames on its own.
        self.client.set_timeout(10.0)
        for attempt in range(30):
            try:
                w = self.client.get_world()
                if not w.get_settings().synchronous_mode:
                    f0 = w.get_snapshot().frame
                    time.sleep(2.0)
                    if w.get_snapshot().frame > f0:
                        break
                else:
                    break      # left in synchronous mode by an earlier client: it is up, just waiting for ticks
            except RuntimeError:
                pass
            log.info("waiting for the CARLA server to finish starting (%d)", attempt + 1)
            time.sleep(3.0)
        self.client.set_timeout(120.0)
        xodr = make_xodr(a.network).read_text(encoding="utf-8")
        if not a.no_scene:
            xodr = add_sidewalks(xodr)      # sidewalks exist only in 3D; SUMO is not changed
        params = carla.OpendriveGenerationParameters(
            vertex_distance=2.0, max_road_length=50.0, wall_height=0.0, additional_width=0.6,
            smooth_junctions=True, enable_mesh_visibility=True, enable_pedestrian_navigation=False)
        log.info("building the 3D map from the SUMO network %s", a.network)
        self.world = self.client.generate_opendrive_world(xodr, params)
        self.map = self.world.get_map()
        self.bps = self.world.get_blueprint_library()

        self.original_settings = self.world.get_settings()

    def setup_sync(self, sumo_step: float) -> None:
        s = self.world.get_settings()
        s.synchronous_mode = True
        s.fixed_delta_seconds = sumo_step / self.args.substeps
        self.world.apply_settings(s)
        self.world.tick()

    def map_traffic_lights(self) -> None:
        """CARLA traffic light -> (SUMO tls id, link index), from the OpenDRIVE signal ids netconvert wrote."""
        lights = list(self.world.get_actors().filter("traffic.traffic_light"))
        # CARLA must not run its own light cycle: SUMO decides. (This works because make_xodr() gives the junction its
        # controller reference; without it the lights have no controller and ignore freeze and set_state.)
        for tl in lights:
            tl.freeze(True)
        self.world.freeze_all_traffic_lights(True)
        self.world.tick()

        # Each light carries its OpenDRIVE signal id, which netconvert names <tls>_<link>: one light per SUMO link.
        # Fallback, should a light have no id: the landmark at its exact position (lights stand on their landmarks).
        def key(loc):
            return round(loc.x, 1), round(loc.y, 1)

        landmark_at = {}
        for lm in self.map.get_all_landmarks_of_type("1000001"):
            landmark_at.setdefault(key(lm.transform.location), []).append(lm.id)
        poles, unmapped = [], []
        for tl in lights:
            ids = [tl.get_opendrive_id()] if tl.get_opendrive_id() else landmark_at.get(key(tl.get_transform().location), [])
            parsed = [re.fullmatch(r"(.+)_(\d+)", i) for i in ids]
            parsed = [m for m in parsed if m]
            if not parsed:
                unmapped.append(f"actor {tl.id}")
                continue
            poles.append({"tls": parsed[0].group(1), "links": {int(m.group(2)) for m in parsed}, "actors": [tl]})
        self.poles = poles
        self.tls = {p["tls"]: [] for p in self.poles}     # tls ids, for the status line
        links = sum(len(p["links"]) for p in self.poles)
        log.info("traffic lights: %d actors at %d poles, serving %d SUMO links of %s",
                 sum(len(p["actors"]) for p in self.poles), len(self.poles), links, sorted(self.tls))
        if unmapped:
            log.warning("not matched: %s", unmapped)
        if not lights:
            log.warning("CARLA created no traffic light actors from the OpenDRIVE signals; signal states cannot be "
                        "shown on poles (vehicles are still synchronised)")

    def pole_state(self, pole: dict, state: str) -> carla.TrafficLightState:
        """The lamp a pole shows for the SUMO links it serves. When the links disagree (one lane with a green movement
        and a red one), it shows green, the movement that may go, and the disagreement is counted."""
        wanted = {TL_STATE.get(state[i], carla.TrafficLightState.Red) for i in pole["links"] if i < len(state)}
        if len(wanted) > 1:
            self.split_poles += 1
        for s in (carla.TrafficLightState.Green, carla.TrafficLightState.Yellow, carla.TrafficLightState.Red):
            if s in wanted:
                return s
        return carla.TrafficLightState.Off

    def place_spectator(self, tls_pos: tuple[float, float] | None) -> None:
        if tls_pos is None:
            return
        x, y = tls_pos
        # above the south arm looking north at the junction: over the road (corner plots have buildings) and close
        # enough that the dressed street stays inside CARLA's draw distance at Low quality
        cam = carla.Transform(carla.Location(x=x, y=-y + 48.0, z=22.0), carla.Rotation(pitch=-24.0, yaw=-90.0))
        self.world.get_spectator().set_transform(cam)

    def blueprint(self, vid: str, vtype: str) -> carla.ActorBlueprint | None:
        names = [n for n in BLUEPRINTS.get(vtype, BLUEPRINTS["car"]) if self.bps.filter(n)]
        cands = [self.bps.find(n) for n in names]
        if not cands:
            base = BASE_TYPE.get(vtype, "car")
            cands = [b for b in self.bps.filter("vehicle.*")
                     if b.has_attribute("base_type") and b.get_attribute("base_type").as_str() == base]
        if not cands:
            return None
        bp = cands[int(hashlib.md5(vid.encode()).hexdigest(), 16) % len(cands)]
        bp.set_attribute("role_name", f"sumo:{vid}")
        if bp.has_attribute("color") and vtype != "ambulance":
            opts = bp.get_attribute("color").recommended_values
            if opts:
                bp.set_attribute("color", opts[int(hashlib.md5(vid[::-1].encode()).hexdigest(), 16) % len(opts)])
        return bp

    def spawn(self, vid: str) -> None:
        bp = self.blueprint(vid, self.vtype[vid])
        if bp is None:
            return
        t = self.cur[vid]
        t = carla.Transform(carla.Location(t.location.x, t.location.y, t.location.z + 0.3), t.rotation)
        actor = self.world.try_spawn_actor(bp, t)
        if actor is None:          # another actor's box overlaps for now; try again next step
            self.failed_spawn[vid] = self.failed_spawn.get(vid, 0) + 1
            return
        actor.set_simulate_physics(False)
        if self.vtype[vid] == "ambulance":
            actor.set_light_state(carla.VehicleLightState(
                carla.VehicleLightState.Special1 | carla.VehicleLightState.Special2 | carla.VehicleLightState.LowBeam))
        self.actors[vid] = actor
        self.failed_spawn.pop(vid, None)

    def destroy(self, vid: str) -> None:
        a = self.actors.pop(vid, None)
        if a is not None:
            if self.cameras is not None:
                self.cameras.forget(a.id)
            a.destroy()
        for d in (self.prev, self.cur, self.vtype, self.length, self.failed_spawn):
            d.pop(vid, None)

    # ---- SUMO
    def connect_sumo(self) -> None:
        a = self.args
        log.info("waiting for SUMO on %s:%d (start a simulation with carla=true)", a.sumo_host, a.sumo_port)
        self._runs = getattr(self, "_runs", 0) + 1
        label = f"carla-{self._runs}"        # a fresh TraCI label per run: an old one may still be registered
        next_try = 0.0
        while True:
            if time.monotonic() >= next_try:
                try:
                    traci.init(port=a.sumo_port, host=a.sumo_host, numRetries=0, label=label)
                    break
                except Exception:  # noqa: BLE001 - SUMO not started yet
                    next_try = time.monotonic() + 1.0
            if self.idle_ticking:
                # between runs CARLA stays in synchronous mode and we tick it at IDLE_FPS: the window and the
                # dashboard's overview keep moving, and CARLA does not render flat out (asynchronous mode) on a GPU
                # shared with the detector
                try:
                    self.world.tick()
                except RuntimeError:
                    self.carla_gone = True
                    log.error("the CARLA server is not responding (closed or crashed): start CARLA again, then "
                              "the bridge")
                    raise SystemExit(1) from None
                time.sleep(1.0 / IDLE_FPS)
            else:
                time.sleep(0.2)
        self.conn = traci.getConnection(label)
        self.conn.setOrder(2)
        self.step = self.conn.simulation.getDeltaT()
        log.info("joined SUMO as TraCI client 2 (step %.2f s)", self.step)

    def junction_centre(self) -> tuple[float, float] | None:
        ids = self.conn.trafficlight.getIDList()
        if not ids:
            return None
        try:
            return self.conn.junction.getPosition(ids[0])
        except traci.TraCIException:
            return None

    def ground_z(self, x: float, y: float) -> float:
        """Road height under a SUMO position, cached per 5 m cell (one server call per cell, not per vehicle)."""
        key = (round(x / 5.0), round(y / 5.0))
        z = self._z.get(key)
        if z is None:
            wp = self.map.get_waypoint(carla.Location(x=x, y=-y, z=0.0), project_to_road=True)
            z = self._z[key] = wp.transform.location.z if wp else 0.0
        return z

    def read_step(self) -> None:
        c = self.conn
        for vid in c.simulation.getDepartedIDList():
            c.vehicle.subscribe(vid, (tc.VAR_POSITION, tc.VAR_ANGLE))
            self.vtype[vid] = c.vehicle.getTypeID(vid)
            self.length[vid] = c.vehicle.getLength(vid)
        for vid in c.simulation.getArrivedIDList():
            self.destroy(vid)
        subs = c.vehicle.getAllSubscriptionResults()
        for vid, r in subs.items():
            if vid not in self.vtype:
                continue
            (x, y), ang = r[tc.VAR_POSITION], r[tc.VAR_ANGLE]
            t = carla_transform(x, y, ang, self.length[vid], self.ground_z(x, y))
            self.prev[vid] = self.cur.get(vid, t)
            self.cur[vid] = t
        for vid in list(self.cur):
            if vid not in self.actors and self.failed_spawn.get(vid, 0) < 40:
                self.spawn(vid)

    def sumo_states(self) -> dict[str, str]:
        out = {}
        for tid in self.tls:
            try:
                out[tid] = self.conn.trafficlight.getRedYellowGreenState(tid)
            except traci.TraCIException:
                pass
        return out

    def sync_lights(self) -> None:
        states = self.sumo_states()
        for pole in self.poles:
            state = states.get(pole["tls"])
            if state is None:
                continue
            want = self.pole_state(pole, state)
            for tl in pole["actors"]:
                if tl.get_state() != want:
                    tl.set_state(want)

    def render(self) -> None:
        n = self.args.substeps
        for k in range(1, n + 1):
            f = k / n
            poses = {v: lerp_transform(self.prev[v], self.cur[v], f) for v in self.actors if v in self.cur}
            if poses:
                self.client.apply_batch([carla.command.ApplyTransform(self.actors[v].id, t) for v, t in poses.items()])
            frame = self.world.tick()
            if self.cameras is not None:      # ground truth for this frame, from the poses just applied
                self.cameras.record_truth(frame, self.sim_time, {v: (self.actors[v], t, self.vtype[v])
                                                                 for v, t in poses.items()})

    # ---- main loop
    def run(self) -> None:
        """Builds the 3D junction once, then mirrors one CARLA-enabled run after another: when a run ends (stopped,
        restarted from the dashboard, finished) the bridge waits for the next one on the same network and rejoins."""
        self.connect_carla()
        first = True
        while True:
            self.connect_sumo()
            if first:
                self.setup_sync(self.step)
                self.map_traffic_lights()
                centre = self.junction_centre()
                if centre is not None and not self.args.no_scene:
                    Scene(self.client, self.world).dress((centre[0], -centre[1]))   # SUMO -> CARLA: y flipped
                if centre is not None and not self.args.no_cameras:
                    self.cameras = ApproachCameras(self.world, centre, self.args.camera_port, self.args.camera_fps)
                self.place_spectator(centre)
                first = False
            else:
                tls = set(self.conn.trafficlight.getIDList())
                if tls != set(self.tls):
                    log.error("the new run uses another network (signals %s, the 3D map has %s); restart the bridge "
                              "with that run's --network", sorted(tls), sorted(self.tls))
                    break
                try:
                    self.client.set_timeout(10.0)
                    self.setup_sync(self.step)
                    self.client.set_timeout(120.0)
                except RuntimeError:
                    self.carla_gone = True
                    log.error("the CARLA server is not responding (closed or crashed): start CARLA again, then "
                              "the bridge")
                    raise SystemExit(1) from None
            if self.cameras is not None:
                self.cameras.set_tick(self.step / self.args.substeps)
            self.session()
            self.end_session()
            if self.args.once:
                break
            log.info("waiting for the next run with carla=true (Ctrl+C to stop the bridge)")

    def end_session(self) -> None:
        """Between runs: the run's vehicles removed and the TraCI connection closed. CARLA stays in synchronous mode;
        connect_sumo() ticks it while it waits for the next run (close() hands it back in asynchronous mode)."""
        if self.actors:
            try:
                self.client.apply_batch_sync([carla.command.DestroyActor(a.id) for a in self.actors.values()])
            except Exception as e:  # noqa: BLE001
                log.warning("could not remove the mirrored vehicles: %s", e)
        if self.cameras is not None:
            for a in self.actors.values():
                self.cameras.forget(a.id)
        self.actors.clear()
        for d in (self.prev, self.cur, self.vtype, self.length, self.failed_spawn):
            d.clear()
        try:
            self.conn.close()
        except Exception:  # noqa: BLE001 - SUMO is usually gone already
            pass
        # a run often ends because CARLA itself went away (window closed, crash): then waiting for the next run
        # would leave the camera server up with no pictures, so stop with a clear message instead
        try:
            self.client.set_timeout(10.0)
            self.client.get_server_version()
            self.client.set_timeout(120.0)
            self.idle_ticking = True
        except RuntimeError:
            log.error("the CARLA server is not responding (closed or crashed): start CARLA again, then the bridge")
            self.carla_gone = True
            raise SystemExit(1) from None

    def session(self) -> None:
        """Mirrors one SUMO run until it ends."""
        last_log = time.monotonic()
        steps = 0
        while True:
            try:      # SUMO can close the connection at any call (run stopped or restarted from the dashboard)
                self.conn.simulationStep()
                if self.conn.simulation.getMinExpectedNumber() <= 0 and not self.cur:
                    log.info("simulation finished")
                    break
                self.sim_time = self.conn.simulation.getTime()
                self.read_step()
                self.sync_lights()
                self.render()
                steps += 1
                if time.monotonic() - last_log > 5.0:
                    last_log = time.monotonic()
                    log.info("sim %6.1f s | %3d vehicles in SUMO, %3d in CARLA | lights %s", self.sim_time,
                             len(self.cur), len(self.actors), self.light_summary())
                    log.info("check: %s", self.check_sync())
            except traci.FatalTraCIError:
                log.info("SUMO closed the connection (simulation stopped or restarted)")
                break

    def check_sync(self) -> str:
        """Measured, not assumed: where CARLA actually has each vehicle vs SUMO's pose at this step, how far each one
        is from the nearest CARLA driving lane (map alignment), and whether every light shows SUMO's state."""
        pos_err, lane_off = [], []
        for vid, a in self.actors.items():
            want = self.cur.get(vid)
            if want is None:
                continue
            got = a.get_transform().location
            pos_err.append(got.distance(want.location))
            wp = self.map.get_waypoint(got, project_to_road=True, lane_type=carla.LaneType.Driving)
            if wp is not None:
                lane_off.append(math.hypot(wp.transform.location.x - got.x, wp.transform.location.y - got.y))
        # read each pole's lamp back from CARLA and compare with what SUMO shows for that pole's links
        states, bad, checked = self.sumo_states(), 0, 0
        split_before = self.split_poles
        for pole in self.poles:
            if pole["tls"] not in states:
                continue
            want = self.pole_state(pole, states[pole["tls"]])
            for tl in pole["actors"]:
                checked += 1
                got = tl.get_state()
                if got != want:
                    bad += 1
                    if self.args.debug_lights:
                        log.info("  light %d (links %s): CARLA %s, SUMO wants %s (frozen=%s)", tl.id, sorted(pole["links"]),
                                 got, want, tl.is_frozen())
        self.split_poles = split_before          # the check itself must not count disagreements
        fmt = lambda xs: f"mean {sum(xs) / len(xs):.2f} m, max {max(xs):.2f} m" if xs else "n/a"  # noqa: E731
        return (f"position error {fmt(pos_err)} | offset from lane centre {fmt(lane_off)} | "
                f"lights checked {checked}, not matching SUMO {bad} | pole/link disagreements so far {self.split_poles}")

    def light_summary(self) -> str:
        out = []
        for tid in sorted(self.tls):
            try:
                out.append(f"{tid}={self.conn.trafficlight.getRedYellowGreenState(tid)}")
            except traci.TraCIException:
                pass
        return " ".join(out) or "-"

    def close(self) -> None:
        """Hand CARLA back as we found it: asynchronous mode first (else the server waits for our ticks forever),
        then remove the mirrored vehicles, then leave SUMO (which carries on as a normal run)."""
        if self.carla_gone:          # nothing to hand back; only stop serving the cameras
            if self.cameras is not None:
                self.cameras.server.shutdown()
            return
        self.idle_ticking = False
        try:
            self.client.set_timeout(10.0)
        except Exception:  # noqa: BLE001
            pass
        if self.cameras is not None:
            self.cameras.close()
        if self.original_settings is not None:
            for attempt in range(3):
                try:
                    s = self.world.get_settings()
                    s.synchronous_mode = False
                    s.fixed_delta_seconds = self.original_settings.fixed_delta_seconds
                    self.world.apply_settings(s)
                    break
                except Exception as e:  # noqa: BLE001
                    log.warning("could not restore CARLA's asynchronous mode (attempt %d): %s", attempt + 1, e)
                    time.sleep(1)
        if self.actors:
            try:
                self.client.apply_batch_sync([carla.command.DestroyActor(a.id) for a in self.actors.values()])
            except Exception as e:  # noqa: BLE001
                log.warning("could not remove the mirrored vehicles: %s", e)
            self.actors.clear()
        try:
            self.conn.close()
        except Exception:  # noqa: BLE001 - SUMO may already be gone
            pass
        log.info("bridge closed")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--network", default="cross_signal", help="SUMO network the backend runs (sumo/networks)")
    p.add_argument("--carla-host", default=None, help="CARLA server (default: the Windows host when run in WSL)")
    p.add_argument("--carla-port", type=int, default=2000)
    p.add_argument("--sumo-host", default="localhost")
    p.add_argument("--sumo-port", type=int, default=8813, help="sumo.carla_traci_port in the backend config")
    p.add_argument("--substeps", type=int, default=5, help="CARLA frames rendered per SUMO step")
    p.add_argument("--xodr-only", action="store_true", help="only write cosim/maps/<network>.xodr and exit")
    p.add_argument("--debug-lights", action="store_true", help="log every CARLA light that differs from SUMO")
    p.add_argument("--no-scene", action="store_true", help="bare map: no sidewalks, markings, buildings or props")
    p.add_argument("--no-cameras", action="store_true", help="no approach cameras (cosim/cameras.py)")
    p.add_argument("--once", action="store_true", help="exit when the run ends instead of waiting for the next one")
    p.add_argument("--camera-port", type=int, default=8814, help="HTTP port for camera frames and ground truth")
    p.add_argument("--camera-fps", type=float, default=5.0,
                   help="camera frames per simulated second (the tracker needs more at higher vehicle speeds in the "
                        "image; the detector's load is camera-fps x 4 cameras x simulation speed)")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.xodr_only:
        print(make_xodr(args.network))
        return
    args.carla_host = args.carla_host or default_carla_host()
    # a terminated bridge must still hand CARLA back in asynchronous mode (else the server waits for ticks forever)
    def on_term(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, on_term)
    b = Bridge(args)
    try:
        b.run()
    except KeyboardInterrupt:
        pass
    finally:
        b.close()


if __name__ == "__main__":
    main()
