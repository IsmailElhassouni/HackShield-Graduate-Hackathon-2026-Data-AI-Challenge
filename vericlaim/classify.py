"""Claim-type classification (ARCHITECTURE.md: Validation -> Classification).

Decides which processing chain a claim belongs to: auto, home, liability or
health. Only the auto chain exists in this prototype, so a claim classified
elsewhere, or with conflicting signals, is not decided automatically: it goes
to a human with the `invalid_input` state (unsupported claim type).

The classifier is deterministic and explainable: an explicit `domain` field
wins; otherwise bilingual (FR/EN) keyword evidence from the incident type and
description is counted per domain, and every matched term is recorded.
The project sheet suggests zero-shot classification (facebook/bart-large-mnli);
that model could replace `_scores` behind the same output, at the cost of a
1.6 GB download and non-deterministic edge cases. Not done here.
"""

from __future__ import annotations

import re

from .agents.base import AgentOutput
from .intake import ClaimFile
from .schemas import ErrorState, Evidence
from .vocab import fold

DOMAINS = ("auto", "home", "liability", "health")

KEYWORDS: dict[str, list[str]] = {
    "auto": ["car", "vehicle", "voiture", "vehicule", "auto", "automobile", "parking", "stationnement", "park",
             "parked", "bumper", "pare-chocs", "pare chocs", "portiere", "door panel", "windscreen", "windshield",
             "pare-brise", "engine", "moteur", "gearbox", "collision", "crash", "accrochage", "driver", "conducteur",
             "driving", "road", "route", "highway", "autoroute", "wheel", "roue", "tyre", "pneu", "carrosserie",
             "bodywork", "garage", "manoeuvre", "reversing", "marche arriere", "lateral impact", "choc lateral",
             "fender", "aile", "capot", "bonnet", "trunk", "coffre", "mileage", "kilometrage"],
    "home": ["house", "home", "maison", "apartment", "appartement", "logement", "flat", "kitchen", "cuisine",
             "bathroom", "salle de bain", "ceiling", "plafond", "wall", "mur", "water leak", "fuite d'eau",
             "degat des eaux", "water damage", "burglary", "cambriolage", "roof tiles", "tuiles", "basement",
             "cave", "furniture", "meubles", "pipe", "canalisation", "living room", "salon"],
    "liability": ["third party injured", "tiers blesse", "responsabilite civile", "civil liability",
                  "neighbour", "neighbor", "voisin", "slipped", "a glisse", "lawsuit", "plainte",
                  "injured a", "blesse un", "visitor", "visiteur"],
    "health": ["hospital", "hopital", "doctor", "medecin", "surgery", "chirurgie", "consultation",
               "prescription", "ordonnance", "illness", "maladie", "dental", "dentaire", "pharmacy", "pharmacie",
               "physiotherapy", "kinesitherapie", "medical", "medicale", "medicaux"],
}

# Incident types that only make sense for a vehicle in this kit's vocabulary.
AUTO_TYPES = {"collision", "mechanical_failure", "glass"}


def _matches(text: str, words: list[str]) -> list[str]:
    t = f" {fold(text)} "
    return [w for w in words if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", t)]


def _scores(claim: ClaimFile) -> tuple[dict[str, int], dict[str, list[str]]]:
    text = " ".join(x for x in [claim.description, claim.location or "", claim.incident_type or ""] if x)
    terms = {d: _matches(text, KEYWORDS[d]) for d in DOMAINS}
    if (claim.incident_type or "").strip().lower() in AUTO_TYPES:
        terms["auto"].append(f"incident type '{claim.incident_type}'")
    return {d: len(v) for d, v in terms.items()}, terms


def classify(claim: ClaimFile) -> dict:
    declared = fold(str(claim.raw.get("domain") or "")).strip() if isinstance(claim.raw, dict) else ""
    scores, terms = _scores(claim)
    if declared:
        domain = declared if declared in DOMAINS else "unknown"
        status = "in_scope" if domain == "auto" else "out_of_scope"
        return {"domain": domain, "status": status, "confidence": 1.0, "source": "declared domain field",
                "scores": scores, "terms": terms}
    best = max(scores.values())
    if best == 0:
        # No signal either way. The kit is auto-only, so the claim stays in the auto chain,
        # with low confidence recorded; the specialists will still check the evidence.
        return {"domain": "auto", "status": "in_scope", "confidence": 0.5, "source": "no domain signal; auto assumed",
                "scores": scores, "terms": terms}
    leaders = [d for d in DOMAINS if scores[d] == best]
    total = sum(scores.values())
    if len(leaders) > 1:
        return {"domain": "/".join(leaders), "status": "ambiguous", "confidence": round(best / total, 2),
                "source": "keyword evidence", "scores": scores, "terms": terms}
    domain = leaders[0]
    return {"domain": domain, "status": "in_scope" if domain == "auto" else "out_of_scope",
            "confidence": round(best / total, 2), "source": "keyword evidence", "scores": scores, "terms": terms}


def classify_claim(claim: ClaimFile) -> AgentOutput:
    r = classify(claim)
    found = "; ".join(f"{d}: {', '.join(t)}" for d, t in r["terms"].items() if t) or "no domain term"
    if r["status"] == "in_scope":
        text = f"The claim belongs to the auto chain ({r['source']}; {found})."
    elif r["status"] == "ambiguous":
        text = f"The claim type is ambiguous between {r['domain'].replace('/', ' and ')} ({found})."
    else:
        text = f"The claim is classified as '{r['domain']}', outside the auto chain ({r['source']}; {found})."
    ev = Evidence(evidence_id="ev-form-claim-domain", source_type="form", source_ref=claim.source_path,
                  claim=text, confidence=r["confidence"],
                  attributes={"kind": "claim_domain", **{k: r[k] for k in ("domain", "status", "source", "scores")},
                              "terms": r["terms"]})
    issues = [] if r["status"] == "in_scope" else [(ErrorState.INVALID_INPUT, text)]
    return AgentOutput(evidences=[ev], issues=issues)
