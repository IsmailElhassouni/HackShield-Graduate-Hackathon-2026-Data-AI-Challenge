"""Blind arbiter: decides from the EvidenceStore only.

The arbiter receives a JSON round-tripped copy of the store, so it holds no
reference to the claim file, the attachments or the contract file. Clause
numbers are never hard-coded: the arbiter asks the store for the clause that
contract retrieval attached to each decision need.

Decision order (first rule that fires wins):
 1. fatal intake error                 -> undetermined / human_review
 2. no policy record                   -> undetermined / human_review
 3. incident outside policy period     -> not_covered  / automatic
 4. exclusion clause for the peril     -> not_covered  / automatic (if robust)
 5. peril not in the policy's cover    -> not_covered  / automatic (if robust)
 6. blocking evidence gap (C-03)       -> undetermined / human_review
 7. material contradiction / high risk -> undetermined / fraud_review
 8. medium fraud risk                  -> undetermined / human_review
 9. no applicable coverage clause      -> undetermined / human_review
10. no verifiable amount               -> undetermined / human_review
11. otherwise                          -> covered      / automatic
"""

from __future__ import annotations

from .schemas import ClaimDecision, Decision, ErrorState, EvidenceStore, Route
from . import vocab


class _Draft:
    def __init__(self, store: EvidenceStore):
        self.store = store
        self.citations: list[str] = []
        self.reasoning: list[str] = []
        self.errors: list[ErrorState] = []

    def cite(self, *items: str | None) -> None:
        for c in items:
            if c and c not in self.citations:
                self.citations.append(c)

    def clause(self, need: str) -> str | None:
        for e in self.store.by_kind("contract_clause"):
            if need in e.attributes.get("needs", []):
                return e.attributes["clause_id"]
        return None


def _risk(store: EvidenceStore) -> tuple[float, str]:
    return store.fraud.score, store.fraud.risk_band or "unknown"


