# CARLA 3D co-simulation (optional)

SUMO stays EquiFlow's traffic simulator and the EquiFlow controller (adaptive or MARL) stays in charge of the
signals. CARLA only shows the same run in 3D. A SUMO-only run is unchanged: CARLA is used only by a run started
with `carla: true`.

```
backend (WSL)                         cosim/bridge.py (WSL, Python 3.12)          CARLA server (Windows, GPU)
  SUMO  <── TraCI client 1: EquiFlow    ── TraCI client 2 ──>  vehicles + signals ──>  3D junction built from
           controller sets the signals                          (every SUMO step)       the same SUMO network
```

* **Lock-step sync.** A CARLA run starts SUMO with two TraCI client slots (`--num-clients 2`, port
  `sumo.carla_traci_port`, default 8813). The backend steps as client 1, the bridge as client 2, so SUMO advances only
  when both have stepped: every vehicle pose and signal state in CARLA is the one SUMO has at that step.
* **Same junction.** The bridge converts the SUMO network the backend runs (`sumo/networks/<name>_fixed.net.xml`) to
  OpenDRIVE with netconvert (cached in `cosim/maps/`) and has CARLA build roads, lanes, markings and signals from it.
  Left-hand traffic and geometry are those of the evaluation.
* **Signals = EquiFlow's decisions.** netconvert names each OpenDRIVE signal `<tls>_<link index>`, so each CARLA
  traffic light shows exactly one character of the signal state SUMO is showing (`G/g` green, `y` yellow, `r` red).
  CARLA's own light cycle is frozen. Two fixes to netconvert's OpenDRIVE make this work in CARLA 0.9.16 (applied when
  the map is generated): the signals are re-typed from arrow signals (`1000011`, which CARLA keeps as landmarks only)
  to CARLA's traffic light (`1000001`), and the junction gets its `<controller>` reference (without it CARLA builds
  lights with no controller, which ignore `set_state`, and querying their group crashes the server).
* **Vehicles.** Each SUMO vehicle is spawned when it departs (car, motorcycle, bus, truck or ambulance model, with
  siren lights for ambulances) and removed when it arrives. Between two SUMO steps CARLA renders `--substeps` frames,
  moving each vehicle from its previous to its current SUMO pose.

## Requirements

* Windows: CARLA 0.9.16 (`C:\CARLA_0.9.16`), a GPU with 6 GB or more. Windows Smart App Control can block
  `CarlaUE4.exe` the way it blocks SUMO's DLLs.
* WSL: `~/carla-venv` (Python 3.12) with `carla==0.9.16`, `eclipse-sumo`, `traci`, `sumolib`:
  ```bash
  python3 -m venv ~/uv-tool && ~/uv-tool/bin/pip install uv
  ~/uv-tool/bin/uv python install 3.12
  ~/uv-tool/bin/uv venv ~/carla-venv --python 3.12
  ~/uv-tool/bin/uv pip install --python ~/carla-venv/bin/python carla==0.9.16 eclipse-sumo==1.28.0 traci==1.28.0 sumolib==1.28.0
  ```

## Run

1. CARLA (Windows): `C:\CARLA_0.9.16\CarlaUE4.exe -quality-level=Low` (Epic needs more than 6 GB of GPU memory).
2. Backend (WSL), as usual: `backend/run_wsl.sh`.
3. Start a run with CARLA: on the dashboard's Simulation page tick **Mirror in CARLA 3D** and start (or
   `POST /api/sumo/start` with `"carla": true`). The run waits until the bridge joins; Stop works at any time.
4. Bridge (WSL): `~/carla-venv/bin/python cosim/bridge.py --network cross_signal`
   (`--carla-host` defaults to the Windows host as seen from WSL; `--substeps 5` frames per SUMO step).
5. Optional, vision pipeline (Windows, GPU): `python cosim/detect.py`.
6. Dashboard: **3D View (CARLA)** page: the junction in 3D, the four annotated approach feeds and the detection
   scores. Leave it open while you work; it reads the bridge and the detector directly (`NEXT_PUBLIC_CARLA_BRIDGE_URL`,
   `NEXT_PUBLIC_CARLA_DETECT_URL`, default `http://127.0.0.1:8814` / `:8815`). These two local services are not
   behind the backend's sign-in.

The bridge builds the 3D junction once and then follows one CARLA run after another: when a run is stopped or
restarted from the dashboard it removes the run's vehicles and keeps ticking CARLA at 10 frames per second (the window
and the 3D view keep moving; CARLA is not left rendering flat out in asynchronous mode on a GPU it shares with the
detector), and rejoins the next CARLA run on the same network by itself (`--once` exits instead).
A run on another network needs a bridge restarted with that `--network`.

If CARLA itself goes away (window closed, crash), the bridge exits at the end of the run with "the CARLA server is
not responding" instead of waiting with a camera server that has no pictures, and the 3D View page says CARLA has
stopped rendering (the bridge's `GET /status` reports how old CARLA's last overview frame is). Start CARLA, then the
bridge. The bridge waits until a freshly started CARLA has finished loading before it replaces the world (doing it
earlier can hang the server), and `detect.py` follows a restarted CARLA by itself. Ctrl+C or SIGTERM: CARLA is handed back in
asynchronous mode, and SUMO carries on as a normal run.

