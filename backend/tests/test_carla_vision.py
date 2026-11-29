"""Vision 'carla': SUMO's camera junction takes its ambulance decision from the real pipeline on the CARLA cameras
(cosim/detect.py --drive-signals -> POST /api/sumo/detections). The end-to-end path needs CARLA and is checked by
runs (docs/evidence); these tests cover the backend's side of it."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.bus import EventBus  # noqa: E402
from app.config import AppConfig  # noqa: E402
from app.sumo_live import CARLA_STALE_S, SUMO_DIR, SumoLive  # noqa: E402

GEO = {"tls": [{"id": "C", "approaches": [{"id": a} for a in ("North", "East", "South", "West")]}]}


def carla_run() -> SumoLive:
    s = SumoLive(AppConfig(), EventBus())
    s.state, s.run, s.geometry = "running", {"vision": "carla", "carla": True}, GEO
    return s


def test_detections_are_refused_without_a_carla_vision_run():
    s = SumoLive(AppConfig(), EventBus())
    with pytest.raises(RuntimeError):
        s.external_detection("North", 1, 0.9, 10.0)
    s.state, s.run, s.geometry = "running", {"vision": "virtual"}, GEO
    with pytest.raises(RuntimeError):
        s.external_detection("North", 1, 0.9, 10.0)


def test_unknown_approach_is_refused_and_the_newest_detection_is_kept():
    s = carla_run()
    with pytest.raises(ValueError):
        s.external_detection("Up", 1, 0.9, 10.0)
    assert s.external_detection("North", 7, 0.9, 10.0)["tls"] == "C"      # default: the camera junction
    s.external_detection("North", 7, 0.8, 9.0)                            # older frame, arrives late
    assert s._ext[("C", "North")]["sim_time"] == 10.0
    s.external_detection("North", 7, 0.95, 10.5)
    assert s._ext[("C", "North")]["sim_time"] == 10.5
    assert s.ext_stats["received"] == 3


def test_a_recent_confirmation_counts_once_announced_and_a_stale_one_does_not():
    s = carla_run()
    s.external_detection("East", 42, 0.9, 20.0)
    announced: set = set()
    assert s._carla_present("C", "East", 20.4, announced)
    assert s._carla_present("C", "East", 20.6, announced)
    det = [e for e in s.events if e["type"] == "ambulance_detected"]
    assert len(det) == 1 and det[0]["source"] == "carla_camera" and det[0]["track_id"] == 42
    assert det[0]["lag_s"] == pytest.approx(0.4)
    assert not s._carla_present("C", "East", 20.0 + CARLA_STALE_S + 0.1, announced)   # nothing newer arrived
    assert not s._carla_present("C", "West", 20.4, announced)                          # nothing on West
    assert s.status()["carla_vision"]["ambulances_announced"] == 1


@pytest.mark.skipif(not (SumoLive(AppConfig(), EventBus()).available
                         and (SUMO_DIR / "networks" / "cross_signal_fixed.net.xml").is_file()),
                    reason="SUMO or the built networks are not available")
def test_carla_vision_needs_a_carla_mirrored_equiflow_run():
    s = SumoLive(AppConfig(), EventBus())
    with pytest.raises(ValueError):
        s.start("cross_signal", carla=False, vision="carla")
    with pytest.raises(ValueError):
        s.start("cross_signal", controller="fixed", carla=True, vision="carla")
    with pytest.raises(ValueError):
        s.start("cross_signal", vision="camera")
