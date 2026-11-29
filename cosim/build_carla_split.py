"""Build the classifier datasets that add CARLA crops (cosim/collect_crops.py) to the real dataset.

The split is by run, never by frame: one CARLA run (seed) goes entirely to train, another to val, a third to test,
so a test crop never shows a vehicle (or a frame) seen in training. The real crops keep their own split
(Projects/crops). Files are hard-linked, not copied, and the real test split is left alone.

    python cosim/build_carla_split.py --train s11 --val s12 --test s13

Writes
  Projects/crops_carla_mix/{train,val}/{ambulance,other_vehicle}   real + CARLA, for training (train_cls_v5.py)
  Projects/crops_carla_mix/test/...                                 the real test split (links), unchanged
  Projects/crops_carla/eval_<tag>/test/{ambulance,other_vehicle}    CARLA-only test set (eval_detector.py --data)
"""
from __future__ import annotations

import argparse
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REAL = ROOT / "Projects" / "crops"
RAW = ROOT / "Projects" / "crops_carla" / "raw"
CLASSES = ("ambulance", "other_vehicle")


def link_all(src: Path, dst: Path) -> int:
    dst.mkdir(parents=True, exist_ok=True)
    n = 0
    for f in src.iterdir():
        if f.is_file() and f.suffix.lower() in (".jpg", ".jpeg", ".png"):
            t = dst / f.name
            if not t.exists():
                try:
                    os.link(f, t)
                except OSError:
                    shutil.copy2(f, t)
            n += 1
    return n


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--train", nargs="+", required=True, help="CARLA run tags for training")
    ap.add_argument("--val", nargs="+", required=True)
    ap.add_argument("--test", nargs="+", required=True)
    a = ap.parse_args()
    assert not (set(a.train) & set(a.val) or set(a.train) & set(a.test) or set(a.val) & set(a.test)), "runs overlap"

    mix = ROOT / "Projects" / "crops_carla_mix"
    if mix.exists():
        shutil.rmtree(mix)
    for split, tags in (("train", a.train), ("val", a.val)):
        for c in CLASSES:
            real = link_all(REAL / split / c, mix / split / c)
            carla = sum(link_all(RAW / t / c, mix / split / c) for t in tags)
            print(f"{split:5} {c:13} real {real:6}  carla {carla:5}")
    for c in CLASSES:
        print(f"test  {c:13} real {link_all(REAL / 'test' / c, mix / 'test' / c):6}  (real test split, unchanged)")
    for t in a.test:
        ev = ROOT / "Projects" / "crops_carla" / f"eval_{t}"
        if ev.exists():
            shutil.rmtree(ev)
        for c in CLASSES:
            print(f"carla test {t} {c:13} {link_all(RAW / t / c, ev / 'test' / c):5}")


if __name__ == "__main__":
    main()
