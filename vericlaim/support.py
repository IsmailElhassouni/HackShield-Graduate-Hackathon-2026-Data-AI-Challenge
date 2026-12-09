"""Does each citation actually support the decision? (RESULTS_EXPECTATIONS.md, EVALUATOR_GUIDE.md step 3)

Existence (validator.py) is not enough: a decision could cite real evidence
that has nothing to do with its conclusion. This module checks, per outcome:

* relevance: every citation is of a kind (evidence) or need (clause) that can
  bear on that outcome, or is evidence behind one of the fraud signals;
* sufficiency: the citations required by the outcome are present, and for a
  covered claim the arithmetic eligible = estimate - deductible holds on the
  cited values.

Sufficiency failures are validator errors (the decision is rejected and sent to
a human). Relevance is reported as a metric. The rules are written by the same
team as the arbiter, so they catch inconsistencies, not wrong rules.
"""

from __future__ import annotations

from .schemas import ClaimDecision, Decision, EvidenceStore, Evidence, Route

RELEVANT_KINDS = {
    "covered": {"incident_date", "incident_type", "policy_period", "policy_coverage", "image_damage",
                "estimate_amount", "estimate_zone", "deductible", "description"},
    "not_covered": {"incident_type", "incident_date", "policy_period", "policy_coverage"},
    "human_review": {"intake_validation", "attachment_inventory", "attachment_unusable", "image_damage",
                     "estimate_amount", "estimate_zone", "estimate_date", "document_other", "incident_type",
                     "incident_date", "policy_coverage", "policy_period", "description", "claim_domain"},
    "fraud_review": set(),  # only the evidence behind a fraud signal
}
RELEVANT_NEEDS = {
    "covered": {"coverage", "deductible"},
    "not_covered": {"coverage", "exclusion"},
    "human_review": {"evidence_requirement", "coverage"},
    "fraud_review": {"fraud_review", "coverage"},
}


def _outcome(d: ClaimDecision) -> str:
    if d.route == Route.FRAUD_REVIEW:
        return "fraud_review"
    if d.route == Route.HUMAN_REVIEW:
        return "human_review"
    return d.decision.value


def _resolve(store: EvidenceStore, cite: str) -> Evidence | None:
    ev = store.get(cite)
    if ev is not None:
        return ev
    return next((e for e in store.evidences if e.attributes.get("clause_id") == cite), None)


def check_support(decision: ClaimDecision, store: EvidenceStore) -> dict:
    outcome = _outcome(decision)
    signal_evidence = {e for s in store.fraud.details for e in s.evidence_ids}
    cited: list[Evidence] = []
    unsupported: list[str] = []
    for c in decision.citations:
        ev = _resolve(store, c)
        if ev is None:
            unsupported.append(f"{c}: does not resolve")  # validator.py reports it as citation_invalid
            continue
        cited.append(ev)
        a = ev.attributes
        if "clause_id" in a:
            ok = bool(set(a.get("needs", [])) & RELEVANT_NEEDS[outcome])
        else:
            ok = a.get("kind") in RELEVANT_KINDS[outcome] or ev.evidence_id in signal_evidence
        if not ok:
            unsupported.append(f"{c}: a {a.get('kind') or ev.source_type} item cannot support '{outcome}'")

    # Policy facts (period, cover, deductible) are also source_type "contract"; clauses carry a clause_id.
    kinds = {e.attributes.get("kind"): e for e in cited if "clause_id" not in e.attributes}
    needs = {n for e in cited if "clause_id" in e.attributes for n in e.attributes.get("needs", [])}
    missing: list[str] = []
    if outcome == "covered":
        for k in ("estimate_amount", "deductible", "policy_period"):
            if k not in kinds:
                missing.append(f"a covered decision must cite the {k.replace('_', ' ')}")
        for n in ("coverage", "deductible"):
            if n not in needs:
                missing.append(f"a covered decision must cite the {n} clause")
        if "policy_period" in kinds and kinds["policy_period"].attributes.get("incident_in_period") is False:
            missing.append("the cited policy period does not contain the incident date")
        est = kinds.get("estimate_amount")
        ded = kinds.get("deductible")
        if est and ded and decision.eligible_amount_eur is not None:
            expected = max(0.0, float(est.attributes.get("amount_eur", 0)) - float(ded.attributes.get("deductible_eur", 0)))
            if abs(expected - decision.eligible_amount_eur) > 0.01:
                missing.append(f"eligible amount {decision.eligible_amount_eur:g} differs from cited estimate - "
                               f"deductible = {expected:g}")
    elif outcome == "not_covered":
        if not needs & {"coverage", "exclusion"}:
            missing.append("a refusal must cite the coverage or exclusion clause")
        if not kinds.keys() & {"incident_type", "policy_period", "policy_coverage"}:
            missing.append("a refusal must cite the fact it rests on (incident type, policy period or cover)")
    elif outcome == "fraud_review":
        if "fraud_review" not in needs:
            missing.append("a fraud review must cite the clause that requires it")
        if not any(e.evidence_id in signal_evidence for e in cited):
            missing.append("a fraud review must cite the evidence behind at least one signal")

    total = len(decision.citations)
    return {"outcome": outcome, "citations": total, "supporting": total - len(unsupported),
            "unsupported": unsupported, "missing": missing}


def support_errors(decision: ClaimDecision, store: EvidenceStore) -> list[str]:
    """Sufficiency failures, as validator errors. Review routes only need one relevant citation."""
    res = check_support(decision, store)
    errors = [f"support: {m}" for m in res["missing"]]
    if decision.decision != Decision.UNDETERMINED and res["unsupported"]:
        errors += [f"support: {u}" for u in res["unsupported"] if "does not resolve" not in u]
    return errors
