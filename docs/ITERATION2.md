# Iteration 2: tracking, control, integration and evaluation

Status of every item the FYP-1 mid-report promised (requirements Table 4.2-4.5, test cases Table 7.1,
deliverables Section 9.8), with the code, the evidence and the command that reproduces it.
Results and their discussion: [RESULTS.md](RESULTS.md). Report chapter: [latex/chapter7_iteration2.tex](latex/chapter7_iteration2.tex).

## Functional requirements

| ID | Requirement | Status | Code | Evidence |
|---|---|---|---|---|
| FR-01 | Video or simulated detection input | Done | `backend/app/vision/`, `POST /api/ambulances/events` | `tests/test_runtime.py` |
| FR-02 | Class, confidence, boxes | Done | `vision/live.py` | `tests/test_live_pipeline.py` |
| FR-03 | Log confidence + timestamp | Done | `app/eventlog.py` (CSV per run in `backend/logs/`) | `tests/test_eventlog.py` |
| FR-04 | Phase, queue, wait, ambulance approach | Done | SUMO: per-group queues; cameras: approach polygons (`zones:` in config) count vehicles inside and report stationary ones as the queue | `test_fr04_zone_...` |
| FR-05 | Missing / stale detections handled safely | Done | 5-of-8 vote (live config with `cls_v5_img128`: 3-of-8 and mean p >= 0.70, re-tuned below), 4 s release, 60 s fail-safe, external events older than 2 s rejected (`preempt.stale_s`) | `test_tc03_...` |
| FR-06 | Configurable phases, min/max green | Done | `config.yaml` | `tests/test_controller.py` |
| FR-07 | End an empty green early, safely | Done | gap-out in `controllers/intersection.py` (after 5 s, only if another approach has demand, never during priority, full yellow + all-red) | `test_tc04_...` (3 tests) |
| FR-08 | Priority for a confirmed ambulance | Done | `controllers/intersection.py` | `tests/test_controller.py` |
| FR-09 | Log preemption start, clearance, recovery | Done | event log + `scripts/preempt_report.py` | `scripts/scripted_scenario.py` (PASS) |
| FR-10 | Recovery uses queue and wait | Done | longest wait first, green sized to queue (2 s per vehicle, 5-30 s), empty approaches skipped | `test_fr10_...` (2 tests) |
| FR-11 | Compare with fixed-time and adaptive | Done | `sumo/run_matrix.py` | `sumo/results/heldout/` (1 400 runs) |
| FR-12 | Export metrics + configuration | Done | `run_manifest.csv`: full config, software versions, git commit, MARL weights hash per run | `sumo/results/heldout/run_manifest.csv` |

## Test cases (mid-report Table 7.1)

| Test | Status | Where |
|---|---|---|
| TC-01 / TC-02 detector on labelled test images | Done: pipeline model `cls_v5_img128` on the test split: acc 98.0%, precision 96.5%, recall 93.5%, F1 0.950, false alarms 0.9% (threshold 0.5). Mid-report model `cls_v4-2`: 97.7% / 95.7% / 92.8% / 0.942 | `Projects/runs/eval_test_v5_img128/`, `runs/eval_test/` |
| TC-03 stale event | Pass | `tests/test_requirements.py` |
| TC-04 empty approach during green | Pass | `tests/test_requirements.py` |
| TC-05 ambulance at red | Pass | `tests/test_controller.py` |
| TC-06 ambulance passes, recovery starts | Pass | `scripts/scripted_scenario.py`, `tests/test_eventlog.py` |
| TC-07 long wait served | Pass | `tests/test_controller.py` (90 s guard) |
| TC-08 conflicting phase request | Pass | randomized safety test in `tests/test_controller.py` |
| TC-09 baseline run | Pass | `sumo/results/heldout/` |
| TC-10 same seed, same result | Pass | `tests/test_sumo.py::test_tc10_...` |

