"""Image agent: damage presence, zone and severity from vehicle pictures.

Two analysers:
  * SVG (the synthetic illustrations of the starter kit): the damaged area is
    drawn as a saturated red overlay. The agent finds red shapes geometrically,
    measures their area relative to the vehicle body and derives a severity.
    The view (side/front/rear) and left/right come from the SVG title/desc
    metadata, reported with a lower confidence.
  * Raster (PNG/JPG, e.g. VehiDE photos): quality gate (size, contrast) and a
    colour-anomaly heuristic. It is NOT a trained detector; its confidence is
    capped and it is measured separately by scripts/eval_vehide.py.
"""

from __future__ import annotations

import colorsys
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from ..intake import Attachment
from ..schemas import ErrorState, Evidence
from .. import vocab
from .base import AgentOutput

SVG_NS = "{http://www.w3.org/2000/svg}"
NUM = r"-?\d*\.?\d+(?:e-?\d+)?"


# ----------------------------------------------------------------- geometry
def _hex_to_rgb(value: str) -> tuple[float, float, float] | None:
    value = (value or "").strip().lower()
    m = re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6})", value)
    if not m:
        named = {"red": (1, 0, 0), "crimson": (0.86, 0.08, 0.24), "darkred": (0.55, 0, 0)}
        return named.get(value)
    h = m.group(1)
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def is_damage_colour(value: str) -> bool:
    rgb = _hex_to_rgb(value)
    if rgb is None:
        return False
    h, s, v = colorsys.rgb_to_hsv(*rgb)
    return (h < 0.05 or h > 0.95) and s > 0.45 and v > 0.35


def _path_points(d: str) -> list[tuple[float, float]]:
    """Approximate absolute points of an SVG path (endpoints + control points)."""
    tokens = re.findall(r"[MLHVCSQTAZmlhvcsqtaz]|" + NUM, d)
    pts: list[tuple[float, float]] = []
    x = y = 0.0
    cmd = "M"
    i = 0
    arity = {"M": 2, "L": 2, "T": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "A": 7, "Z": 0}
    while i < len(tokens):
        t = tokens[i]
        if re.fullmatch(r"[A-Za-z]", t):
            cmd = t
            i += 1
            if cmd.upper() == "Z":
                continue
        n = arity[cmd.upper()]
        if n == 0 or i + n > len(tokens):
            i += 1
            continue
        try:
            vals = [float(v) for v in tokens[i:i + n]]
        except ValueError:
            i += 1
            continue
        i += n
        rel = cmd.islower()
        up = cmd.upper()
        if up == "H":
            x = x + vals[0] if rel else vals[0]
        elif up == "V":
            y = y + vals[0] if rel else vals[0]
        elif up == "A":
            x, y = (x + vals[5], y + vals[6]) if rel else (vals[5], vals[6])
        else:
            for k in range(0, n, 2):
                px, py = vals[k], vals[k + 1]
                if rel:
                    px, py = x + px, y + py
                if k < n - 2:
                    pts.append((px, py))
            x, y = (x + vals[-2], y + vals[-1]) if rel else (vals[-2], vals[-1])
        pts.append((x, y))
        if cmd == "m":
            cmd = "l"
        elif cmd == "M":
            cmd = "L"
    return pts


def _bbox(el: ET.Element) -> tuple[float, float, float, float] | None:
    tag = el.tag.replace(SVG_NS, "")
    f = lambda k, d=0.0: float(el.get(k, d))  # noqa: E731
    try:
        if tag == "rect":
            x, y = f("x"), f("y")
            return x, y, x + f("width"), y + f("height")
        if tag == "circle":
            return f("cx") - f("r"), f("cy") - f("r"), f("cx") + f("r"), f("cy") + f("r")
        if tag == "ellipse":
            return f("cx") - f("rx"), f("cy") - f("ry"), f("cx") + f("rx"), f("cy") + f("ry")
        if tag in {"polygon", "polyline"}:
            nums = [float(n) for n in re.findall(NUM, el.get("points", ""))]
            pts = list(zip(nums[::2], nums[1::2]))
        elif tag == "path":
            pts = _path_points(el.get("d", ""))
        else:
            return None
    except ValueError:
        return None
    if not pts:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _area(b: tuple[float, float, float, float]) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def severity_from_ratio(ratio: float) -> str:
    if ratio <= 0:
        return "none"
    if ratio < 0.03:
        return "minor"
    if ratio < 0.15:
        return "moderate"
    return "severe"


