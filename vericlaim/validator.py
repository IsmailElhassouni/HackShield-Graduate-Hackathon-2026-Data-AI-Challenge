"""Output validation: EvidenceStore schema and decision citations.

An invalid arbiter output is never silently fixed: it is rejected, kept in the
trace, and replaced by a safe `undetermined / human_review` decision carrying
the `citation_invalid` error state.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

import jsonschema

from .schemas import ClaimDecision, Decision, ErrorState, EvidenceStore, Route

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "contracts" / "evidence-store.schema.json"
CLAUSE_RE = re.compile(r"^[A-Z]-\d+$")


@lru_cache(maxsize=1)
def _schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def validate_store(store: EvidenceStore) -> list[str]:
    """Validate against contracts/evidence-store.schema.json and check id uniqueness."""
    data = json.loads(store.model_dump_json())
    errors = [f"schema: {e.message} at /{'/'.join(map(str, e.path))}"
              for e in jsonschema.Draft202012Validator(_schema()).iter_errors(data)]
    ids = [e.evidence_id for e in store.evidences]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        errors.append(f"duplicate evidence ids: {dupes}")
    return errors


def validate_decision(decision: ClaimDecision, store: EvidenceStore) -> list[str]:
    errors = []
    known_ev, known_clauses = store.ids(), store.clause_ids()
    for c in decision.citations:
        if CLAUSE_RE.match(c):
            if c not in known_clauses:
                errors.append(f"cited clause {c} is not in the EvidenceStore")
        elif c not in known_ev:
            errors.append(f"cited evidence {c} does not exist in the EvidenceStore")
    if decision.claim_id != store.claim_id:
        errors.append("claim_id differs from the EvidenceStore")
    has_clause = any(CLAUSE_RE.match(c) for c in decision.citations)
    if decision.route == Route.AUTOMATIC and not has_clause:
        errors.append("an automatic decision must cite at least one contract clause")
    if decision.decision == Decision.COVERED and decision.eligible_amount_eur is None:
        errors.append("a covered decision must state the eligible amount")
    if decision.route != Route.AUTOMATIC and not decision.needs_human_review:
        errors.append("a review route must set needs_human_review")
    if decision.decision == Decision.COVERED and decision.route != Route.AUTOMATIC:
        errors.append("a claim sent to review cannot already be marked covered")
    if not decision.citations:
        errors.append("decision has no citation")
    from .support import support_errors  # local import: support.py is a sibling check
    errors += support_errors(decision, store)
    return errors


def safe_fallback(decision: ClaimDecision, store: EvidenceStore, errors: list[str]) -> ClaimDecision:
    valid = [c for c in decision.citations
             if c in store.ids() or (CLAUSE_RE.match(c) and c in store.clause_ids())]
    if not valid:
        valid = [e.evidence_id for e in store.evidences[:1]]
    states = [ErrorState.CITATION_INVALID, ErrorState.NEEDS_HUMAN_REVIEW]
    return ClaimDecision(
        claim_id=store.claim_id, decision=Decision.UNDETERMINED, route=Route.HUMAN_REVIEW,
        fraud_score=decision.fraud_score, fraud_risk=decision.fraud_risk,
        fraud_signals=decision.fraud_signals, eligible_amount_eur=None, citations=valid,
        confidence=0.0, needs_human_review=True, error_states=states,
        explanation="The automated decision was rejected by the validator (" + "; ".join(errors)
                    + "). The file is sent to a handler.",
        reasoning=decision.reasoning + [f"Validator rejected output: {e}" for e in errors])


def ids_mentioned(text: str) -> set[str]:
    """Evidence ids and clause ids mentioned in free text (used to check LLM letters)."""
    return set(re.findall(r"\bev-[a-z0-9-]+\b", text)) | set(re.findall(r"\b[A-Z]-\d{2}\b", text))