**45 automated tests, all passing** (Linux / Python 3.10, and WSL Ubuntu / Python 3.14 with SUMO 1.28; on this laptop's Windows side Smart App Control blocks SUMO's `geos_c.dll`, so the 3 SUMO tests run in WSL).

## Acceptance criteria (Table 4.5)

| Area | Status |
|---|---|
| Dataset documented, no duplicates across splits | Done: `Projects/split_report.md`, `crops_manifest.csv` (32 593 crops). Test split has no exact duplicates of train; 134 same-class near duplicates (3.6%). Removed: 4 mislabelled `- Copy` files in val/ambulance and 35 duplicate `- Copy` files in train. 19 same-label exact duplicates remain in val |
| Detection on test split, precision/recall/F1, errors | Done: `Projects/runs/eval_test_v5_img128/` (pipeline model), `runs/eval_test/` (`cls_v4-2`, threshold 0.5) and `runs/eval_test_r95/` (threshold 0.051 chosen on val for 95% recall: test recall 95.7%, precision 87.7%) |
| Safety tests | Done |
| Scripted emergency trip logged | Done |
| Recovery interval and waiting-time distribution recorded | Done: `recovery_s_mean`, p50/p95/p99/max wait, share > 60 s, worst approach, Jain index per run |
| 3+ repeatable runs per scenario | Done: 5 seeds (6-10) per network x demand x controller |
| Reproducible by another member | Done: `run_manifest.csv`, `backend/requirements.lock.txt`, one command per step |

## Non-functional requirements

| | Status |
|---|---|
| Safety | Tested (randomized: never two non-red lamps; yellow and all-red always honoured) |
| Performance | `sumo/results/performance.md`: controller tick ~1 µs, MARL decision ~24 µs; 1 h of SUMO in ~3 s. RTX 4050 laptop: vehicle detector 27.7 ms per 1280 px frame, classifier 1.7 ms per crop (batch 16, `cls_v4-2`); full pipeline ~45 ms per frame with 10 vehicles (`runs/eval_test/summary.md`). Measured back to back on battery power, `cls_v5_img128` (128 px) costs 2.3 ms per crop vs 2.0-2.3 ms for `cls_v4-2`: no real difference |
| Security | Operator / viewer keys (environment or SHA-256 hash in config), short-lived signed session tokens, protected reads incl. WebSocket and video, per-IP lockout and write rate limit, security headers + HSTS behind TLS, audit events; `server.public` refuses an unsafe Internet deployment (`app/security.py`, docs/DEPLOYMENT.md). Off by default for local demos |
| Reproducibility | Pinned versions in `backend/requirements.lock.txt`; seeds, config and versions saved per run |
| Portability | Tests pass on Linux and Windows |

## Evaluation (mid-report Chapter 7)

| Promise | Where |
|---|---|
| Held-out scenarios for learned policies (7.5) | Seeds 6-10 for every controller; MARL trained on 1-5. `marl_heldout.csv` also splits trained vs unseen network/demand |
| Mean and variation across seeds (7.1) | Mean, SD and 95% CI: `summary_stats.csv`; paired differences on identical runs: `paired.csv` |
| Emergency-only preemption baseline (7.2) | `fixed+preempt` |
| No-recovery comparison on max / high-percentile wait (1.9) | Three recovery rules against none, in normal traffic and a 40-ambulance-per-hour stress test: none helps, so recovery is off by default (RESULTS.md Sections 3, 3.2) |
| Sensitivity analysis (7.6) | 4 demand levels + an emergency stress scenario; camera miss / false-alarm sweep for both the 5-of-8 and the live 3-of-8 vote `results/robustness.csv` |
| Plots | `docs/figures/` (PNG + PDF), from `sumo/make_plots.py` |
| Failure-case analysis | `RESULTS.md` Section 7 |
| Tracking on real video | `Projects/tracking_out/tracking_scores.md` (`cls_v5_img128`, re-tuned votes): all 12 available videos (test7 has no source video and is not scored); **7 of 7 ambulance passes detected**, 6 false events, mean confirmation 0.94 s after the window starts. Leave-one-video-out estimate: 7 of 7, 11 false events. With `cls_v4-2` (`tracking_scores_cls_v4-2.md`): 6 of 7, 13 false events, 0.26 s |
| Recall improvement (mid-report 6.10, 7.7) | `train_cls_v5.py --compare`, val split (below) |

