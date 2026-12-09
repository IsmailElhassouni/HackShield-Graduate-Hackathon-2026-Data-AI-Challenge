"""Probe known weaknesses with small synthetic inputs; writes results/failure-modes.json.

Each probe states the correct answer, the system's answer, and whether they agree.
Run:  python scripts/probe_failure_modes.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw  # noqa: E402

from vericlaim.agents.document_agent import parse_estimate  # noqa: E402
from vericlaim.agents.image_agent import analyse_raster  # noqa: E402
from vericlaim import vocab  # noqa: E402


def red_car_no_damage(path: Path) -> None:
    im = Image.new("RGB", (800, 500), (225, 232, 236))
    d = ImageDraw.Draw(im)
    d.rectangle([150, 150, 650, 400], fill=(200, 30, 35))  # an intact red car body
    d.ellipse([200, 360, 300, 460], fill=(30, 30, 30))
    d.ellipse([500, 360, 600, 460], fill=(30, 30, 30))
    im.save(path)


def grey_car_dent(path: Path) -> None:
    im = Image.new("RGB", (800, 500), (225, 232, 236))
    d = ImageDraw.Draw(im)
    d.rectangle([150, 150, 650, 400], fill=(150, 155, 160))
    d.ellipse([350, 220, 450, 300], fill=(110, 112, 118))  # a dent rendered as a shadow, no red
    im.save(path)


def main() -> None:
    probes = []
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "red.png"
        red_car_no_damage(p)
        r = analyse_raster(p)
        probes.append({"probe": "Intact red car photo (raster)", "expected": "no damage",
                       "got": "damage detected" if r["damage_detected"] else "no damage",
                       "kind": "false positive" if r["damage_detected"] else "ok"})
        p = Path(tmp) / "dent.png"
        grey_car_dent(p)
        r = analyse_raster(p)
        probes.append({"probe": "Grey car with a dent, no red (raster)", "expected": "damage",
                       "got": "damage detected" if r["damage_detected"] else "no damage",
                       "kind": "ok" if r["damage_detected"] else "false negative"})

    est = parse_estimate("Devis de reparation\nTotal : 1.850,00 €\nDate : 18/11/2026\nZone: portiere avant gauche")
    probes.append({"probe": "Estimate with '1.850,00 €' and dd/mm/yyyy date", "expected": "1850.0 / 2026-11-18",
                   "got": f"{est.get('amount_eur')} / {est.get('estimate_date')}",
                   "kind": "ok" if est.get("amount_eur") == 1850.0 and est.get("estimate_date") == "2026-11-18" else "extraction error"})
    est = parse_estimate("Repair quote\nAmount due: EUR 1,850.00\nIssued on November 18, 2026")
    probes.append({"probe": "English quote 'Amount due: EUR 1,850.00', date in words", "expected": "1850.0 / 2026-11-18",
                   "got": f"{est.get('amount_eur')} / {est.get('estimate_date')}",
                   "kind": "ok" if est.get("amount_eur") == 1850.0 and est.get("estimate_date") == "2026-11-18" else "extraction error"})
    z = vocab.zones_in("Choc arriere sur le hayon")
    probes.append({"probe": "French description 'Choc arriere sur le hayon'", "expected": "rear",
                   "got": ", ".join(z) or "none", "kind": "ok" if z == ["rear"] else "extraction error"})
    z = vocab.zones_in("Hit the passenger door")
    probes.append({"probe": "'Hit the passenger door' (side not named)", "expected": "side",
                   "got": ", ".join(z) or "none", "kind": "ok" if z else "extraction error"})

    out = Path(__file__).resolve().parent.parent / "results" / "failure-modes.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(probes, indent=2), encoding="utf-8")
    for pr in probes:
        print(f"{pr['kind']:>17}: {pr['probe']} -> {pr['got']} (expected {pr['expected']})")


if __name__ == "__main__":
    main()
