"""Policy agent: turns the policy record into evidence (period, cover, deductible)."""

from __future__ import annotations

from datetime import date

from ..intake import ClaimFile
from ..schemas import Evidence
from .base import AgentOutput
from ..schemas import ErrorState


def analyse_policy(claim: ClaimFile) -> AgentOutput:
    out = AgentOutput()
    pol = claim.policy
    if pol is None:
        out.issues.append((ErrorState.INVALID_INPUT, f"No policy record for {claim.policy_id!r}."))
        return out
    pid = pol.get("policy_id", claim.policy_id or "unknown")
    ref = f"policy:{pid}"

    start, end = pol.get("effective_from"), pol.get("effective_to")
    in_period = None
    if start and end and claim.incident_date:
        in_period = date.fromisoformat(start) <= claim.incident_date <= date.fromisoformat(end)
        days_since_start = (claim.incident_date - date.fromisoformat(start)).days
        text = (f"Policy {pid} is effective from {start} to {end}; the declared incident date "
                f"{claim.incident_date.isoformat()} is {'inside' if in_period else 'OUTSIDE'} this period.")
        conf = 1.0
    else:
        days_since_start = None
        text = f"Policy {pid} does not state its effective period; the incident date cannot be checked against it."
        conf = 0.5
    out.evidences.append(Evidence(
        evidence_id="ev-policy-period", source_type="contract", source_ref=f"{ref}#effective",
        claim=text, confidence=conf,
        attributes={"kind": "policy_period", "effective_from": start, "effective_to": end,
                    "incident_in_period": in_period, "days_since_policy_start": days_since_start}))

    coverage = pol.get("coverage", [])
    out.evidences.append(Evidence(
        evidence_id="ev-policy-coverage", source_type="contract", source_ref=f"{ref}#coverage",
        claim=f"Policy {pid} ({pol.get('product', 'n/a')}) covers: {', '.join(coverage) or 'nothing listed'}.",
        confidence=1.0, attributes={"kind": "policy_coverage", "coverage": coverage,
                                    "product": pol.get("product")}))

    if "deductible_eur" in pol:
        out.evidences.append(Evidence(
            evidence_id="ev-policy-deductible", source_type="contract", source_ref=f"{ref}#deductible",
            claim=f"Policy {pid} sets a deductible of {pol['deductible_eur']:g} EUR.",
            confidence=1.0, attributes={"kind": "deductible", "deductible_eur": float(pol["deductible_eur"])}))
    else:
        out.issues.append((ErrorState.EXTRACTION_FAILED, f"Policy {pid} has no deductible field."))
    return out

