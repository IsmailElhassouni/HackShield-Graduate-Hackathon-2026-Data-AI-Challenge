"""Consistency auditor and fraud aggregator.

Both read ONLY the EvidenceStore (never raw files). Each check yields a
structured finding that cites the evidence ids it is based on.

Fraud score = noisy-OR of signal weights: 1 - prod(1 - w_i). It is a risk
indicator for routing, never a proof of fraud (clause C-04).
"""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field

from . import vocab
from .schemas import ConsistencyBlock, EvidenceStore, FraudBlock, FraudSignal

# Weights are hand-set priors (no labelled fraud data in the kit); they are
# documented in the report and tested for sensitivity in evaluation.
WEIGHTS = {
    "estimate_predates_incident": 0.55,
    "amount_inflated_major": 0.45,
    "amount_gap_minor": 0.10,
    "severity_mismatch": 0.25,
    "zone_contradiction_image": 0.35,
    "estimate_unrelated_to_event": 0.15,
    "hedged_narrative": 0.10,
    "unwitnessed_event": 0.05,
    "recent_policy": 0.15,
    "late_declaration": 0.10,
    "declared_before_incident": 0.40,
}
HIGH_THRESHOLD = 0.50
MEDIUM_THRESHOLD = 0.25


class Finding(BaseModel):
    code: str
    description: str
    material: bool  # material contradiction in the sense of clause C-04
    evidence_ids: list[str] = Field(default_factory=list)


def _date(s: str | None) -> date | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date() if "T" in s else date.fromisoformat(s)
    except ValueError:
        return None


def audit_consistency(store: EvidenceStore) -> list[Finding]:
    f: list[Finding] = []
    inc = store.first("incident_date")
    desc = store.first("description")
    itype = store.first("incident_type")
    declared = store.first("declared_amount")
    est_amounts = store.by_kind("estimate_amount")
    est_dates = store.by_kind("estimate_date")
    est_zones = store.by_kind("estimate_zone")
    images = store.by_kind("image_damage")
    inc_date = _date(inc.attributes["incident_date"]) if inc else None
    desc_zones = desc.attributes.get("zones", []) if desc else []
    peril = itype.attributes.get("peril") if itype else None

    # 1. Is the estimate about the declared event at all?
    # The date and amount checks below assume the estimate concerns this event;
    # an unrelated estimate is reported once here instead of being counted three times.
    estimate_related = True
    for ez in est_zones:
        if vocab.zones_overlap(desc_zones, ez.attributes["zones"]) is False:
            estimate_related = False
            f.append(Finding(code="estimate_unrelated_to_event", material=True,
                             description=f"The estimate covers {', '.join(ez.attributes['zones'])} while the "
                                         f"declaration concerns {', '.join(desc_zones)}"
                                         f"{' (' + peril + ')' if peril else ''}.",
                             evidence_ids=[ez.evidence_id] + ([desc.evidence_id] if desc else [])))

    # 2. Declaration timestamp vs incident date.
    dat = store.first("declared_at")
    if dat and inc_date:
        d = _date(dat.attributes["declared_at"])
        if d and d < inc_date:
            f.append(Finding(code="declared_before_incident", material=True,
                             description=f"The claim was declared on {d}, before the incident date {inc_date}.",
                             evidence_ids=[dat.evidence_id, inc.evidence_id]))
        elif d and (d - inc_date).days > 30:
            f.append(Finding(code="late_declaration", material=False,
                             description=f"The claim was declared {(d - inc_date).days} days after the incident.",
                             evidence_ids=[dat.evidence_id, inc.evidence_id]))

    # 3. Estimate dated before the incident.
    for ed in (est_dates if estimate_related else []):
        d = _date(ed.attributes["estimate_date"])
        if inc_date and d and d < inc_date:
            f.append(Finding(code="estimate_predates_incident", material=True,
                             description=f"The repair estimate is dated {d}, {(inc_date - d).days} day(s) "
                                         f"before the declared incident date {inc_date}.",
                             evidence_ids=[ed.evidence_id, inc.evidence_id]))

    # 4. Declared amount vs estimate amount (only if the estimate concerns this event).
    if declared and est_amounts and estimate_related:
        est = max(e.attributes["amount_eur"] for e in est_amounts)
        dec = declared.attributes["amount_eur"]
        ratio = dec / est if est else float("inf")
        ids = [declared.evidence_id] + [e.evidence_id for e in est_amounts]
        if ratio > 1.5 or ratio < 1 / 1.5:
            f.append(Finding(code="amount_inflated_major", material=True,
                             description=f"Declared amount {dec:g} EUR differs from the repair estimate "
                                         f"{est:g} EUR (ratio {ratio:.2f}).", evidence_ids=ids))
        elif abs(ratio - 1) > 0.15:
            f.append(Finding(code="amount_gap_minor", material=False,
                             description=f"Declared amount {dec:g} EUR and estimate {est:g} EUR differ by "
                                         f"{abs(ratio - 1):.0%}; the estimate amount is used.", evidence_ids=ids))

    # 5. Declared severity / zone vs what the images show.
    damaged = [i for i in images if i.attributes.get("damage_detected")]
    if desc and damaged:
        dsev = desc.attributes.get("declared_severity")
        worst = max(damaged, key=lambda i: vocab.SEVERITY_RANK[i.attributes["severity"]])
        if dsev == "severe" and vocab.SEVERITY_RANK[worst.attributes["severity"]] < vocab.SEVERITY_RANK["severe"]:
            f.append(Finding(code="severity_mismatch", material=True,
                             description=f"The declaration describes severe damage but the images show at most "
                                         f"{worst.attributes['severity']} damage.",
                             evidence_ids=[desc.evidence_id, worst.evidence_id]))
        img_zones = sorted({z for i in damaged for z in i.attributes.get("zones", [])})
        if desc_zones and img_zones and vocab.zones_overlap(desc_zones, img_zones) is False \
                and peril != "mechanical_failure":
            f.append(Finding(code="zone_contradiction_image", material=True,
                             description=f"Declared damage zone ({', '.join(desc_zones)}) does not match the "
                                         f"damage visible on the images ({', '.join(img_zones)}).",
                             evidence_ids=[desc.evidence_id] + [i.evidence_id for i in damaged]))

    # 6. Narrative cues (weak, never decisive alone).
    if desc and desc.attributes.get("hedging_terms"):
        f.append(Finding(code="hedged_narrative", material=False,
                         description=f"The narrative uses hedging terms: {', '.join(desc.attributes['hedging_terms'])}.",
                         evidence_ids=[desc.evidence_id]))
    if desc and desc.attributes.get("unwitnessed_terms"):
        f.append(Finding(code="unwitnessed_event", material=False,
                         description=f"Unwitnessed circumstances: {', '.join(desc.attributes['unwitnessed_terms'])}.",
                         evidence_ids=[desc.evidence_id]))

    # 7. Incident shortly after the policy started.
    period = store.first("policy_period")
    if period and period.attributes.get("days_since_policy_start") is not None:
        days = period.attributes["days_since_policy_start"]
        if 0 <= days < 30:
            f.append(Finding(code="recent_policy", material=False,
                             description=f"The incident occurred {days} day(s) after the policy started.",
                             evidence_ids=[period.evidence_id]))
    return f


