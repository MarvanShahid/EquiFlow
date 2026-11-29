# Evidence index for the FYP-1 final report (29 Nov 2026)

Every item points to a file in the repository. "Missing" items do not exist yet and have to be captured; nothing
in this list is a placeholder for a result.

## 1. Results and logs (available)

| Evidence | File | What it shows |
|---|---|---|
| Classifier on the test split | `Projects/runs/eval_test_v5_img128/summary.md`, `metrics.json`, `errors.csv` | acc 98.0 %, precision 96.5 %, recall 93.5 %, F1 0.950, 3 721 images (768 ambulance) |
| Mid-report classifier on the test split | `Projects/runs/eval_test/summary.md` | `cls_v4-2`: 97.7 % / 95.7 % / 92.8 % / F1 0.942; per-stage latency (source of the ~45 ms estimate) |
| Classifier training | `Projects/runs/cls_v5_img128/results.png`, `results.csv`, `confusion_matrix.png`, `confusion_matrix_normalized.png`, `val_batch*_pred.jpg` | training curves, validation confusion matrix, sample predictions |
| Tracking on 12 real videos | `Projects/tracking_out/tracking_scores.md`, `Projects/tracking_out/<video>/tracked.mp4` (14 annotated videos), `events.csv` | 7 of 7 passes, 6 false events, latency 0.94 s mean |
| Live pipeline latency re-measured | `Projects/tracking_out/latency_check_20261129/` (`frames.csv`, `session.json`, `events.csv`) | median 73.7 ms on battery with other load; 7 confirmations |
| SUMO held-out evaluation | `sumo/results/heldout/run_manifest.csv` (1 400 runs), `summary_stats.csv`, `paired.csv`, `fairness_by_run.csv`, `RESULTS_TABLES.md` | controller comparison, seeds 6-10 |
| Robustness / stress | `sumo/results/robustness.csv`, `sumo/results/stress/` | camera miss / false-alarm sweep, 40 ambulances per hour |
| Performance | `sumo/results/performance.md`, `performance.csv` | controller tick, MARL decision time, SUMO speed |
| Plots (PNG + PDF) | `docs/figures/fig_main_comparison`, `fig_by_demand`, `fig_fairness`, `fig_ablation`, `fig_robustness`, `fig_marl_training` | used in report chapter 7 |
| MARL training | `marl/training_log.csv` (120 episodes), `marl/weights/marl_policy.npz`, `docs/figures/fig_marl_training.png` | training curve and weights |
| Backend tests | `docs/evidence/pytest_backend_20261129.txt` (80 passed, WSL), `pytest_gpu_compat_windows_20261129.txt` (4 passed) | 84 of 84 |
| CARLA classifier | `Projects/runs/cls_v6_carla/` (training), `eval_carla_s13_v5_img128/`, `eval_carla_s13_v6_carla/`, `eval_test_v6_carla/` | CARLA test recall 4.8 % → 99.8 %; real test F1 0.950 → 0.942 |
| Exit criterion 2 (video → SUMO) | `docs/evidence/carla_e2e_20261129/SUMMARY.md` + 5 run files | 8 of 9 ambulances confirmed and given priority, 0 false triggers, in two seeds |
| Exit criterion 1 | `docs/evidence/scripted_scenario_20261129.txt`, `scenario_events_20261129.csv`, `scenario_episodes_20261129.csv` (copies; `backend/logs/` is git-ignored) | PASS: 2 preemptions, detection → green → cleared → recovery |
| CARLA validation | `docs/evidence/carla_validation_20261129/` (3 runs + scripts) | provenance, P/R vs CARLA ground truth, ByteTrack ids, ambulance priority |
| Red-light behaviour (J1) | `docs/evidence/carla_validation_20261129/j1_red_light_watch.txt`, `j1_priority_watch.txt` | 0 red-light runners in 78 samples; 14 greens in 180 s, longest wait 38 s |
| Git history | `docs/evidence/git_history_20261129.txt` | 15 commits, authors, dates |
| Dataset | `Projects/split_report.md`, `Projects/crops_manifest.csv` | splits, duplicates check |

## 2. Diagrams (sources available, content out of date)

| Diagram | Source | Needs |
|---|---|---|
| Architecture (mid-report Fig 5.1 / E.2) | `Projects/FYP_additional_diagram/latex_assets/fig_architecture.svg` and the TikZ in the LaTeX report | recolour: Iteration 2 items are now done; add the signal-output / conflict-monitor module, the CARLA co-simulation (bridge, cameras, detector) and the 3D dashboard views; add the video → SUMO path (detector → /api/sumo/detections → junction controller) |
| Activity, sequence, DFD, domain model | `latex_assets/fig_activity.svg`, `fig_sequence.svg`, `fig_dfd.svg`, `fig_domain_model.drawio` | check against the code (recovery off by default, corridor off by default, 3-of-8 vote) |
| Controller state machine (E.1) | TikZ in the LaTeX report | add the fail-safe flashing state of the conflict monitor |
| Use case diagram (4.1) | `Projects/traffic_control_use_case_diagram.drawio` | add "view 3D / CARLA view" if the report claims it |

## 3. Screenshots

Captured 29 Nov 2026 from the running system (`docs/figures/screenshots/`, 1600 px wide, headless Chrome):

| File | Shows |
|---|---|
| `dash_overview.png`, `dash_intersections.png`, `dash_lanes.png`, `dash_emergency.png`, `dash_marl.png`, `dash_reports.png`, `dash_logs.png`, `dash_settings.png`, `dash_cameras.png` | dashboard pages with live data |
| `dash_live_3d.png` | Live Traffic: 3D junction plan, 3D camera views, per-approach table (queues on red) |
| `dash_signals.png` | Traffic Signals: J1 holding West green for an ambulance; safety chain (conflict monitor, watchdog, fail-safe latch) |
| `dash_sim_3d.png` | Simulation: run configuration incl. "Priority from CARLA cameras", 3D network map, junction panel, virtual cameras |
| `dash_carla.png` | 3D View (CARLA) during a vision-`carla` run: CARLA overview, four annotated feeds (two confirmed ambulances), scores, "priority comes from these CARLA cameras" |
| `carla_overview.jpg` | CARLA's render of the junction (ambulance on the North arm) |
| `carla_camera_ambulance_North.jpg`, `carla_camera_{North,East,South,West}.jpg` | annotated CARLA approach frames (confirmed ambulance in red, p 1.00) |
| `track_confirm_test1.png`, `track_confirm_test12.png` | real video: confirmed ambulance (red) among tracked vehicles (green, track ids) |
| `track_false_event_test5.png` | real video: a false confirmation (car with bright brake lights, heavy traffic) |

Still missing:
1. Login page: authentication is off in the demo config; switch it on (`docs/DEPLOYMENT.md`) to capture it.
2. 2D views (Live Traffic plan in 2D, Simulation map in 2D): switch the view toggle and capture.
3. `sumo-gui` on a junction during a priority run (replaces mid-report Fig 6.1); needs SUMO's GUI in WSL.
4. GitHub contributors / commit graph (team decision).
5. Updated signed meeting log (team).
6. Updated architecture diagram (section 2).

## 4. Measurements still to redo

* Live pipeline latency on **mains power** with nothing else running: `python Projects/field_record.py videos/test1.mp4 --name latency_mains --no-video`. Until then quote the per-stage estimate and say it is an estimate.
