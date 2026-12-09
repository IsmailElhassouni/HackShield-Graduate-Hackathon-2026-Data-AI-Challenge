"""Evaluate the raster image agent on VehiDE (optional; dataset not in the repo).

Download VehiDE yourself (see data/vehide/README.md), then:
    python scripts/eval_vehide.py --root data/vehide --limit 500

What is measured (VehiDE contains only damaged vehicles, with VIA polygons):
  * damage detection recall: share of images where the agent reports damage;
  * localisation hit rate: share of detected images whose red-mask centroid
    falls inside the union bounding box of the annotated regions;
  * quality-gate rejection rate and latency per image.
There are no undamaged images, so precision / false-positive rate cannot be
measured on VehiDE alone; the report states this limit.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vericlaim.agents.image_agent import analyse_raster  # noqa: E402


def load_annotations(root: Path) -> dict[str, list[tuple[float, float, float, float]]]:
    boxes: dict[str, list] = {}
    for ann in sorted(root.rglob("*via*annos*.json")):
        data = json.loads(ann.read_text(encoding="utf-8"))
        items = data.values() if isinstance(data, dict) else data
        for item in items:
            name = item.get("name") or item.get("filename")
            regions = item.get("regions", [])
            if isinstance(regions, dict):
                regions = list(regions.values())
            for r in regions:
                shape = r.get("shape_attributes", r)
                xs, ys = shape.get("all_x") or shape.get("all_points_x"), shape.get("all_y") or shape.get("all_points_y")
                if name and xs and ys:
                    boxes.setdefault(name, []).append((min(xs), min(ys), max(xs), max(ys)))
    return boxes


def red_centroid(path: Path) -> tuple[float, float] | None:
    from PIL import Image
    import colorsys
    with Image.open(path) as im:
        im = im.convert("RGB")
        w, h = im.size
        small = im.resize((128, max(1, int(128 * h / w))))
        sw, sh = small.size
        pts = [(i % sw, i // sw) for i, (r, g, b) in enumerate(small.getdata())
               if (lambda hsv: (hsv[0] < 0.04 or hsv[0] > 0.96) and hsv[1] > 0.55 and hsv[2] > 0.35)(
                   colorsys.rgb_to_hsv(r / 255, g / 255, b / 255))]
    if not pts:
        return None
    return statistics.mean(p[0] for p in pts) * w / sw, statistics.mean(p[1] for p in pts) * h / sh


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="data/vehide")
    ap.add_argument("--limit", type=int, default=500)
    ap.add_argument("--out", default="results/vehide-eval.json")
    args = ap.parse_args()
    root = Path(args.root)
    boxes = load_annotations(root)
    if not boxes:
        print(f"No VIA annotation file found under {root}. Download VehiDE first (data/vehide/README.md).")
        return 1
    images = {p.name: p for p in root.rglob("*") if p.suffix.lower() in {".jpg", ".jpeg", ".png"}}
    names = [n for n in sorted(boxes) if n in images][: args.limit]
    detected = hits = rejected = 0
    lat = []
    for n in names:
        t0 = time.perf_counter()
        try:
            info = analyse_raster(images[n])
        except Exception:
            rejected += 1
            continue
        finally:
            lat.append((time.perf_counter() - t0) * 1000)
        if info["damage_detected"]:
            detected += 1
            c = red_centroid(images[n])
            bs = boxes[n]
            box = (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))
            if c and box[0] <= c[0] <= box[2] and box[1] <= c[1] <= box[3]:
                hits += 1
    evaluated = len(names) - rejected
    result = {
        "images": len(names), "rejected_by_quality_gate": rejected,
        "damage_detection_recall": round(detected / evaluated, 3) if evaluated else None,
        "localisation_hit_rate": round(hits / detected, 3) if detected else None,
        "latency_ms_mean": round(statistics.mean(lat), 1) if lat else None,
        "note": "VehiDE has no undamaged images: precision cannot be measured here.",
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
