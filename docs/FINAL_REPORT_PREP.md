# FYP-1 final report: verification, gap analysis and update plan (29 Nov 2026)

Checked against the FYP-1 mid report (`Projects/F26_095_i230707_i230739_i230800.pdf`, 90 pages), the repository at
`main` = `origin/main` (`3aa2009`) plus the documentation updates of 29 Nov, and fresh runs of the tests and
measurements. The official FAST-NUCES final-report guideline has not been provided yet: section 6 follows the mid
report's chapter structure and must be re-checked against the guideline. Evidence files: [evidence/EVIDENCE_INDEX.md](evidence/EVIDENCE_INDEX.md).

## 1. Completed and verified

| Item | Verified by |
|---|---|
| ByteTrack tracking with persistent ids (real videos and CARLA) | `tracking_scores.md` (7 of 7 passes); CARLA runs: ids unique per frame, 2-3.6 % id changes |
| Ambulance confirmation (3-of-8 vote, mean p ≥ 0.70) | `config.live.yaml`; tests `test_tc03_*` |
| Safe priority: yellow + all-red always, conflicting approaches red, minimum green kept | `test_yellow_and_all_red_are_always_honoured`, `test_random_fuzz_never_violates_safety`, `test_priority_green_keeps_its_minimum_*`; CARLA runs (4 approaches, 0-6 s to green) |
| Signal-output conflict monitor with fail-safe flashing | `test_signals.py` (9 tests); 0 faults in the J1 180 s watch |
| Green corridor (implemented, evaluated, off by default) | RESULTS.md; `sumo_live.py` |
| Fair recovery (implemented, evaluated, off by default: no rule beat "no recovery") | RESULTS.md Sections 3, 3.2; `test_fr10_*` (4 tests) |
| Fairness-aware MARL, 120 episodes, held-out evaluation | `marl/training_log.csv`, `marl_heldout.csv`; result: car wait −0.23 s vs adaptive, 95th percentile +1.43 s (worse), so adaptive stays the default |
| FastAPI backend, WebSocket, authentication (off by default for demos) | `test_security.py` (11 tests) |
| MQTT bridge (off by default) | `backend/app/comms/mqtt_bridge.py`, `test_runtime.py` |
| Dashboard linked to the live system (camera junction and SUMO) | checked in the browser: tables match the backend API within one snapshot |
| Detector test-split evaluation | `eval_test_v5_img128/summary.md`: acc 98.0 %, F1 0.950 |
| 1 400 held-out SUMO runs, baselines fixed-time / actuated / fixed+preempt | `heldout/run_manifest.csv` |
| Exit criterion 1: scripted ambulance → logged preemption → recovery | `evidence/scripted_scenario_20261129.txt` (PASS) |
| CARLA co-simulation, SUMO primary, lock-step | 0.00 m position error, 20 of 20 lights |
| Real pipeline on CARLA cameras, scored against CARLA ground truth | `evidence/carla_validation_20261129/` |
| 3D views (network, junction, camera viewpoints) | built and checked in the browser; no automated tests |
| Signal-aware simulated cameras (stop at red, queues, leave through the junction) | `test_sim_source.py` (5 tests), `j1_red_light_watch.txt` (0 runners) |
| Video → SUMO (exit criterion 2), in simulation | CARLA camera frames → pipeline → SUMO priority: 8 of 9 ambulances in two seeds, 0 false triggers (`evidence/carla_e2e_20261129/`) |
| CARLA ambulance recognition | `cls_v6_carla`: CARLA test recall 4.8 % → 99.8 % (`Projects/runs/eval_carla_s13_*`) |
| Tests | 84 of 84: 80 in WSL + 4 GPU tests on Windows |

## 2. Incomplete or not demonstrated