## Classifier runs on the GPU (RTX 4050 laptop, cleaned crops, val split)

All runs: yolo26n-cls, 30 epochs, batch 128. `cls_v4-2` is the mid-report model (trained before the
duplicate clean-up); `cls_v5_base` repeats its settings on the cleaned data.

| run | change | PR-AUC | recall@0.5 | precision@0.5 | F1@0.5 |
|---|---|---|---|---|---|
| cls_v4-2 | mid-report model | 0.973 | 0.918 | 0.956 | 0.937 |
| cls_v5_base | same settings, cleaned data | 0.975 | 0.918 | 0.945 | 0.931 |
| cls_v5_img128 | input 128 px | **0.979** | 0.928 | 0.950 | **0.939** |
| cls_v5_os2 | ambulance crops x2 | 0.975 | **0.937** | 0.928 | 0.933 |

Val recall of `cls_v4-2` rose from 91.0% to 91.8% after removing the 4 mislabelled copies (all 4 had been
counted as missed ambulances).

`cls_v5_img128` was chosen on val and then run once on the test split, where it beats `cls_v4-2` on every
metric (above). It is now the pipeline model: `Projects/track_pipeline.py`, `ambulance_4way_monitor.py`,
`eval_detector.py` defaults and `backend/config.live.yaml` (`cls_imgsz: 128`).

With the old voting thresholds (tuned for `cls_v4-2`: `TH_FRAME` 0.6, `MEAN_MIN` 0.65, 5 of 8 votes) it halved
false events on the real videos (13 -> 6) but detected one pass fewer (5 of 7).

### Re-tuning the voting thresholds (`Projects/tune_tracking.py`)

`tune_tracking.py dump` records every track's per-frame ambulance probability once (GPU);
`tune_tracking.py sweep` replays track_pipeline.py's voting rule offline for 360 settings
(`TH_FRAME` 0.30-0.75, `MEAN_MIN` 0.40-0.80, K 3-6 of M 8). The replay reproduces the pipeline's
confirmations exactly on all 12 videos at the old setting. Results: `Projects/tracking_out/tune/tune.md`, `sweep.csv`.

| setting | TH_FRAME | MEAN_MIN | K of M | passes detected | false events | mean latency |
|---|---|---|---|---|---|---|
| old | 0.6 | 0.65 | 5 of 8 | 5 of 7 | 6 | 0.99 s |
| **new** | 0.6 | **0.70** | **3 of 8** | **7 of 7** | 6 | 0.94 s |

