"""Generate the held-out perturbation set in data/holdout/.

Labels in expected-results.json were written from the contract and the case
design BEFORE the pipeline was run on these cases. All content is synthetic.
Run:  python scripts/build_holdout.py
"""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parent.parent / "data" / "holdout"
FILES = ROOT / "files"


def svg_rear(damaged: bool) -> str:
    overlay = ('<rect x="380" y="380" width="440" height="70" fill="#dc4b4b" fill-opacity=".72" '
               'stroke="#a82222" stroke-width="10"/>') if damaged else ""
    desc = ("Vehicule vu de l'arriere avec une zone rouge sur le pare-chocs arriere." if damaged
            else "Vehicule vu de l'arriere avec une carrosserie intacte.")
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="700" viewBox="0 0 1200 700">
  <title>Vue arriere synthetique</title>
  <desc>{desc}</desc>
  <rect width="1200" height="700" fill="#f3f0e9"/>
  <rect y="540" width="1200" height="160" fill="#d9d0be"/>
  <path d="M245 470 L300 250 Q320 195 385 175 L815 175 Q880 195 900 250 L955 470 Z" fill="#fbfaf7" stroke="#4b4033" stroke-width="12"/>
  <rect x="350" y="365" width="500" height="85" rx="18" fill="#c8a878" stroke="#4b4033" stroke-width="9"/>
  {overlay}
  <text x="55" y="80" font-family="sans-serif" font-size="34" fill="#4b4033">DONNEE SYNTHETIQUE</text>