| Item | Status |
|---|---|
| Exit criterion 2: real-time operation | Met only at 0.25x simulated time on one laptop GPU; at 0.5x the detector fell ~10 s behind and no confirmation was used |
| CARLA classifier generality | One ambulance model, four fixed camera positions: the 99.8 % CARLA test result is optimistic; on the real test split `cls_v6_carla` is slightly worse (F1 0.942 vs 0.950), so the live junction keeps `cls_v5_img128` |
| Direction gating on the real camera junction | The live pipeline confirms ambulances anywhere in the frame; on a two-way road it would request priority for an ambulance driving away (shown in CARLA: 8 false triggers without the gate). Gate added for the CARLA path only |
| Live-pipeline latency (26 ms median) | Not verified: no log kept; re-measured 73.7 ms median on battery under load; needs a mains-power measurement |
| ~45 ms per frame | An estimate (`cls_v4-2`, per-stage timings), not an end-to-end measurement |
| Fair recovery benefit | Not shown: no rule improved the longest or 95th-percentile wait; off by default |
| MARL better than the heuristic | Not shown on the 95th-percentile wait; adaptive is the default controller |
| Congestion in CARLA | Not exercised (`cross_signal` peaks at 3-4 stopped vehicles under MARL) |
| CARLA stability | Crashed twice between runs; mitigated, cause not confirmed |
| Dataset licence notes | "pending" in report chapter 3 |
| Source-level data split | Partly: no exact duplicates train/test, 134 same-class near duplicates (3.6 %) remain |
| Real hardware (controller driver, field test, lane calibration at a junction) | Software side done; hardware out of FYP-1 scope |
| Automated tests for dashboard, `cosim/`, 3D views | None |
| Repository layout in the report (vision, comm folders) | `vision/` and `comm/` are empty; the code is in `backend/app/vision`, `backend/app/comms` |

## 3. Requirement status

| ID / item | Status | Evidence |
|---|---|---|
| Plan: ByteTrack tracking | Done | `vision/live.py`; `tracking_scores.md`; `test_live_pipeline.py` (5) |
| Plan: route-aware preemption, safe transitions, corridor | Done (corridor off by default after evaluation) | `test_controller.py` (12); RESULTS.md |
| Plan: fairness-aware MARL + recovery | Done as implemented and evaluated; no benefit over the heuristic on fairness | RESULTS.md; `marl_heldout.csv` |
| Plan: FastAPI + MQTT + dashboard | Done | `test_security.py`, `test_runtime.py`; browser checks |
| Plan: test-split evaluation, latency, baselines | Done, except latency (estimate only; live figure unverified) | `eval_test_v5_img128/`; `heldout/` |
| FR-01 video or simulated input | Done | `test_runtime.py` |
| FR-02 class, confidence, boxes | Done | `test_live_pipeline.py` |
| FR-03 log confidence + timestamp | Done | `test_eventlog.py` (3) |
| FR-04 phase, queue, wait, ambulance approach | Done | `test_fr04_zone_*`, `test_lanes.py` (5) |
| FR-05 missing / stale detections safe | Done | `test_tc03_*` (2) |
| FR-06 phases, min / max green | Done | `test_controller.py` |
| FR-07 empty green ended early, safely | Done | `test_tc04_*` (3) |
| FR-08 priority for a confirmed ambulance | Done | `test_ambulance_gets_green_others_red` |
| FR-09 log preemption to recovery | Done | `scripted_scenario` PASS, `test_eventlog.py` |
| FR-10 recovery uses queue and wait | Done (off by default) | `test_fr10_*` (4) |
| FR-11 comparison with fixed-time and adaptive | Done | 1 400 runs |
| FR-12 export metrics + configuration | Done | `run_manifest.csv` |
| NFR safety | Done | randomized safety test, conflict monitor |
| NFR performance | Partly: controller and SUMO timings measured; perception latency only estimated / unverified | `performance.md`; latency re-check |
| NFR security | Done for local use; off by default | `test_security.py`, `docs/DEPLOYMENT.md` |
| NFR reproducibility | Done | `run_manifest.csv`, `requirements.lock.txt`, `test_tc10_*` |
| NFR portability | Done (Windows + WSL) | test logs |
| Exit criterion 1 | Met | `scripted_scenario_20261129.txt` |
| Exit criterion 2 | Met in simulation (0.25x, CARLA video, CARLA-tuned classifier) | `evidence/carla_e2e_20261129/SUMMARY.md`, `tests/test_carla_vision.py` |

## 4. Verified results and their evidence