## Verified (cross_signal, heavy traffic, EquiFlow MARL, 3.5 simulated minutes)

Every 5 s the bridge measures the sync against CARLA's own state and logs it (`check:` lines):

| Check | Result |
|---|---|
| Vehicles in SUMO vs in CARLA | equal at every check (6 to 14 vehicles) |
| CARLA position vs SUMO pose | 0.00 m error |
| Distance from the nearest CARLA lane centre | mean ≤ 0.08 m, max 0.48 m (the map lines up with no offset) |
| CARLA lights showing SUMO's state | 20 of 20 at every check, through green, yellow and all-red |

`--debug-lights` logs every light that differs from SUMO.

## The 3D scene (`cosim/scene.py`)

A world built from OpenDRIVE has road surfaces and signal poles only. The bridge dresses it around the junction
(`--no-scene` keeps the bare map); nothing here touches traffic:

| Element | How |
|---|---|
| Sidewalks with a 15 cm kerb | a sidewalk lane on the kerb side of every road (3D map only; checked: no driving lane moves, 0.0000 m over 1,488 points) and raised paving slabs along every arm |
| Ground | CARLA concrete slabs just below the road surface |
| Lane lines and stop lines | drawn along the boundaries the map defines (solid / 3 m dashes from its road marks); RGB cameras see them |
| Buildings | houses, terraced houses, low apartment blocks and a hotel from CARLA's own content, set back 4 m behind the sidewalks on all four arms |
| Street objects | street lights and cypress trees along the kerb, benches, bins, kiosks, adverts, a bus stop per arm |
| Weather | clear daytime with light haze |

Placement is seeded (the same street every run). Mesh sizes and pivots are measured from CARLA at run time. It
takes about 7 s and about 540 static actors.

Limits: at `-quality-level=Low` CARLA stops drawing mesh props beyond roughly 150 m, so the far ends of the arms show
empty ground from a high viewpoint (street-level and approach cameras are well inside that range). The buildings and
signal gantries are CARLA's (North American / European) models, not Islamabad ones.

## Approach cameras and the vision pipeline (`cosim/cameras.py`, `cosim/detect.py`)

* **Cameras (bridge, WSL).** One RGB camera per inbound approach (North / East / South / West, the backend's names),
  6.5 m above the stop line looking up the approach, 1280 x 720, 90 degrees. Motion blur, bloom and lens flare are
  off: with vehicles moved by `set_transform` every substep, CARLA's motion blur ghosts and washes out the image.
  Next to each sits an instance segmentation camera with the same pose. Frames are buffered in order and served
  with their ground truth on `http://127.0.0.1:8814/frame/<name>?after=<frame>`.
* **Ground truth.** Each SUMO vehicle's true box is the extent of the pixels it really occupies (instance
  segmentation, actor id = G + 256 B), with its SUMO id and type. It counts as visible when at least half of its full
  projected 3D box shows and it is at least the pipeline's minimum box size.
* **Detector (Windows, GPU).** `python cosim/detect.py` runs the backend's own `DirectionTracker` and
  `SharedClassifier` (yolo26s + ByteTrack, cls_v5_img128, 3-of-8 vote, settings from `backend/config.live.yaml`) on
  every frame of every camera, in order. Annotated feeds: `http://localhost:8815/annotated/<name>.mjpg` (class,
  track id, p(ambulance); red = confirmed ambulance; magenta outline = a visible vehicle the pipeline missed).
  Statistics: `http://localhost:8815/stats`.
* By default the detections are for viewing and evaluation; the signals stay under the SUMO-side controller and
  its virtual cameras. With **vision `carla`** (below) they drive ambulance priority.

## Video to SUMO: priority from the CARLA cameras (vision `carla`)

A run started with `"carla": true, "vision": "carla"` (dashboard: tick **Mirror in CARLA 3D** and **Priority from
CARLA cameras**) takes the ambulance decision at the junction the CARLA cameras watch from the real vision pipeline
on the CARLA frames instead of SUMO's virtual cameras:

```
CARLA camera frame -> detect.py (yolo26s + ByteTrack + classifier + 3-of-8 vote) -> confirmed ambulance on approach A
  -> POST /api/sumo/detections {approach, track_id, p, sim_time} -> SUMO junction controller (ambulance present on A)
  -> priority phase with yellow / all-red -> SUMO signal state -> mirrored to the CARLA lights
```

* `detect.py --drive-signals` sends every frame of a confirmed ambulance track, from its own thread.
  `--cls-weights` picks the classifier without changing `backend/config.live.yaml`.
* The backend (`SumoLive.external_detection`, `_carla_present`) uses a confirmation while it is at most
  `CARLA_STALE_S` = 2 simulated seconds older than SUMO's current step (`sim_time` is the SUMO time of the camera
  frame, so the lag between frame and decision is measured), then the controller's own clear-hold applies.
  The first confirmation of a track is logged as `ambulance_detected` with `source: carla_camera` and its lag.
