"""Deterministic orchestrator.

Code, not a model, decides the steps, retries and error states. Every stage is
timed and traced; a failing agent never crashes the run: its failure is
recorded and the claim is routed to a human if the evidence is insufficient.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import llm
from .agents.base import AgentOutput
from .agents.document_agent import analyse_documents
from .agents.form_agent import analyse_form
from .agents.image_agent import analyse_images
from .agents.policy_agent import analyse_policy
from .arbiter import arbitrate
from .audit import audit_consistency, consistency_block, evidence_gaps, score_fraud
from .contract_rag import ContractIndex, clause_evidence
from .intake import ClaimFile
from .letter import accept_llm_letter, template_letter
from .schemas import ClaimDecision, Decision, ErrorState, Evidence, EvidenceStore, Route, StageResult
from .validator import safe_fallback, validate_decision, validate_store

MAX_AGENT_RETRIES = 1


@dataclass
class RunResult:
    decision: ClaimDecision
    store: EvidenceStore
    stages: list[StageResult]
    letter: str
    rejected_outputs: list[dict] = field(default_factory=list)
    llm_usage: dict = field(default_factory=dict)

    @property
    def total_ms(self) -> float:
        return round(sum(s.duration_ms for s in self.stages), 2)

    def to_dict(self) -> dict:
        return {
            "decision": self.decision.model_dump(mode="json"),
            "evidence_store": self.store.model_dump(mode="json"),
            "stages": [s.model_dump(mode="json") for s in self.stages],
            "letter": self.letter,
            "rejected_outputs": self.rejected_outputs,
            "llm_usage": self.llm_usage,
            "total_ms": self.total_ms,
        }


class Orchestrator:
    def __init__(self, contract_path: Path, use_llm: bool | None = None,
                 arbiter: Callable[[EvidenceStore], ClaimDecision] = arbitrate):
        self.contract = ContractIndex(contract_path)
        self.contract_ref = Path(contract_path).name
        self.use_llm = llm.enabled() if use_llm is None else use_llm
        self.arbiter = arbiter  # injectable so tests can feed an invalid arbiter

    def _stage(self, stages: list[StageResult], name: str, fn: Callable[[], AgentOutput]) -> AgentOutput:
        attempts = 0
        while True:
            t0 = time.perf_counter()
            try:
                out = fn()
                ms = (time.perf_counter() - t0) * 1000
                state = out.issues[0][0] if out.issues else None
                stages.append(StageResult(stage=name, status=out.status, duration_ms=round(ms, 3),
                                          error_state=state, message="; ".join(m for _, m in out.issues)))
                return out
            except Exception as exc:  # unexpected agent crash
                ms = (time.perf_counter() - t0) * 1000
                attempts += 1
                if attempts > MAX_AGENT_RETRIES:
                    stages.append(StageResult(stage=name, status="failed", duration_ms=round(ms, 3),
                                              error_state=ErrorState.EXTRACTION_FAILED,
                                              message=f"{type(exc).__name__}: {exc} (after {attempts} attempts)"))
                    return AgentOutput(issues=[(ErrorState.EXTRACTION_FAILED, str(exc))])

    def run(self, claim: ClaimFile) -> RunResult:
        stages: list[StageResult] = []
        store = EvidenceStore(claim_id=claim.claim_id)

        def add(evs: list[Evidence]) -> None:
            seen = store.ids()
            for e in evs:
                base, n = e.evidence_id, 2
                while e.evidence_id in seen:
                    e = e.model_copy(update={"evidence_id": f"{base}-{n}"})
                    n += 1
                seen.add(e.evidence_id)
                store.evidences.append(e)

        # 1. Intake validation (already computed while loading; recorded as evidence).
        t0 = time.perf_counter()
        msgs = [i.message for i in claim.issues]
        add([Evidence(
            evidence_id="ev-form-intake-validation", source_type="form", source_ref=claim.source_path,
            claim=("The claim file passed validation." if not msgs else
                   f"Validation found {len(msgs)} issue(s): " + " | ".join(msgs)),
            confidence=1.0,
            attributes={"kind": "intake_validation", "fatal": claim.fatal, "messages": msgs,
                        "states": sorted({i.state.value for i in claim.issues})})])
        stages.append(StageResult(
            stage="intake", status="failed" if claim.fatal else ("partial" if msgs else "ok"),
            duration_ms=round((time.perf_counter() - t0) * 1000, 3),
            error_state=claim.issues[0].state if claim.issues else None, message="; ".join(msgs)))

        if not claim.fatal:
            # 2. Specialists: each reads only its own modality.
            add(self._stage(stages, "form_agent", lambda: AgentOutput(evidences=analyse_form(claim))).evidences)
            add(self._stage(stages, "image_agent", lambda: analyse_images(claim.attachments)).evidences)
            add(self._stage(stages, "document_agent", lambda: analyse_documents(claim.attachments)).evidences)
            add(self._stage(stages, "policy_agent", lambda: analyse_policy(claim)).evidences)

            # 3. Contract retrieval (BM25 per decision need).
            def retrieve() -> AgentOutput:
                itype = store.first("incident_type")
                peril = itype.attributes.get("peril") if itype else None
                hits = self.contract.retrieve_for_claim(peril, claim.description)
                evs: dict[str, Evidence] = {}
                for need, hit in hits.items():
                    if hit is None:
                        continue
                    clause, score, query = hit
                    ev = clause_evidence(clause, need, score, query, self.contract_ref)
                    if ev.evidence_id in evs:
                        evs[ev.evidence_id].attributes["needs"].append(need)
                    else:
                        evs[ev.evidence_id] = ev
                return AgentOutput(evidences=list(evs.values()))
            add(self._stage(stages, "contract_retrieval", retrieve).evidences)

            # 4. Consistency audit + fraud aggregation (store only).
            def audit() -> AgentOutput:
                findings = audit_consistency(store)
                gaps, notes = evidence_gaps(store)
                fraud, _, _ = score_fraud(findings, cross_check_possible=not gaps)
                store.fraud = fraud
                store.consistency = consistency_block(findings, gaps, notes)
                return AgentOutput()
            self._stage(stages, "consistency_fraud", audit)
        else:
            for name in ["form_agent", "image_agent", "document_agent", "policy_agent", "consistency_fraud"]:
                stages.append(StageResult(stage=name, status="skipped", duration_ms=0.0,
                                          message="skipped: fatal intake error"))
            # The evidence-requirement clause is still retrieved so the rejection can cite it.
            def retrieve_requirement() -> AgentOutput:
                hit = self.contract.retrieve_for_claim(None, "")["evidence_requirement"]
                return AgentOutput(evidences=[clause_evidence(hit[0], "evidence_requirement", hit[1], hit[2],
                                                              self.contract_ref)] if hit else [])
            add(self._stage(stages, "contract_retrieval", retrieve_requirement).evidences)
            store.fraud.risk_band = "unknown"

        # 5. Schema validation of the store.
        t0 = time.perf_counter()
        schema_errors = validate_store(store)
        stages.append(StageResult(stage="store_validation", status="failed" if schema_errors else "ok",
                                  duration_ms=round((time.perf_counter() - t0) * 1000, 3),
                                  error_state=ErrorState.EXTRACTION_FAILED if schema_errors else None,
                                  message="; ".join(schema_errors)))

        # 6. Blind arbiter + citation validation.
        rejected: list[dict] = []
        t0 = time.perf_counter()
        try:
            decision = self.arbiter(store)
            errors = validate_decision(decision, store) + schema_errors
        except Exception as exc:
            decision = ClaimDecision(claim_id=store.claim_id, decision=Decision.UNDETERMINED, route=Route.HUMAN_REVIEW,
                           fraud_score=store.fraud.score, fraud_risk="unknown", citations=["ev-form-intake-validation"],
                           confidence=0.0, needs_human_review=True, explanation="arbiter crashed")
            errors = [f"arbiter raised {type(exc).__name__}: {exc}"]
        arb_ms = (time.perf_counter() - t0) * 1000
        if errors:
            rejected.append({"stage": "arbiter", "errors": errors, "output": decision.model_dump(mode="json")})
            decision = safe_fallback(decision, store, errors)
        stages.append(StageResult(stage="arbiter", status="failed" if errors else "ok", duration_ms=round(arb_ms, 3),
                                  error_state=ErrorState.CITATION_INVALID if errors else None,
                                  message="; ".join(errors)))

        # 7. Letter (template, optionally reworded by Claude under validation).
        t0 = time.perf_counter()
        letter = template_letter(decision, store)
        usage: dict = {}
        if self.use_llm:
            res = llm.rewrite_letter(decision, store)
            if "error" in res:
                usage = {"error": res["error"]}
            else:
                problems = accept_llm_letter(res["text"], decision)
                usage = {k: res[k] for k in ("model", "input_tokens", "output_tokens", "latency_ms")}
                usage["cost_usd"] = round(llm.estimate_cost_usd(res["model"], res["input_tokens"], res["output_tokens"]), 5)
                if problems:
                    rejected.append({"stage": "llm_letter", "errors": problems, "output": res["text"]})
                else:
                    letter = res["text"]
        stages.append(StageResult(stage="letter", status="ok", duration_ms=round((time.perf_counter() - t0) * 1000, 3),
                                  message=usage.get("error", "llm" if usage.get("model") else "template")))
        return RunResult(decision=decision, store=store, stages=stages, letter=letter,
                         rejected_outputs=rejected, llm_usage=usage)