def evidence_gaps(store: EvidenceStore) -> tuple[list[str], list[str]]:
    """Return (blocking gaps, non-blocking notes) about evidence (clause C-03).

    Blocking: no reasonable evidence of damage (neither an estimate with an
    amount nor an image showing damage), or a submitted attachment that could
    not be used. A gap is never treated as a fraud signal.
    """
    blocking, notes = [], []
    images = store.by_kind("image_damage")
    has_estimate = bool(store.by_kind("estimate_amount"))
    has_damage_image = any(i.attributes.get("damage_detected") for i in images)
    if not has_estimate and not has_damage_image:
        blocking.append("No reasonable evidence of the damage: no repair estimate with an amount, and "
                        + ("no submitted image shows damage." if images else "no usable damage image."))
    elif not has_estimate:
        notes.append("No repair estimate: the repair amount cannot be verified.")
    elif not has_damage_image:
        notes.append("No image shows the damage; the estimate is the only damage evidence.")
    for u in store.by_kind("attachment_unusable"):
        blocking.append(f"Unusable attachment: {u.claim}")
    inv = store.first("attachment_inventory")
    for u in (inv.attributes.get("unusable", []) if inv else []):
        blocking.append(f"Attachment {u['ref']} rejected at intake: {u['issue']}")
    return blocking, notes


def score_fraud(findings: list[Finding], cross_check_possible: bool) -> tuple[FraudBlock, list[FraudSignal], str]:
    signals = [FraudSignal(code=x.code, description=x.description, weight=WEIGHTS[x.code],
                           evidence_ids=x.evidence_ids) for x in findings if x.code in WEIGHTS]
    p_clean = 1.0
    for s in signals:
        p_clean *= 1 - s.weight
    score = round(1 - p_clean, 3)
    if not cross_check_possible and score < HIGH_THRESHOLD:
        band = "unknown"
    elif score >= HIGH_THRESHOLD:
        band = "high"
    elif score >= MEDIUM_THRESHOLD:
        band = "medium"
    else:
        band = "low"
    text = [f"[{s.code}, w={s.weight}] {s.description} (evidence: {', '.join(s.evidence_ids)})" for s in signals]
    if not text:
        text = ["No fraud indicator detected among the checks performed."]
    return FraudBlock(score=score, signals=text, risk_band=band, details=signals), signals, band


def consistency_block(findings: list[Finding], gaps: list[str], notes: list[str] | None = None) -> ConsistencyBlock:
    issues = ([f"[{x.code}] {x.description}" for x in findings] + [f"[evidence_gap] {g}" for g in gaps]
              + [f"[note] {n}" for n in (notes or [])])
    if any(x.material for x in findings):
        status = "inconsistent"
    elif findings or gaps:
        status = "ambiguous"
    else:
        status = "consistent"
    return ConsistencyBlock(status=status, issues=issues,
                            material_codes=[x.code for x in findings if x.material], evidence_gaps=gaps)
