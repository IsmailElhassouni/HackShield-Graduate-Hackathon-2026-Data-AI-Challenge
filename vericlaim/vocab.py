"""Bilingual (FR/EN) vocabulary used to map free text to vehicle zones,
incident perils and severity. Kept in one place so every specialist agent
interprets text the same way."""

from __future__ import annotations

import re
import unicodedata

# Longest phrases first so "portiere avant gauche" wins over "avant".
ZONE_PHRASES: list[tuple[str, str]] = [
    ("portiere avant gauche", "left_side"),
    ("portiere arriere gauche", "left_side"),
    ("aile avant gauche", "left_side"),
    ("aile arriere gauche", "left_side"),
    ("portiere avant droite", "right_side"),
    ("aile avant droite", "right_side"),
    ("pare-chocs avant", "front"),
    ("pare chocs avant", "front"),
    ("front bumper", "front"),
    ("pare-chocs arriere", "rear"),
    ("rear bumper", "rear"),
    ("left side", "left_side"),
    ("right side", "right_side"),
    ("cote gauche", "left_side"),
    ("cote droit", "right_side"),
    ("lateral", "side"),
    ("side", "side"),
    ("gauche", "left_side"),
    ("left", "left_side"),
    ("droite", "right_side"),
    ("right", "right_side"),
    ("front", "front"),
    ("avant", "front"),
    ("capot", "front"),
    ("bonnet", "front"),
    ("rear", "rear"),
    ("arriere", "rear"),
    ("coffre", "rear"),
    ("trunk", "rear"),
    ("engine", "engine"),
    ("moteur", "engine"),
    ("gearbox", "engine"),
    ("boite de vitesse", "engine"),
    ("windscreen", "glass"),
    ("windshield", "glass"),
    ("pare-brise", "glass"),
    ("glass", "glass"),
    ("vitre", "glass"),
    ("roof", "roof"),
    ("toit", "roof"),
]

BODY_ZONES = {"left_side", "right_side", "side", "front", "rear", "roof"}

PERIL_KEYWORDS: dict[str, list[str]] = {
    "collision": ["collision", "impact", "choc", "crash", "accident", "accrochage"],
    "mechanical_failure": ["mechanical", "mecanique", "engine failure", "panne", "breakdown", "moteur"],
    "glass": ["glass", "windscreen", "windshield", "pare-brise", "bris de glace", "vitre"],
    "theft": ["theft", "stolen", "vol", "vole"],
    "fire": ["fire", "incendie"],
    "natural_event": ["hail", "grele", "flood", "inondation", "storm", "tempete"],
}

# Which policy coverage would pay for a given peril.
PERIL_TO_COVERAGE = {
    "collision": "collision_damage",
    "glass": "glass",
    "theft": "theft",
}

SEVERITY_WORDS = {
    "severe": ["major", "severe", "heavy", "important", "majeur", "grave", "totaled", "destroyed"],
    "minor": ["minor", "light", "low speed", "small", "scratch", "leger", "rayure", "faible vitesse"],
}

HEDGING_WORDS = ["alleged", "allegedly", "supposedly", "unknown circumstances", "pretendu", "suppose", "inconnu"]
UNWITNESSED_WORDS = ["overnight", "during the night", "pendant la nuit", "unattended", "no witness", "sans temoin"]

SEVERITY_RANK = {"none": 0, "minor": 1, "moderate": 2, "severe": 3}


def fold(text: str) -> str:
    """Lower-case and strip accents for robust matching."""
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def zones_in(text: str) -> list[str]:
    """Return the vehicle zones mentioned in text (phrase-level, de-duplicated)."""
    t = f" {fold(text)} "
    found: list[str] = []
    for phrase, zone in ZONE_PHRASES:
        pattern = r"(?<![a-z])" + re.escape(phrase) + r"(?![a-z])"
        if re.search(pattern, t):
            t = re.sub(pattern, " ", t)  # consume so sub-phrases do not double count
            if zone not in found:
                found.append(zone)
    # "side" + "left_side" collapse to the more specific one.
    if "side" in found and ({"left_side", "right_side"} & set(found)):
        found.remove("side")
    return found


def zones_overlap(a: list[str], b: list[str]) -> bool | None:
    """True/False when both lists carry zones, None when either is unknown."""
    if not a or not b:
        return None
    def expand(z: str) -> set[str]:
        return {"left_side", "right_side", "side"} if z == "side" else {z, "side"} if z in {"left_side", "right_side"} else {z}
    sa = set().union(*(expand(z) for z in a))
    sb = set().union(*(expand(z) for z in b))
    return bool(sa & sb)


def perils_in(text: str) -> list[str]:
    t = fold(text)
    return [p for p, words in PERIL_KEYWORDS.items() if any(w in t for w in words)]


def declared_severity(text: str) -> str | None:
    t = fold(text)
    for level, words in SEVERITY_WORDS.items():
        if any(re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", t) for w in words):
            return level
    return None


def words_present(text: str, words: list[str]) -> list[str]:
    t = fold(text)
    return [w for w in words if w in t]


def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", fold(text)).strip("-")
    return s or "item"