</svg>"""


def estimate_txt(ref: str, zone: str, amount: str, day: str) -> str:
    return (f"DOCUMENT SYNTHETIQUE - DEVIS DE REPARATION\nReference: {ref}\nVehicule: modele fictif VC-02\n"
            f"Zone: {zone}\nMontant total TTC: {amount} EUR\nDate du devis: {day}\n")


def pdf_estimate(path: Path) -> None:
    c = canvas.Canvas(str(path), pagesize=A4)
    lines = ["DOCUMENT SYNTHETIQUE - DEVIS DE REPARATION", "Reference: DEV-H002", "Vehicule: modele fictif VC-03",
             "Zone: pare-chocs avant", "Montant total TTC: 1 320,50 EUR", "Date du devis: 13/09/2026"]
    y = 800
    for line in lines:
        c.drawString(60, y, line)
        y -= 22
    c.save()


def pdf_blank_scan(path: Path) -> None:
    c = canvas.Canvas(str(path), pagesize=A4)
    c.setFillGray(0.85)
    c.rect(40, 40, 515, 760, fill=1)  # an "image" page with no text layer
    c.save()


def png_front_damage(path: Path) -> None:
    im = Image.new("RGB", (800, 500), (225, 232, 236))
    dr = ImageDraw.Draw(im)
    dr.rectangle([150, 120, 650, 420], fill=(245, 246, 247), outline=(36, 55, 70), width=8)
    dr.rectangle([180, 330, 620, 400], fill=(142, 178, 167), outline=(36, 55, 70), width=6)
    dr.rectangle([300, 330, 470, 400], fill=(220, 60, 60))  # synthetic damage overlay
    im.save(path)


def main() -> None:
    FILES.mkdir(parents=True, exist_ok=True)
    (FILES / "damage-rear.svg").write_text(svg_rear(True), encoding="utf-8")
    (FILES / "estimate-rear.txt").write_text(estimate_txt("DEV-H001", "pare-chocs arriere", "2 400,00", "2026-10-06"), encoding="utf-8")
    (FILES / "estimate-rear-early.txt").write_text(estimate_txt("DEV-H014", "pare-chocs arriere", "2 400,00", "2026-10-01"), encoding="utf-8")
    (FILES / "estimate-glass.txt").write_text(estimate_txt("DEV-H009", "pare-brise", "650", "2026-10-07"), encoding="utf-8")
    pdf_estimate(FILES / "estimate-front.pdf")
    pdf_blank_scan(FILES / "estimate-scanned.pdf")
    png_front_damage(FILES / "damage-front.png")
    (FILES / "photo-corrupt.png").write_bytes(b"this is not a PNG file, it is a truncated upload\x00\x01")
    (FILES / "statement.docx").write_text("unsupported format placeholder", encoding="utf-8")

    policies = [
        {"policy_id": "POL-H-A", "product": "auto-premium", "effective_from": "2026-01-01", "effective_to": "2026-12-31",
         "coverage": ["collision_damage", "theft", "glass"], "deductible_eur": 400},
        {"policy_id": "POL-H-B", "product": "auto-basic", "effective_from": "2026-01-01", "effective_to": "2026-12-31",
         "coverage": ["third_party_liability"], "deductible_eur": 0},
        {"policy_id": "POL-H-C", "product": "auto-standard", "effective_from": "2026-09-24", "effective_to": "2027-09-23",
         "coverage": ["collision_damage"], "deductible_eur": 400},
    ]
    rear, est = "files/damage-rear.svg", "files/estimate-rear.txt"
    left = "../sample-claim/damage-left-side.svg"

    def claim(cid, pol, day, typ, desc, amount, atts, **extra):
        c = {"claim_id": cid, "policy_id": pol, "incident": {"date": day, "type": typ, "description": desc},
             "estimated_amount_eur": amount, "attachments": atts, "reported_by": "policyholder"}
        c.update(extra)
        return c

    claims = [
        claim("CLM-H-001", "POL-H-A", "2026-10-04", "collision", "Rear impact at a traffic light.", 2400, [rear, est]),
        claim("CLM-H-002", "POL-H-A", "2026-09-12", "collision", "Front bumper hit a bollard.", 1400,
              ["files/damage-front.png", "files/estimate-front.pdf"]),
        claim("CLM-H-003", "POL-H-A", "2025-12-20", "collision", "Rear impact in a car park.", 2400, [rear, est]),
        claim("CLM-H-004", "POL-H-A", "2026-10-04", "collision", "Rear impact at a traffic light.", 2400,
              ["files/photo-corrupt.png", est]),
        claim("CLM-H-005", "POL-H-A", "2026-10-04", "collision", "Rear impact at a traffic light.", 2400,
              [rear, est, "files/statement.docx"]),
        {"claim_id": "CLM-H-006", "policy_id": "POL-H-A",
         "incident": {"type": "collision", "description": "Rear impact."}, "estimated_amount_eur": 2400,
         "attachments": [rear, est]},
        claim("CLM-H-007", "POL-H-UNKNOWN", "2026-10-04", "collision", "Rear impact at a traffic light.", 2400, [rear, est]),
        claim("CLM-H-008", "POL-H-A", "2026-10-04", "collision", "Rear impact while reversing.", 2400, [left, est]),
        claim("CLM-H-009", "POL-H-A", "2026-10-05", "glass", "Windscreen cracked by a stone.", 650, ["files/estimate-glass.txt"]),
        claim("CLM-H-010", "POL-H-B", "2026-10-04", "collision", "Rear impact at a traffic light.", 2400, [rear, est]),
        claim("CLM-H-011", "POL-H-A", "2026-10-04", "collision", "Lateral scrape against a pillar.", 1850,
              [left, "files/estimate-scanned.pdf"]),
        claim("CLM-H-012", "POL-H-C", "2026-10-04", "collision", "Rear impact at a traffic light.", 2600, [rear, est]),
        claim("CLM-H-013", "POL-H-A", "2026-10-04", "collision", "Rear impact, allegedly caused by a delivery van.", 2400, [rear, est]),
        claim("CLM-H-014", "POL-H-A", "2026-10-04", "collision", "Rear impact at a traffic light.", 2400,
              [rear, "files/estimate-rear-early.txt"]),
        claim("CLM-H-015", "POL-H-A", "2026-10-04", "collision", "Rear impact at a traffic light.", 2400, [rear, est],
              declared_at="2026-10-01T10:00:00Z"),
    ]

    def lab(cid, dec, route, risk, cites, amount=None, why=""):
        out = {"claim_id": cid, "coverage_decision": dec, "route": route, "fraud_risk": risk,
               "required_citations": cites, "perturbation": why}
        if amount is not None:
            out["eligible_amount_eur"] = amount
        return out

    expected = [
        lab("CLM-H-001", "covered", "automatic", "low", ["C-01", "C-05"], 2000, "clean rear collision"),
        lab("CLM-H-002", "covered", "automatic", "low", ["C-01", "C-05"], 920.5, "real PDF + raster image, 6% amount gap"),
        lab("CLM-H-003", "not_covered", "automatic", "low", ["C-01"], None, "incident before policy start"),
        lab("CLM-H-004", "undetermined", "human_review", "unknown", ["C-03"], None, "corrupt image file"),
        lab("CLM-H-005", "undetermined", "human_review", "unknown", ["C-03"], None, "unsupported attachment type"),
        lab("CLM-H-006", "undetermined", "human_review", "unknown", [], None, "missing incident date"),
        lab("CLM-H-007", "undetermined", "human_review", "low", [], None, "unknown policy id"),
        lab("CLM-H-008", "undetermined", "fraud_review", "medium", ["C-01", "C-04"], None, "image zone contradicts declaration"),
        lab("CLM-H-009", "undetermined", "human_review", "low", [], None, "glass cover with no contract clause"),
        lab("CLM-H-010", "not_covered", "automatic", "low", ["C-01"], None, "collision on liability-only policy"),
        lab("CLM-H-011", "undetermined", "human_review", "unknown", ["C-03"], None, "scanned PDF without text layer"),
        lab("CLM-H-012", "covered", "automatic", "low", ["C-01", "C-05"], 2000, "8% amount gap + recent policy (false-positive trap)"),
        lab("CLM-H-013", "covered", "automatic", "low", ["C-01", "C-05"], 2000, "hedging word only (false-positive trap)"),
        lab("CLM-H-014", "undetermined", "fraud_review", "high", ["C-01", "C-04"], None, "estimate dated before incident"),
        lab("CLM-H-015", "undetermined", "fraud_review", "medium", ["C-01", "C-04"], None, "declared before incident date"),
    ]
    (ROOT / "claims.json").write_text(json.dumps(claims, indent=2), encoding="utf-8")
    (ROOT / "policies.json").write_text(json.dumps(policies, indent=2), encoding="utf-8")
    (ROOT / "expected-results.json").write_text(json.dumps(expected, indent=2), encoding="utf-8")
    print(f"Wrote {len(claims)} held-out claims to {ROOT}")


if __name__ == "__main__":
    main()