def arbitrate(store_in: EvidenceStore) -> ClaimDecision:
    store = EvidenceStore.model_validate_json(store_in.model_dump_json())  # isolation boundary
    d = _Draft(store)
    score, band = _risk(store)
    signals = [s.description for s in store.fraud.details]

    def done(decision: Decision, route: Route, explanation: str, confidence: float,
             amount: float | None = None, risk: str | None = None) -> ClaimDecision:
        review = route != Route.AUTOMATIC
        if review and ErrorState.NEEDS_HUMAN_REVIEW not in d.errors:
            d.errors.append(ErrorState.NEEDS_HUMAN_REVIEW)
        return ClaimDecision(
            claim_id=store.claim_id, decision=decision, route=route, fraud_score=score,
            fraud_risk=risk or band, fraud_signals=signals, eligible_amount_eur=amount,
            citations=d.citations, confidence=round(max(0.0, min(1.0, confidence)), 3),
            needs_human_review=review, error_states=d.errors, explanation=explanation,
            reasoning=d.reasoning)

    # 1. Intake
    intake = store.first("intake_validation")
    if intake and intake.attributes.get("fatal"):
        d.errors.append(ErrorState.INVALID_INPUT)
        d.cite(intake.evidence_id)
        if any("description" in m for m in intake.attributes.get("messages", [])):
            d.cite(d.clause("evidence_requirement"))
        d.reasoning.append("The claim file failed validation; no coverage conclusion is drawn.")
        return done(Decision.UNDETERMINED, Route.HUMAN_REVIEW,
                    "The claim file is incomplete or invalid; it is sent to a handler. "
                    + "; ".join(intake.attributes.get("messages", [])), 0.95, risk="unknown")

    # 1b. Claim type: only the auto chain is implemented.
    dom = store.first("claim_domain")
    if dom is None or dom.attributes.get("status") != "in_scope":
        d.errors.append(ErrorState.INVALID_INPUT)
        d.cite(dom.evidence_id if dom else (intake.evidence_id if intake else None))
        d.reasoning.append(dom.claim if dom else "The claim type could not be established.")
        status = dom.attributes.get("status") if dom else "unknown"
        return done(Decision.UNDETERMINED, Route.HUMAN_REVIEW,
                    ("The claim type is ambiguous; a handler must route it before any decision."
                     if status == "ambiguous" else
                     "This claim is outside the automobile chain handled by this prototype; it is sent to a handler.")
                    + " " + (dom.claim if dom else ""), 0.9, risk="unknown")

    itype = store.first("incident_type")
    peril = itype.attributes.get("peril") if itype else None
    period = store.first("policy_period")
    coverage = store.first("policy_coverage")
    deductible = store.first("deductible")
    inc_date = store.first("incident_date")

    # 2. Policy
    if not (period and coverage):
        d.errors.append(ErrorState.INVALID_INPUT)
        d.cite(intake.evidence_id if intake else None)
        d.reasoning.append("No policy record is available, so coverage cannot be checked.")
        return done(Decision.UNDETERMINED, Route.HUMAN_REVIEW,
                    "The policy referenced by the claim was not found; coverage cannot be assessed.", 0.9)

    # 3. Period
    in_period = period.attributes.get("incident_in_period")
    cov_clause = d.clause("coverage")
    if in_period is False:
        d.cite(inc_date.evidence_id if inc_date else None, period.evidence_id, cov_clause)
        d.reasoning.append(f"Incident date outside the policy period ({period.claim}).")
        if cov_clause:
            return done(Decision.NOT_COVERED, Route.AUTOMATIC,
                        f"The incident occurred outside the policy's effective period; clause {cov_clause} "
                        "requires the incident to occur between the effective dates.", 0.95)
        return done(Decision.UNDETERMINED, Route.HUMAN_REVIEW,
                    "The incident is outside the policy period but no contract clause was retrieved to cite.", 0.6)
    if in_period is None:
        d.cite(period.evidence_id)
        d.reasoning.append("The policy period is not stated; the incident date cannot be checked.")
        return done(Decision.UNDETERMINED, Route.HUMAN_REVIEW,
                    "The policy does not state its effective period; a handler must confirm it.", 0.7)

    covered_list = coverage.attributes.get("coverage", [])
    alt_perils = _alternative_perils(store, peril)
    robust = not any(vocab.PERIL_TO_COVERAGE.get(p) in covered_list for p in alt_perils)

    # 4. Exclusion
    excl = d.clause("exclusion")
    if excl:
        d.cite(itype.evidence_id if itype else None, coverage.evidence_id, excl)
        if robust:
            if alt_perils:
                d.reasoning.append(f"Evidence also suggests {', '.join(alt_perils)}, but the policy does not "
                                   f"cover it either; the decline does not depend on which reading is right.")
            d.reasoning.append(f"Clause {excl} excludes '{peril}'.")
            return done(Decision.NOT_COVERED, Route.AUTOMATIC,
                        f"The declared event ({peril}) is excluded by clause {excl}. "
                        f"Policy cover: {', '.join(covered_list)}.", 0.92)
        d.reasoning.append(f"Clause {excl} excludes '{peril}', but evidence suggests a covered peril "
                           f"({', '.join(alt_perils)}).")
        return done(Decision.UNDETERMINED, Route.HUMAN_REVIEW,
                    "The declared event is excluded, but the evidence suggests a covered event; a handler must "
                    "establish what happened.", 0.6)

    # 5. Peril vs cover
    needed = vocab.PERIL_TO_COVERAGE.get(peril or "")
    if needed is None or needed not in covered_list:
        d.cite(itype.evidence_id if itype else None, coverage.evidence_id)
        if needed is not None and robust and cov_clause:
            d.cite(cov_clause)
            d.reasoning.append(f"Clause {cov_clause} defines the '{needed}' cover, which this policy does not include.")
            return done(Decision.NOT_COVERED, Route.AUTOMATIC,
                        f"A {peril} claim requires the '{needed}' cover defined in clause {cov_clause}; this policy "
                        f"only includes: {', '.join(covered_list) or 'none'}.", 0.9)
        d.reasoning.append(f"No policy cover could be mapped to the peril '{peril}'.")
        return done(Decision.UNDETERMINED, Route.HUMAN_REVIEW,
                    f"The peril '{peril}' could not be mapped to a cover of this policy.", 0.5)

    # 6. Evidence requirement
    gaps = store.consistency.evidence_gaps
    if gaps:
        d.cite(d.clause("evidence_requirement"), "ev-form-attachments" if store.get("ev-form-attachments") else None)
        for e in store.by_kind("attachment_unusable") + store.by_kind("image_damage"):
            d.cite(e.evidence_id)
        if store.by_kind("attachment_unusable"):
            d.errors.append(ErrorState.LOW_QUALITY)
        d.reasoning.extend(gaps)
        if store.consistency.material_codes:
            d.reasoning.append("Contradictions were also noted and are passed to the handler: "
                               + ", ".join(store.consistency.material_codes) + ".")
        return done(Decision.UNDETERMINED, Route.HUMAN_REVIEW,
                    "Required evidence is missing or unusable. Missing evidence does not indicate fraud; "
                    "a handler must obtain it before a decision.", 0.85)

    # 7-8. Contradictions and fraud risk
    material = store.consistency.material_codes
    if material or band == "high":
        d.cite(cov_clause, d.clause("fraud_review"))
        for s in store.fraud.details:
            d.cite(*s.evidence_ids)
        d.reasoning.append(f"Material contradictions: {', '.join(material) or 'none'}; fraud score {score}.")
        return done(Decision.UNDETERMINED, Route.FRAUD_REVIEW,
                    f"Contradictions between the declaration and the evidence ({', '.join(material)}) require a "
                    "fraud review. These are risk indicators, not proof of fraud; no conclusion is drawn on "
                    "coverage until the review is complete.", 0.8)
    if band == "medium":
        d.cite(d.clause("fraud_review"))
        for s in store.fraud.details:
            d.cite(*s.evidence_ids)
        d.reasoning.append(f"Fraud score {score} is in the medium band.")
        return done(Decision.UNDETERMINED, Route.HUMAN_REVIEW,
                    "Several weak risk indicators were found; a handler should review before payment.", 0.7)

    # 9-10. Coverage clause and amount
    if not cov_clause:
        d.reasoning.append(f"No contract clause covering '{peril}' was retrieved.")
        d.cite(coverage.evidence_id)
        return done(Decision.UNDETERMINED, Route.HUMAN_REVIEW,
                    f"The policy lists '{needed}', but no contract clause defining this cover was found.", 0.6)
    estimates = store.by_kind("estimate_amount")
    if not estimates:
        d.cite(cov_clause, coverage.evidence_id)
        d.reasoning.append("The repair amount cannot be verified without an estimate.")
        return done(Decision.UNDETERMINED, Route.HUMAN_REVIEW,
                    "The event appears covered, but no repair estimate allows the amount to be verified.", 0.7)
    est = max(estimates, key=lambda e: e.attributes["amount_eur"])
    ded_clause = d.clause("deductible")
    if not (deductible and ded_clause):
        d.cite(cov_clause, est.evidence_id)
        return done(Decision.UNDETERMINED, Route.HUMAN_REVIEW,
                    "The deductible or its clause is missing; the eligible amount cannot be computed.", 0.6)

    # 11. Covered
    amount = est.attributes["amount_eur"]
    ded = deductible.attributes["deductible_eur"]
    eligible = max(0.0, amount - ded)
    damage_imgs = [i for i in store.by_kind("image_damage") if i.attributes.get("damage_detected")]
    d.cite(inc_date.evidence_id if inc_date else None, period.evidence_id, coverage.evidence_id,
           *(i.evidence_id for i in damage_imgs), est.evidence_id, deductible.evidence_id, cov_clause, ded_clause)
    key = [period, coverage, est, deductible] + damage_imgs
    confidence = min(e.confidence for e in key) * (1 - score)
    d.reasoning.append(f"Covered under {cov_clause}; deductible applied under {ded_clause}: "
                       f"{amount:g} - {ded:g} = {eligible:g} EUR.")
    return done(Decision.COVERED, Route.AUTOMATIC,
                f"{peril.replace('_', ' ').capitalize()} covered under clause {cov_clause}. The eligible amount is "
                f"the repair estimate of {amount:g} EUR minus the {ded:g} EUR deductible (clause {ded_clause}): "
                f"{eligible:g} EUR.", confidence, amount=eligible)


def _alternative_perils(store: EvidenceStore, peril: str | None) -> list[str]:
    """Perils other than the declared one that the evidence points to.

    Body-panel damage in the estimate or images suggests a collision even when
    another peril is declared."""
    zones: set[str] = set()
    for e in store.by_kind("estimate_zone"):
        zones.update(e.attributes.get("zones", []))
    for e in store.by_kind("image_damage"):
        if e.attributes.get("damage_detected"):
            zones.update(e.attributes.get("zones", []))
    alts = []
    if peril != "collision" and zones & vocab.BODY_ZONES:
        alts.append("collision")
    if peril != "glass" and "glass" in zones:
        alts.append("glass")
    return alts