* Only the ambulance decision moves: vehicle counts for the base controller (adaptive or MARL) still come from the
  virtual cameras, and the controller, its safety rules and the MARL policy are unchanged.
* If the detector is not running, the junction gets no ambulance input at all (as with a failed camera); other
  junctions of the network keep their virtual cameras.

The classifier trained on Pakistani ambulances scores CARLA's ambulance very low (see below), so this path needs a
classifier that knows CARLA's ambulance: `cosim/collect_crops.py` cuts labelled crops from the CARLA cameras (label
from SUMO's vehicle type, box from instance segmentation), `cosim/build_carla_split.py` splits them by run (one seed
for train, one for val, one for test) and adds them to the real dataset, and `Projects/train_cls_v5.py` fine-tunes.
`Projects/runs/cls_v6_carla/` is that model; the live camera config keeps `cls_v5_img128`.

```bash
python cosim/detect.py --drive-signals --cls-weights Projects/runs/cls_v6_carla/weights/best.pt      # Windows
python cosim/e2e_carla_priority.py --name e2e_v6 --seed 21 --speed 0.25 --scenario high --every 60 --minutes 9
python cosim/e2e_summary.py docs/evidence/carla_e2e_20261129/*.json
```

Measured (29 Nov 2026, `cross_signal`, heavy traffic, MARL, 0.25x speed, 9 ambulances per run;
`docs/evidence/carla_e2e_20261129/`):

| Classifier | Direction gate | Confirmed by the CARLA cameras | Given priority | False triggers |
|---|---|---|---|---|
| `cls_v5_img128` (live) | - | 0 of 9 | 0 | 1 (the right ambulance, seen before it was within 120 m) |
| `cls_v6_carla` | no | 7 of 9 | 7 | 8 (all ambulances leaving the junction) |
| `cls_v6_carla` | yes (seed 21) | 8 of 9 | 8 | 0 |
| `cls_v6_carla` | yes (seed 22) | 8 of 9 | 8 | 0 |

Camera frame to SUMO decision: 0.5-2.0 s. Real time is out of reach on one laptop GPU: at 0.5x the detector
(~17 frames/s) fell ~10 s behind four 10 fps cameras and no confirmation was used, so these runs use 0.25x.

Run (after steps 1-4 above), with the simulation slowed so the detector keeps up with every frame
(load = camera fps x 4 cameras x simulation speed; about 20 frames/s on an RTX 4050 at 1280 px):
```bash
# backend run: "speed": 0.5 in the start request
~/carla-venv/bin/python cosim/bridge.py --network cross_signal --camera-fps 10      # WSL
python cosim/detect.py                                                               # Windows
```

### Measured (cross_signal, heavy traffic, EquiFlow MARL, 7,352 frames, every frame processed)

| | 5 fps, 1x speed | 10 fps, 0.5x speed |
|---|---|---|
| Precision (IoU >= 0.5) | 0.94 | 0.92 |
| Recall | 0.51 | 0.65 |
| Recall: small / medium / large boxes | 0.57 / 0.50 / 0.48 | 0.70 / 0.78 / 0.52 |
| Mean IoU of matches | 0.79 | 0.84 |
| Class accuracy (COCO class vs SUMO type) | 0.86 | 0.86 |
| Ambulance frames confirmed by the vote / seen | 0 / 126 | 12 / 275 |
| Classifier p(ambulance) on true ambulances, mean | 0.08 | 0.14 |
| Pipeline time per frame | 49 ms | 48 ms |

What the numbers say:

* **Detection is good, tracking limits recall.** Plain yolo26s finds vehicles the pipeline misses; ByteTrack only
  reports confirmed tracks, and at simulated camera rates a vehicle moves far between frames, most of all close to
  the camera (large boxes). Doubling the frame rate raised recall from 0.51 to 0.65. Real cameras run at 25 to 30 fps;
  rendering four CARLA cameras that fast is beyond this GPU.
* **The ambulance classifier does not transfer to CARLA's ambulance.** It was trained on Pakistani ambulances
  (local vans and liveries); CARLA has only a North American Ford ambulance, which it scores at p 0.08 to 0.14, below
  the 0.70 vote threshold. A domain gap, not a pipeline fault. No false ambulance was confirmed at 10 fps (1 frame
  at 5 fps).

### Load on one 6 GB GPU (RTX 4050 laptop)

CARLA (Low quality, four approach cameras with segmentation, a 960 x 540 overview camera) and the detector share the
GPU. Measured at 10 camera fps and 0.5x speed: 44 ms per frame with nothing to watch, 52 ms per frame with the 3D View
page open, no frames skipped. A 1280 x 720 overview camera at 10 fps pushed it to about 100 ms and frames were dropped.

## Limits

* One junction network per bridge (the 3D map is built from it); cross_signal is the one tested.
* At Low quality CARLA draws mesh props only to about 150 m.
* The ambulance classifier's domain gap and the tracker's need for high frame rates (above).