K is what matters: every K = 3 setting with `MEAN_MIN` 0.70-0.75 detects 7 of 7 with 6 false events, whatever
`TH_FRAME` is (0.30-0.75); K = 4 or 5 detect 5 of 7. `TH_FRAME` stays at 0.6 and `MEAN_MIN` 0.70 is inside that
range, not at its edge. Applied in `track_pipeline.py`, `ambulance_4way_monitor.py` and `backend/config.live.yaml`
(the backend's built-in default stays 5 of 8). The re-run of the real pipeline gives the same numbers.

The same videos choose and score the setting, so the in-sample 7 of 7 is optimistic. Leave-one-video-out (setting
chosen on the other 11 videos, scored on the held-out one) gives 7 of 7 passes and 11 false events: when test5 is
held out, the setting chosen without it is looser and fires 8 times on test5. Remaining false events: test5
(3, confirmed clip with no ambulance), test12 (2, at 76.6 s, 1.4 s before the labelled pass) and test4 (1).

Environment note (this laptop): Windows Smart App Control blocks torchvision's CUDA extension, so torch is
2.14.1+cu126 and torchvision 0.29.1+cpu. `backend/app/vision/gpu_compat.py` (also imported by the GPU scripts in
`Projects/` through `Projects/gpu_compat.py`) then registers Ultralytics' own `TorchNMS.nms` as the CUDA NMS kernel,
and falls back to ByteTrack's SciPy assignment if `lap` is blocked too; on a normal installation it changes
nothing. Smart App Control blocked `lap` during the first runs and allowed it later: the tracking scores are
identical with either (7 of 7 passes, 6 false events on all 12 videos).

**GPU live demo (backend, `config.live.yaml`, `device: 0`):** works on this laptop. One feed runs the full
pipeline (YOLO26s + ByteTrack + `cls_v5_img128` + 3-of-8 vote) at a median 26 ms per frame (~38 fps, test1.mp4,
the same confirmations as `track_pipeline.py`); the backend starts in live mode with all four video feeds.

Ground truth: `test5` checked, it has no ambulance, so its confirmations are real false events. `test7` has no
source video and was removed from `ground_truth.csv`.

## Iteration 2b: controller improvements identified by the evaluation

Every item below was tuned on seeds 1-2 and evaluated on the held-out seeds 6-10 (1 400 runs, re-run for every
controller, plus 180 stress-test runs). Full numbers: [RESULTS.md](RESULTS.md) Sections 2-5.

| Open item | What was done | Result (held-out) |
|---|---|---|
| Heavy-traffic controller / per-vehicle green extension | Actuated-style extension in `IntersectionController`: a base green keeps going while its approach is still the busiest, up to 45 s, while no other queued approach has waited 30 s; never during priority or recovery (`preempt.extend*`) | Car wait −1.33 s (better in 95% of runs) and 95th percentile −1.16 s; no significant cost on the longest wait |
| Heavy-traffic 95th-percentile gap | Waiting-time weight 0.3 in the adaptive controller (`sumo.controller_params.wait_weight`) and the 30 s extension wait cap (was 0.1 / 40 s) | Heavy-demand p95 gap to actuated +0.33 ± 2.87 s, not significant (Iteration 2: +1.68 s); longest wait −4.35 s vs the first settings |
| Approach-level fairness for vehicles delayed by priority | New metric: ordinary vehicles stopped while a real ambulance is on another approach of the junction (`sumo_live.amb_affected`, `affected_*` columns) | EquiFlow 19.6 s; fixed + priority 25.2 s; fixed-time 36.2 s; actuated 12.4 s (never holds anyone) |
| Fair recovery: stress test and redesign | `emergency` demand (~40 ambulances per hour); new `recovery_mode: order` (re-order only, base controller sizes the greens) | No rule beats having no recovery; re-order removes the harm (n.s. differences) but adds no benefit. **Recovery off by default** (`preempt.recovery: false`) |
| More selective green corridor | `sumo.corridor_mode: just_in_time` | 4.3 s less wait for held vehicles than the old rule, but no corridor is better still and ambulances are no faster with one. **Corridor off by default** (`sumo.corridor: false`) |
| MARL reward and training | Reward also charges halted vehicles that have waited > 20 s; retrained from scratch for 120 episodes with the final junction settings | Car wait −0.23 s vs adaptive (better); 95th percentile still +1.43 s (worse). Adaptive stays the default |
| Camera-error sweep with the live 3-of-8 vote | `run_robustness.py --k 3 --mean-min 0.70` beside 5 of 8 | 3 of 8 with mean ≥ 0.70 gives fewer false priority runs (0-4 vs 8-20 per hour at 20% false frames) |

Final EquiFlow against actuated (paired, held-out): car wait −2.00 ± 0.61 s, worst approach −2.32 s; 95th
percentile, longest wait and Jain index statistically level; ambulance travel −10.1 s.

Tests: 3 new ones for green extension and 2 for re-order recovery (`tests/test_requirements.py`), 4 for the GPU compatibility module (`tests/test_gpu_compat.py`; they need ultralytics and run on their own, since `test_live_pipeline.py` swaps in a stand-in ultralytics), 49 in total.

SUMO on this laptop: Windows Smart App Control blocks SUMO's `geos_c.dll`, so SUMO runs in WSL Ubuntu
(`~/equiflow-venv` with `backend/requirements.lock.txt`).

## Toward deployment: signal output, lane queues, authentication, field testing

Software-side work for the items that were out of reach of a simulation-only prototype. Each needs real
hardware, a real junction or a real server to finish; what is done and what is left is stated per item.

| Item | Done | Still needs |
|---|---|---|
| Real signal control | `backend/app/signals/`: driver interface (`none`, `simulated` field controller with fault injection), an independent conflict monitor (conflicting greens, skipped / short yellow, short all-red, flicker, watchdog in its own thread, commanded vs read-back mismatch) that latches all-red flashing; operator reset only when the hardware reads back all-red; `GET/POST /api/signals/{id}/output[/reset]`. 9 tests, incl. one simulated hour of the real controller with zero monitor trips | A driver for the actual controller (e.g. NTCIP), hardware-in-the-loop on a bench, the traffic authority's approval |
| Calibrated lane-level queues | `backend/app/vision/lanes.py`: per-lane polygons + stop line, ground homography from 4 measured points, per-lane vehicles / queued / queue length in metres in the live pipeline and the API snapshot; `Projects/calibrate_lanes.py` (click, or command line; `--check` draws a 5 m grid). 6 tests | A calibration and hand-count validation at a real junction |
| Authentication for Internet deployment | See Non-functional requirements above; dashboard login (`components/LoginGate.tsx`) keeps only a session token. 11 tests + an end-to-end check against a running backend (15 of 15) | A server, a domain and TLS certificates (Caddy / nginx config in docs/DEPLOYMENT.md) |
| Live traffic testing | Shadow-mode procedure with acceptance criteria ([FIELD_TEST.md](FIELD_TEST.md)); `Projects/field_record.py` records any camera with the live pipeline into the scorer's format (checked on test1.mp4: same 7 confirmations as `track_pipeline.py`, 27 ms per frame) | Permission, a camera at a junction, hours of recording with a manual ambulance log |

Tests (at the time of this section): 73 in the backend in total: 69 pass in WSL with SUMO, and the 4 GPU-compatibility tests pass when run on their own on the GPU laptop. Latest count (29 Nov 2026): 84, see the end of the Iteration 2c section.

## Iteration 2c (29 Nov 2026): CARLA co-simulation, 3D views, signal-aware simulated cameras

Evidence for this section: [evidence/carla_validation_20261129/](evidence/carla_validation_20261129/) (scripts and
their raw output), [cosim/README.md](../cosim/README.md) (sync and detection tables), commits `655d343` and `3aa2009`.

### CARLA 3D co-simulation (`cosim/`)

SUMO stays the traffic simulator and the EquiFlow controller (adaptive or MARL) stays in charge of the signals.
CARLA 0.9.16 mirrors a run started with `carla: true` step for step as SUMO's second TraCI client: the junction is
built from the same SUMO network (netconvert OpenDRIVE, with two fixes so CARLA creates controllable lights), every
SUMO vehicle is spawned and moved to its SUMO pose, and every CARLA light shows the SUMO signal state. Four approach
cameras (plus an instance-segmentation camera each for ground truth) feed `cosim/detect.py`, which runs the
backend's own pipeline (yolo26s + ByteTrack + `cls_v5_img128` + 3-of-8 vote) on every frame and scores it.

| Check | Result | Evidence |
|---|---|---|
| Sync SUMO vs CARLA | position error 0.00 m; 20 of 20 lights match SUMO at every 5 s check | `cosim/README.md` "Verified" |
| Detections come from CARLA frames | annotated feed vs its own CARLA frame: 0.0-3.6 % of pixels differ (the drawn boxes); vs another camera's frame: 23.8-32.3 % | `heavy_traffic_4_ambulances.txt`, `asymmetric_2_ambulances.txt`, section [1] (*) |
| Detection vs CARLA ground truth, IoU ≥ 0.5 | light 1 327 frames P 0.85 R 0.62; heavy 2 263 frames P 0.84 R 0.54; asymmetric 3 216 frames P 0.75 R 0.66 | the three `*.txt` files, section [3] |
| Unmatched detections | 73-83 % of them are real vehicles less than half visible (excluded from the ground truth by the visibility rule); 13 and 26 detections (about 1.4-2 % of all) have no vehicle under them, at the far end of the road (cause not established) | heavy and asymmetric runs, section [3], "false positives by cause" |
| ByteTrack | track ids unique in every frame; id changes 7 of 259, 25 of 693, 21 of 1 058 matches | section [3] |
| CARLA ambulance, vision path | boxed in 84 of 208 and 176 of 332 frames; classifier p mean 0.13 / 0.11; confirmed by the vote in 2 and 0 frames | section [4] |
| Ambulance priority (SUMO side) | from North, East, South (heavy run) and West, South (asymmetric run): confirmation to green 0-6 s, conflicting approaches red, green held until the ambulance passed the stop line | section [4] |

(*) In those two files the heading of section [1] still says "median absolute pixel difference"; the values are
the share of pixels that differ by more than 30 grey levels (the label fix in `validate.py` did not apply).
`light_traffic.txt` used the median metric (1.0 vs 2-4 grey levels), which separates the cameras less clearly.

Limits found:

* **CARLA detections did not drive the signals** (as found on 29 Nov morning; addressed the same day, see "Video to SUMO" below). `detect.py` only reads from the bridge; SUMO's priority comes from
  its virtual cameras (`VirtualCamera` in `sumo_live.py`: the real K-of-M vote on simulated classifier scores); the
  bridge only steps SUMO and reads its state. By design (cosim/README.md), and necessary today: the classifier was
  trained on Pakistani ambulances and scores CARLA's North American ambulance at p ≈ 0.11, below the 0.70 vote.
* **Tracking recall needs frame rate.** Four CARLA cameras at 10 fps and 0.5x speed load the RTX 4050 to its limit;
  with other GPU work (3D browser views) the detector falls behind and skips frames.
* `cross_signal` never queued more than 3-4 stopped vehicles under MARL, even at heavy demand, so congestion was not
  exercised in CARLA.
* CARLA crashed twice between runs (no crash log from this build). The bridge now ticks CARLA at 10 fps between runs
  instead of leaving it in asynchronous mode, exits with a clear message when CARLA is gone, and waits for a freshly
  started CARLA to finish loading; it then survived three runs and two restarts. The original cause is not confirmed.

### 3D views in the dashboard (`dashboard/components/three/`, three.js)

| View | Data | Note |
|---|---|---|
| Simulation / Live Traffic network map: 2D, 3D, CARLA | SUMO geometry and every vehicle of every SUMO frame at its SUMO pose; stop lines coloured by the live signal state | CARLA option only while a run is mirrored |
| Camera junction (J1) plan: 2D, 3D | lamps (incl. flashing fail-safe and emergency lamp) and vehicles from the live snapshot | simulated sources report positions; live camera sources report counts only, shown as count-based queues and labelled so |
| Approach cameras (Live Traffic, Camera Monitoring): backend feed, 3D | the junction rendered from each camera's position | a render, not video; labelled |

### Signal-aware simulated cameras (`backend/app/vision/sim.py`)

Before: simulated cars ignored the signals. Now they follow each other, stop at the stop line on red (on yellow
when they can still stop; decided once when the yellow comes on), queue and pull away on green, so the counts and
queues the controller reads build on red and drain on green. Traffic makes way for an ambulance (it drives between
the lanes and waits only at the stop line). Vehicles that leave the view through the junction are followed on
straight ahead for the 3D view and are not counted. The controller, MARL and safety logic are unchanged.

| Check | Result | Evidence |
|---|---|---|
| No red-light running | 78 samples over 40 s, 0 vehicles crossed on red; queues of 16-17 on red approaches, 0 on green | `j1_red_light_watch.txt` |
| Starvation fixed | first version (ambulance queued behind cars): priority runs 30-33 s, about 85 % of the time in priority, waits up to 113 s. After the fix: 14 greens in 180 s, longest wait 38 s, 0 signal faults | `j1_priority_watch.txt` |
| Unit tests | 5 in `tests/test_sim_source.py` (red queue, green drains, yellow decision, ambulance passes the queue, vehicles leave the counts) | `pytest` |

Note: the demo settings of the simulated cameras (`sim.min_gap_s` 35, `max_gap_s` 80, per approach) send an
ambulance to J1 about every 16 s, so priority runs chain (2 runs with 10 hand-overs in `j1_priority_watch.txt`,
51 s and 67 s long). Each ambulance is served in about 11-12 s. The setting is unchanged.

### Exit criteria (mid report Table 9.2)

| Exit criterion | Status |
|---|---|
| A scripted ambulance scenario triggers and completes a logged preemption with recovery | **Met**: `backend/scripts/scripted_scenario.py` (PASS), event log |
| End-to-end run from video detection to signal action in SUMO | **Met in simulation (29 Nov 2026), with the limits below.** CARLA camera frames → yolo26s + ByteTrack + classifier + 3-of-8 vote (`cosim/detect.py --drive-signals`) → `POST /api/sumo/detections` → SUMO junction controller → priority phase in SUMO, mirrored to the CARLA lights. Two runs (seeds 21 and 22, heavy traffic, 9 ambulances each): **8 of 9 ambulances confirmed by the CARLA cameras and given priority, 0 false triggers**, 0.5-2.0 s from camera frame to SUMO decision. With the live classifier the same run gave 0 of 9. See "Video to SUMO" below. |

Limits of the exit-criterion result: the video is CARLA's rendering, not a real camera; the pipeline keeps up only at
0.25x simulated time on one RTX 4050 laptop (at 0.5x it fell ~10 s behind and no confirmation was used); it needs a
classifier fine-tuned on CARLA's ambulance (`cls_v6_carla`); one junction (`cross_signal`); 1 of 9 ambulances was
missed in each run.

### Video to SUMO: the CARLA vision path

| Part | What | Evidence |
|---|---|---|
| Backend | Run option `vision: "carla"` (needs `carla: true` and EquiFlow); `POST /api/sumo/detections`; for the camera junction the controller's "ambulance present" input comes from these detections (used while ≤ 2 simulated s old) instead of the virtual cameras; vehicle counts, controller, MARL and safety logic unchanged | `backend/app/sumo_live.py` (`external_detection`, `_carla_present`), `sumo_api.py`; `tests/test_carla_vision.py` (4 tests) |
| Detector | `--drive-signals` sends confirmed ambulances from its own thread; `--cls-weights` picks the classifier; a direction gate sends only ambulances moving towards the junction | `cosim/detect.py` |
| Classifier for CARLA | `cls_v6_carla`: `cls_v5_img128` fine-tuned 15 epochs on the real crops + CARLA crops (labels from SUMO, boxes from instance segmentation). Split by run: seed 11 train (787 ambulance / 1 028 other), seed 12 val (499 / 523), seed 13 test (504 / 556) | `cosim/collect_crops.py`, `cosim/build_carla_split.py`, `Projects/crops_carla/`, `Projects/runs/cls_v6_carla/` |
| CARLA test set (seed 13) | `cls_v5_img128`: ambulance recall 4.8 %. `cls_v6_carla`: accuracy 99.7 %, precision 99.6 %, recall 99.8 %, F1 0.997. Optimistic: one ambulance model, the same four camera positions; the held-out seed only brings new traffic | `Projects/runs/eval_carla_s13_v5_img128/`, `eval_carla_s13_v6_carla/` |
| Real test split | `cls_v6_carla`: accuracy 97.7 %, precision 96.2 %, recall 92.3 %, F1 0.942 (`cls_v5_img128`: 98.0 %, 96.5 %, 93.5 %, 0.950). Slightly worse, so the camera junction keeps `cls_v5_img128` | `Projects/runs/eval_test_v6_carla/` |
| End-to-end runs | 5 runs (pilot, before, without direction gate, two after) | `evidence/carla_e2e_20261129/SUMMARY.md` and `.json` |
| Dashboard | Simulation: "Priority from CARLA cameras"; 3D View: what drives priority, with sent / received counts and lag | `screenshots/dash_carla.png` |

Finding for the camera junction: the live pipeline confirms an ambulance anywhere in the frame (the approach zone
only gates counts). On a two-way road a camera would also request priority for an ambulance driving away, as the
CARLA run without the direction gate showed (8 false triggers in 9 passes). The CARLA path now has a direction gate;
the live pipeline is unchanged (its tracking results stand) and needs the same gate, or an approach-zone check,
before use on a two-way road (FYP-2).

### Measurements re-checked on 29 Nov 2026

| Claim | Original evidence | Re-check |
|---|---|---|
| Test split: acc 98.0 %, F1 0.950 | `Projects/runs/eval_test_v5_img128/summary.md` (3 721 images) | matches |
| ~45 ms per frame, 10 vehicles | `Projects/runs/eval_test/summary.md`: an **estimate** (detector 27.7 ms + 10 × 1.71 ms per crop), model `cls_v4-2`, not measured end to end | the same estimate for `cls_v5_img128` (`eval_test_v5_img128/summary.md`, measured on battery) is 86.1 ms |
| Live pipeline median 26 ms per frame (test1.mp4) | no log or result file found; quoted only in this file and RESULTS.md | re-measured with `field_record.py`: median 73.7 ms, p95 128 ms, fastest 25.6 ms (286 frames, laptop on battery, Balanced plan, test suite running at the same time; `Projects/tracking_out/latency_check_20261129/`). 7 confirmations, as documented. Needs a measurement on mains power with nothing else running |
| 1 400 held-out SUMO runs | `sumo/results/heldout/run_manifest.csv` (1 400 rows) | matches |
| 7 of 7 ambulance passes | `Projects/tracking_out/tracking_scores.md` | matches (6 false events; thresholds tuned on the same videos, leave-one-out 7 of 7 with 11 false events) |
| 120 MARL episodes | `marl/training_log.csv` (episodes 1-120) | matches |

### Tests, 29 Nov 2026

84 backend tests, all passing: 80 in WSL with SUMO (`pytest`, 2 min; the GPU-compatibility module is skipped
there because WSL has no ultralytics) and the 4 GPU-compatibility tests on Windows with the GPU stack. Since the
previous count of 73: 2 controller tests for the short-green fix (a priority green keeps its minimum when the
ambulance clears at once), 5 for the signal-aware simulated cameras and 4 for the CARLA vision path
(`test_carla_vision.py`). Logs:
[evidence/pytest_backend_20261129.txt](evidence/pytest_backend_20261129.txt),
[evidence/pytest_gpu_compat_windows_20261129.txt](evidence/pytest_gpu_compat_windows_20261129.txt).
Dashboard: `tsc --noEmit` clean, `next build` succeeds (19 routes). No automated tests exist for the dashboard,
`cosim/` or the 3D views; they were checked by running them (this section).

## Commands for everything else

```bash
cd backend && pytest                                  # 80 in WSL (+4 GPU tests on Windows)
python scripts/scripted_scenario.py                   # exit test (PASS)
cd ../sumo
python run_matrix.py && python aggregate.py           # ~45 min on 2 cores
python benchmark.py && python make_plots.py && python latex_tables.py
```
