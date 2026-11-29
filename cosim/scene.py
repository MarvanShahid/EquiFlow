"""Dresses the CARLA junction that cosim/bridge.py generates from the SUMO network.

A world built from OpenDRIVE has road surfaces and signal poles only. This adds, around the same junction:

  * sidewalks: an OpenDRIVE sidewalk lane on the kerb side of every road (3D map only; SUMO is not changed),
  * lane markings and stop lines, drawn along the lane boundaries the map itself defines (solid / broken from its
    road marks), as persistent lines that RGB cameras also see,
  * buildings (houses and low apartment blocks from CARLA's own content) set back behind the sidewalks,
  * street trees, street lights, a bus stop and street furniture on the sidewalks,
  * clear daytime weather.

Nothing here touches traffic: vehicles and signals stay those of SUMO (bridge.py). Placement is deterministic
(seeded), so every run shows the same street. Mesh sizes and pivots are measured from CARLA at run time."""
from __future__ import annotations

import logging
import math
import random
import re

import carla

log = logging.getLogger("cosim.scene")

SIDEWALK_W = 3.5         # m, added on the kerb side of each road
SETBACK = 4.0            # m between the back of the sidewalk and a building front
JUNCTION_CLEAR = 22.0    # m from the junction centre kept free of buildings (sight lines, signal poles)
ARM_LENGTH = 230.0       # m of each arm that is dressed
DASH, GAP = 3.0, 6.0     # m, broken lane line (Pakistani urban roads use roughly 3 m dashes)
LINE_W = 0.15            # m

STATIC = "/Game/Carla/Static/"
BUILDINGS = [  # houses and low blocks: an Islamabad sector, not a downtown
    "Building/00_Opt/SM_House01_Opt", "Building/00_Opt/SM_House02_Opt", "Building/00_Opt/SM_House03_Opt",
    "Building/00_Opt/SM_House04_Opt", "Building/00_Opt/SM_House05_Opt", "Building/00_Opt/SM_House06_Opt",
    "Building/00_Opt/SM_House10_Opt", "Building/00_Opt/SM_House11_Opt", "Building/00_Opt/SM_TerracedHouse02_1_Opt",
    "Building/00_Opt/Block12/SM_Block12_v01_Opt", "Building/00_Opt/Block14/SM_Block14_v02_Opt",
    "Building/00_Opt/Hotel/SM_Hotel_v01_Opt",
]
STREETLIGHT = "Pole/StreetLights/Group1/SM_Streetlight1_group1"
PAVING = "Building/00_Opt/SM_concreteFloor_01_Opt"   # 48 x 36.5 x 0.5 m concrete slab
KERB_H = 0.15            # m, sidewalk height above the road
SIDEWALK_SCALE = 0.3     # paving slab scaled to 14.4 x 11 x 0.15 m: sidewalk + front yards, kerb on the road edge


def mesh(path: str) -> str:
    return f"{STATIC}{path}.{path.rsplit('/', 1)[1]}"


# --------------------------------------------------------------------------- OpenDRIVE
def add_sidewalks(xodr: str, width: float = SIDEWALK_W) -> str:
    """Adds a sidewalk lane on the kerb side of every road outside junctions. In netconvert's export of a left-hand
    network each one-way road's reference line is its outer edge and its lanes lie towards the median, so the kerb
    side is the reference line's left (lane +1)."""
    lane = (f'<left><lane id="1" type="sidewalk" level="true"><link/>'
            f'<width sOffset="0" a="{width:.2f}" b="0" c="0" d="0"/>'
            f'<roadMark sOffset="0" type="none" weight="standard" color="standard" width="0"/></lane></left>')

    def per_road(m: re.Match) -> str:
        road = m.group(0)
        if 'junction="-1"' not in road.split(">", 1)[0] or "<left>" in road:
            return road
        return re.sub(r"(<laneSection[^>]*>)(\s*)(<center>)", rf"\1\2{lane}\2\3", road)

    return re.sub(r"<road [^>]*>.*?</road>", per_road, xodr, flags=re.S)


# --------------------------------------------------------------------------- helpers
def _ground(m: carla.Map, loc: carla.Location) -> float:
    wp = m.get_waypoint(loc, project_to_road=True, lane_type=carla.LaneType.Any)
    return wp.transform.location.z if wp else 0.0