# --------------------------------------------------------------------- SVG
def analyse_svg(path: Path) -> dict:
    root = ET.parse(path).getroot()
    vb = [float(v) for v in re.findall(NUM, root.get("viewBox", ""))] or \
         [0, 0, float(re.sub(r"[^\d.]", "", root.get("width", "0")) or 0),
          float(re.sub(r"[^\d.]", "", root.get("height", "0")) or 0)]
    canvas = vb[2] * vb[3] if len(vb) == 4 else 0.0
    meta = " ".join((root.findtext(f"{SVG_NS}{t}") or "") for t in ("title", "desc"))

    damage_boxes, body_boxes = [], []
    for el in root.iter():
        tag = el.tag.replace(SVG_NS, "")
        if tag in {"svg", "title", "desc", "text", "g", "defs"}:
            continue
        box = _bbox(el)
        if box is None:
            continue
        if is_damage_colour(el.get("fill", "")):
            damage_boxes.append(box)
        elif el.get("stroke") and _area(box) < 0.9 * canvas:
            body_boxes.append(box)

    body = max(body_boxes, key=_area) if body_boxes else None
    damage_area = sum(_area(b) for b in damage_boxes)
    ratio = damage_area / _area(body) if body and _area(body) else 0.0
    folded = vocab.fold(meta)
    view = "side" if any(w in folded for w in ["lateral", "cote", "side"]) else \
           "front" if any(w in folded for w in ["avant", "front"]) else \
           "rear" if any(w in folded for w in ["arriere", "rear"]) else "unknown"
    zones = vocab.zones_in(meta) if damage_boxes else []
    if damage_boxes and not zones and view != "unknown":
        zones = [view]
    return {
        "damage_detected": bool(damage_boxes),
        "damage_regions": len(damage_boxes),
        "damage_to_body_ratio": round(ratio, 4),
        "severity": severity_from_ratio(ratio),
        "view": view,
        "zones": zones,
        "method": "svg-geometry (red overlay) + metadata for view/side",
        "metadata_text": meta.strip(),
    }


# ------------------------------------------------------------------ raster
def analyse_raster(path: Path) -> dict:
    from PIL import Image, ImageStat

    with Image.open(path) as im:
        im.verify()
    with Image.open(path) as im:
        im = im.convert("RGB")
        w, h = im.size
        if w < 200 or h < 200:
            raise ValueError(f"resolution too low ({w}x{h})")
        stat = ImageStat.Stat(im.convert("L"))
        if stat.stddev[0] < 8:
            raise ValueError("image is nearly uniform (blank, over/under-exposed)")
        small = im.resize((128, max(1, int(128 * h / w))))
        flat = getattr(small, "get_flattened_data", None)  # Pillow >= 12.1; getdata() is deprecated
        px = list(flat() if flat else small.getdata())
    red = 0
    for r, g, b in px:
        hh, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if (hh < 0.04 or hh > 0.96) and s > 0.55 and v > 0.35:
            red += 1
    ratio = red / len(px)
    return {
        "damage_detected": ratio > 0.01,
        "damage_regions": None,
        "damage_to_body_ratio": round(ratio, 4),
        "severity": severity_from_ratio(ratio) if ratio > 0.01 else "none",
        "view": "unknown",
        "zones": [],
        "method": "raster colour heuristic (not a trained detector)",
        "resolution": [w, h],
    }


def analyse_images(attachments: list[Attachment]) -> AgentOutput:
    result = AgentOutput()
    for att in attachments:
        if att.kind != "image" or not att.usable:
            continue
        stem = vocab.slug(att.path.stem)
        try:
            info = analyse_svg(att.path) if att.path.suffix.lower() == ".svg" else analyse_raster(att.path)
        except Exception as exc:
            msg = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            result.issues.append((ErrorState.LOW_QUALITY, f"{att.ref}: unusable image ({msg})."))
            result.evidences.append(Evidence(
                evidence_id=f"ev-image-{stem}-unusable", source_type="image", source_ref=att.ref,
                claim=f"Image {att.ref} could not be analysed ({msg}).", confidence=1.0,
                attributes={"kind": "attachment_unusable", "modality": "image"}))
            continue

        is_svg = att.path.suffix.lower() == ".svg"
        if info["damage_detected"]:
            where = ", ".join(info["zones"]) or "an undetermined zone"
            text = f"Image {att.ref} shows {info['severity']} damage on {where}."
            conf = 0.9 if is_svg else 0.45
        else:
            text = f"Image {att.ref} ({info['view']} view) shows no notable damage."
            conf = 0.86 if is_svg else 0.4
        result.evidences.append(Evidence(
            evidence_id=f"ev-image-{stem}", source_type="image",
            source_ref=f"{att.ref}#{info['view']}", claim=text, confidence=conf,
            attributes={"kind": "image_damage", **info}))
    return result
