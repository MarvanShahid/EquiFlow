| run | classifier | speed | ambulances | confirmed by CARLA cameras | given priority | false triggers | frame-to-decision lag | outbound suppressed |
|---|---|---|---|---|---|---|---|---|
| pilot_0.5x_medium_cls_v5_img128 | cls_v5_img128 | 0.5x medium | 9 | 0 | 0 | 0 | - | n/a |
| before_cls_v5_img128 | cls_v5_img128 | 0.25x high | 9 | 0 | 0 | 1 | 1.0-1.0 s | n/a |
| after_cls_v6_carla_no_direction_gate | cls_v6_carla | 0.25x high | 9 | 7 | 7 | 8 | 0.5-2.0 s | n/a |
| after_cls_v6_carla | cls_v6_carla | 0.25x high | 9 | 8 | 8 | 0 | 0.5-2.0 s | 137 |
| after_cls_v6_carla_seed22 | cls_v6_carla | 0.25x high | 9 | 8 | 8 | 0 | 0.5-2.0 s | 316 |

Scored by `cosim/e2e_summary.py` (one rule for every run). Per-ambulance tables: the `.json` files.

* Setup: `cross_signal`, EquiFlow MARL, a run started with `carla: true, vision: "carla"`, 8 ambulances dispatched
  (2 per approach, 60 s apart) plus one in the route file; SUMO ground truth = SUMO's ambulance within 120 m of the
  stop line on the approach. A confirmation counts for an ambulance when it is on that approach and made on a camera
  frame from that time (decision time - measured lag, ±1 s); otherwise it is a false trigger.
* `pilot_0.5x_...`: at 0.5x speed the detector (58.8 ms per frame, ~17 frames/s) falls ~10 simulated seconds behind
  four cameras at 10 fps, so even its 3 confirmations arrived after the 2 s limit and were not used. All later runs
  use 0.25x speed (10 frames/s needed).
* `before_...`: the live classifier (`cls_v5_img128`). Its single confirmation was on the right ambulance (West) and
  led to its priority green, but it was made 0.5 s before the ambulance came within 120 m, so the strict rule counts
  it as a false trigger.
* `after_..._no_direction_gate`: the CARLA-tuned classifier without the direction gate. All 8 false triggers were
  real ambulances leaving the junction, seen by the camera of the arm they left on.
* `after_...` (seeds 21 and 22): CARLA-tuned classifier + direction gate (`cosim/detect.py`, `APPROACH_DY`). The
  missed ambulance was South in seed 21 (it stood 2.0 s at red) and West in seed 22 (it met red, then green, and
  did not stop). Confirmation to priority green 0-5.5 s; most ambulances were confirmed while their approach was
  already green or turning green.