def _offset(wp: carla.Waypoint, d: float) -> carla.Location:
    """Point `d` metres to the right of the waypoint (negative: left), on the road surface."""
    r = wp.transform.get_right_vector()
    loc = wp.transform.location
    return carla.Location(loc.x + r.x * d, loc.y + r.y * d, loc.z + 0.03)


class Scene:
    def __init__(self, client: carla.Client, world: carla.World, seed: int = 7):
        self.client, self.world, self.map = client, world, world.get_map()
        self.bps = world.get_blueprint_library()
        self.rng = random.Random(seed)
        self.actors: list[int] = []
        self.refused = 0                 # spawns CARLA refused (overlap), reported in the log
        self.sizes: dict[str, tuple[carla.Vector3D, carla.Location]] = {}

    # ---- entry point
    def dress(self, centre: tuple[float, float]) -> None:
        """centre: the junction centre in CARLA coordinates."""
        self._centre = centre
        # Clear daytime, no fog: even light fog washes out the approach cameras' view (camera height is inside CARLA's
        # ground fog) and would unfairly penalise the detector.
        self.world.set_weather(carla.WeatherParameters(
            cloudiness=20.0, precipitation=0.0, sun_altitude_angle=55.0, sun_azimuth_angle=140.0,
            fog_density=0.0, wetness=0.0))
        n_lines = self.lane_markings()
        arms = self.arms(centre)
        n_g = self.ground(arms)
        n_b = self.buildings(arms)
        n_p = self.street_furniture(arms)
        log.info("scene: %d ground/sidewalk slabs, %d marking segments, %d buildings, %d street objects, clear daytime",
                 n_g, n_lines, n_b, n_p)

    def clear(self) -> None:
        if self.actors:
            self.client.apply_batch_sync([carla.command.DestroyActor(i) for i in self.actors])
            self.actors.clear()

    # ---- lane markings
    def lane_markings(self) -> int:
        """Solid and broken lines on every lane boundary the OpenDRIVE road marks define, and a stop line where each
        inbound road meets the junction."""
        dbg = self.world.debug
        white = carla.Color(235, 235, 225)
        drawn = set()
        n = 0
        step = 1.0
        for wp in self.map.generate_waypoints(step):
            if wp.is_junction or wp.lane_type != carla.LaneType.Driving:
                continue
            nxt = wp.next(step)
            if not nxt or nxt[0].road_id != wp.road_id:
                continue
            for side, mark in ((-0.5, wp.left_lane_marking), (0.5, wp.right_lane_marking)):
                t = mark.type
                if t not in (carla.LaneMarkingType.Solid, carla.LaneMarkingType.Broken,
                             carla.LaneMarkingType.SolidSolid, carla.LaneMarkingType.SolidBroken,
                             carla.LaneMarkingType.BrokenSolid):
                    continue
                if t == carla.LaneMarkingType.Broken and (wp.s % (DASH + GAP)) >= DASH:
                    continue
                a = _offset(wp, side * wp.lane_width)
                b = _offset(nxt[0], side * nxt[0].lane_width)
                key = (round(a.x, 1), round(a.y, 1))
                if key in drawn:
                    continue
                drawn.add(key)
                dbg.draw_line(a, b, thickness=LINE_W, color=white, life_time=0.0)
                n += 1
        # stop lines: across every inbound lane, 1 m before the road ends at the junction
        for wp in self.map.generate_waypoints(2.0):
            if wp.is_junction or wp.lane_type != carla.LaneType.Driving:
                continue
            ahead = wp.next(2.0)
            if not ahead or not ahead[0].is_junction:
                continue
            a, b = _offset(wp, -0.5 * wp.lane_width), _offset(wp, 0.5 * wp.lane_width)
            dbg.draw_line(a, b, thickness=0.4, color=white, life_time=0.0)
            n += 1
        return n

    # ---- layout
    def arms(self, centre: tuple[float, float]) -> list[dict]:
        """One entry per road arm leaving the junction: its direction and the kerb line on each side."""
        cx, cy = centre
        arms = {}
        for wp in self.map.generate_waypoints(10.0):
            if wp.is_junction or wp.lane_type != carla.LaneType.Driving:
                continue
            loc = wp.transform.location
            dx, dy = loc.x - cx, loc.y - cy
            d = math.hypot(dx, dy)
            if d < 30:
                continue
            ang = round(math.degrees(math.atan2(dy, dx)) / 45.0) * 45 % 360    # arm bearing from the centre
            arm = arms.setdefault(ang, {"bearing": ang, "half": 0.0})
            ux, uy = math.cos(math.radians(ang)), math.sin(math.radians(ang))
            lateral = abs(-dx * uy + dy * ux) + wp.lane_width / 2.0
            arm["half"] = max(arm["half"], lateral)    # outermost driving edge from the arm's axis
        return list(arms.values())

    def _size(self, path: str) -> tuple[carla.Vector3D, carla.Location] | None:
        """Extent and pivot offset of a mesh, measured once by spawning it far away."""
        if path in self.sizes:
            return self.sizes[path]
        bp = self.bps.find("static.prop.mesh")
        bp.set_attribute("mesh_path", mesh(path))
        a = self.world.try_spawn_actor(bp, carla.Transform(carla.Location(x=5000, y=5000, z=-200)))
        if a is None:
            return None
        bb = a.bounding_box
        a.destroy()
        self.sizes[path] = (bb.extent, bb.location)
        return self.sizes[path]

    def _place(self, bp: carla.ActorBlueprint, t: carla.Transform) -> carla.Actor | None:
        """Spawn scenery in place. (Meshes from static.prop.mesh cannot be moved after spawning: set_transform leaves
        them where they were created, so they must be spawned at their final pose.)"""
        a = self.world.try_spawn_actor(bp, t)
        if a is None:
            self.refused += 1
            return None
        self.actors.append(a.id)
        return a

    def _spawn_mesh(self, path: str, centre: carla.Location, yaw: float) -> int | None:
        size = self._size(path)
        if size is None:
            return None
        _, off = size
        r = math.radians(yaw)
        # place the mesh so that its bounding-box centre (not its pivot) lands on `centre`
        ox, oy = off.x * math.cos(r) - off.y * math.sin(r), off.x * math.sin(r) + off.y * math.cos(r)
        bp = self.bps.find("static.prop.mesh")
        bp.set_attribute("mesh_path", mesh(path))
        bp.set_attribute("role_name", "scene")
        loc = carla.Location(centre.x - ox, centre.y - oy, centre.z)
        a = self._place(bp, carla.Transform(loc, carla.Rotation(yaw=yaw)))
        return a.id if a else None

    def _spawn_scaled(self, path: str, scale: float, loc: carla.Location, yaw: float) -> bool:
        bp = self.bps.find("static.prop.mesh")
        bp.set_attribute("mesh_path", mesh(path))
        bp.set_attribute("scale", str(scale))
        bp.set_attribute("role_name", "scene")
        return self._place(bp, carla.Transform(loc, carla.Rotation(yaw=yaw))) is not None

    # ---- ground and sidewalks
    def ground(self, arms: list[dict]) -> int:
        """Concrete ground just below the road surface everywhere around the junction, and raised sidewalk strips
        (15 cm kerb) along both sides of every arm, their inner edge on the road's outer edge."""
        size = self._size(PAVING)
        if size is None:
            log.warning("paving mesh not found; no ground")
            return 0
        ext, _ = size
        sx, sy = 2 * ext.x, 2 * ext.y
        cx, cy = self._centre
        n = 0
        reach = ARM_LENGTH + 40.0
        top = -0.03                                    # just below the road, which draws on top
        z = top - ext.z
        x = cx - reach
        while x < cx + reach:
            y = cy - reach
            while y < cy + reach:
                n += self._spawn_scaled(PAVING, 1.0, carla.Location(x + sx / 2, y + sy / 2, z), 0.0)
                y += sy
            x += sx
        # sidewalk strips
        along, across, thick = sx * SIDEWALK_SCALE, sy * SIDEWALK_SCALE, 2 * ext.z * SIDEWALK_SCALE
        for arm in arms:
            b = math.radians(arm["bearing"])
            ux, uy = math.cos(b), math.sin(b)
            nx, ny = -uy, ux
            for side in (-1, 1):
                lat = arm["half"] + across / 2.0
                s = JUNCTION_CLEAR - 6.0
                while s < reach:
                    c = carla.Location(cx + ux * (s + along / 2) + nx * lat * side,
                                       cy + uy * (s + along / 2) + ny * lat * side, KERB_H - thick / 2.0)
                    n += self._spawn_scaled(PAVING, SIDEWALK_SCALE, c, arm["bearing"])
                    s += along
        return n

    def _spawn_prop(self, name: str, loc: carla.Location, yaw: float) -> bool:
        bp = self.bps.filter(name)
        if not bp:
            return False
        bp = bp[0]
        if bp.has_attribute("role_name"):
            bp.set_attribute("role_name", "scene")
        return self._place(bp, carla.Transform(loc, carla.Rotation(yaw=yaw))) is not None

    # ---- buildings
    def buildings(self, arms: list[dict]) -> int:
        n = 0
        cx, cy = self._centre
        for arm in arms:
            b = math.radians(arm["bearing"])
            ux, uy = math.cos(b), math.sin(b)          # along the arm
            nx, ny = -uy, ux                           # across it
            for side in (-1, 1):
                s = JUNCTION_CLEAR
                while s < ARM_LENGTH:
                    path = self.rng.choice(BUILDINGS)
                    size = self._size(path)
                    if size is None:
                        s += 10
                        continue
                    ext, _ = size
                    # long side along the street
                    along, depth = (ext.x, ext.y) if ext.x >= ext.y else (ext.y, ext.x)
                    yaw = arm["bearing"] + (0 if ext.x >= ext.y else 90)
                    s_c = s + along
                    lat = arm["half"] + SIDEWALK_W + SETBACK + depth
                    x, y = cx + ux * s_c + nx * lat * side, cy + uy * s_c + ny * lat * side
                    if self._spawn_mesh(path, carla.Location(x, y, 0.0), yaw):
                        n += 1
                    s = s_c + along + self.rng.uniform(3.0, 8.0)
        return n

    # ---- sidewalk furniture
    def street_furniture(self, arms: list[dict]) -> int:
        n = 0
        cx, cy = self._centre
        for ai, arm in enumerate(arms):
            b = math.radians(arm["bearing"])
            ux, uy = math.cos(b), math.sin(b)
            nx, ny = -uy, ux
            for side in (-1, 1):
                lat_kerb = arm["half"] + 0.8                       # just behind the kerb
                lat_back = arm["half"] + SIDEWALK_W - 0.6          # back of the sidewalk
                facing = arm["bearing"] + (90 if side < 0 else -90)  # towards the road

                def at(s, lat):
                    return carla.Location(cx + ux * s + nx * lat * side, cy + uy * s + ny * lat * side, KERB_H)

                s = JUNCTION_CLEAR + 6
                k = 0
                while s < ARM_LENGTH:
                    if k % 2 == 0 and self._spawn_mesh(STREETLIGHT, at(s, lat_kerb), facing + 180):
                        n += 1
                    elif self._spawn_prop("static.prop.cypresstree", at(s, lat_back), 0):
                        n += 1
                    if k % 5 == 2:
                        item = self.rng.choice(["static.prop.bench01", "static.prop.trashcan01", "static.prop.plantpot01",
                                                "static.prop.advertisement", "static.prop.kiosk_01"])
                        n += self._spawn_prop(item, at(s + 6, lat_back), facing)
                    s += 15
                    k += 1
            # one bus stop per arm, near the junction on the outbound side
            bx = arm["half"] + SIDEWALK_W - 1.2
            n += self._spawn_prop("static.prop.busstop", carla.Location(cx + ux * 60 + nx * bx, cy + uy * 60 + ny * bx, KERB_H),
                                  arm["bearing"] + 90)
            n += self._spawn_prop("static.prop.streetsign01",
                                  carla.Location(cx + ux * 26 - nx * (arm["half"] + 1.0), cy + uy * 26 - ny * (arm["half"] + 1.0), KERB_H),
                                  arm["bearing"] - 90)
        return n