| Result | Value | Evidence | Note |
|---|---|---|---|
| Test-split accuracy | 98.0 % | `Projects/runs/eval_test_v5_img128/summary.md` | 3 721 images; majority baseline 79.4 % |
| F1 | 0.950 | same | precision 96.5 %, recall 93.5 % |
| Detection latency | ~45 ms | `Projects/runs/eval_test/summary.md` | estimate, `cls_v4-2`; same estimate for `cls_v5_img128` 86.1 ms (battery) |
| Live pipeline latency | 26 ms claimed; 73.7 ms re-measured | `tracking_out/latency_check_20261129/` | not comparable (battery, load); redo |
| Held-out SUMO runs | 1 400 | `sumo/results/heldout/run_manifest.csv` | seeds 6-10 |
| Ambulance passes | 7 of 7 | `Projects/tracking_out/tracking_scores.md` | 6 false events; leave-one-out 7 of 7, 11 false events |
| MARL episodes | 120 | `marl/training_log.csv` | |
| Tests | 80 (WSL) + 4 (Windows) = 84 | `docs/evidence/pytest_*_20261129.txt` | "76" was the WSL count before the CARLA-vision tests |
| CARLA detection vs ground truth | P 0.75-0.85, R 0.54-0.66 | `evidence/carla_validation_20261129/` | 3 runs, 6 806 frames |
| CARLA ambulance, live classifier | 2 of 208 and 0 of 332 frames confirmed | same | domain gap |
| CARLA classifier `cls_v6_carla` | CARLA test: acc 99.7 %, F1 0.997; real test: acc 97.7 %, F1 0.942 | `Projects/runs/eval_carla_s13_v6_carla/`, `eval_test_v6_carla/` | split by run (seeds 11/12/13) |
| Video → SUMO priority | before 0 of 9; after 8 of 9 (seeds 21, 22), 0 false triggers, lag 0.5-2.0 s | `evidence/carla_e2e_20261129/SUMMARY.md` | 0.25x speed |

## 5. Missing evidence

See [evidence/EVIDENCE_INDEX.md](evidence/EVIDENCE_INDEX.md) section 3 (15 captures) and section 2 (diagrams to
update). In short: no screenshot of anything exists in the repository; the architecture diagram still shows
Iteration 2 as planned; the signed meeting log covers only the mid report.

## 6. Chapter-by-chapter update plan (mid-report structure; re-check against the official guideline)

| Part | Update |
|---|---|
| Front matter (abstract, executive summary) | Rewrite for the final state: Iteration 2 delivered, results, exit criterion 2 met in simulation (0.25x, CARLA video) |
| 1 Introduction | Objectives and module table (1.1): change "Iteration 2" statuses to the verified ones; keep "Not shown" for recovery benefit and MARL fairness |
| 2 Research | Add CARLA / co-simulation and domain gap only if cited sources are added (no new references without sources) |
| 3 Feedback and iteration plan | Progress against plan (3.7): all rows; deviations (3.8): recovery and corridor off by default, MARL not default, exit criterion 2, CARLA added beyond plan; dataset licence notes |
| 4 Requirements | Status column of FR-01-FR-12 and NFRs from section 3; traceability table |
| 5 System design | New architecture figure (signals module, CARLA co-simulation, 3D views, the video → SUMO path from the CARLA cameras); design evolution 5.5 |
| 6 Iteration 1 | Unchanged except the repository-structure figure (vision / comm folders) |
| 7 Iteration 2 (`docs/latex/chapter7_iteration2.tex`) | Fix "All 45 automated tests pass" → 84; latency paragraph: say estimate, add the re-measurement; add CARLA co-simulation, 3D views, signal-aware simulated cameras, the video → SUMO path (classifier fine-tuning, direction gate, end-to-end runs), exit-criteria table |
| 8 Testing | Test levels, 80 tests by file, TC-01-TC-10 results, CARLA validation, defects found and fixed (short-green, J1 starvation, detector after CARLA restart) |
| 9 Development evidence | Commit history to `3aa2009`, individual contributions (needs team input), tools incl. AI-assisted development, risks |
| 10 FYP-2 plan | Real-time video → SUMO (faster inference / fewer frames), direction gate for the real camera junction, more CARLA ambulance models and camera positions, latency on mains, field test, hardware driver, fairness |
| Conclusion | Rewrite |
| Appendices | Test cases (TC-01-TC-10 with results), repository evidence (commits), diagrams (updated), meeting log (updated, signed) |

## 7. Decisions and open items (29 Nov 2026)

Answered:
* Report format: the FAST-NUCES LaTeX template in `Projects/F26_FYP1_Mid_Report_LaTex_complete/` (`fast-nuces-bs.cls`). The mid report was written in Word.
* Exit criterion 2: integration completed (option A) and documented above, with its limits.
* Screenshots: captured from the running application (`evidence/EVIDENCE_INDEX.md` section 3).

Later, from the team: individual contributions, the updated signed meeting log, the latency measurement on mains power.
