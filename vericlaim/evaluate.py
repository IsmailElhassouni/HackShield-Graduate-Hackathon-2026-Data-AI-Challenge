"""Evaluation harness: runs a labelled split and computes the metrics listed in
RESULTS_EXPECTATIONS.md (decision, routing, citations, fraud, extraction,
latency, failures, cost)."""

from __future__ import annotations

import json
import statistics
from pathlib import Path

from .audit import HIGH_THRESHOLD, MEDIUM_THRESHOLD, WEIGHTS
from . import audit
from .intake import load_dataset, load_single_claim
from .orchestrator import Orchestrator, RunResult
from .support import check_support
from .validator import CLAUSE_RE, validate_decision

ROUTES = ["automatic", "human_review", "fraud_review"]


def _p95(xs: list[float]) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(0.95 * (len(xs) - 1))))] if xs else 0.0


def run_split(dataset_dir: Path, contract: Path, repeats: int = 5, use_llm: bool = False) -> dict:
    dataset_dir = Path(dataset_dir)
    labels = {e["claim_id"]: e for e in json.loads((dataset_dir / "expected-results.json").read_text(encoding="utf-8"))}
    orc = Orchestrator(contract, use_llm=use_llm)
    rows, runs = [], {}
    latencies: dict[str, list[float]] = {}
    for claim in load_dataset(dataset_dir):
        result: RunResult | None = None
        for _ in range(repeats):
            result = orc.run(claim)
            latencies.setdefault(claim.claim_id, []).append(result.wall_ms)
        assert result is not None
        runs[claim.claim_id] = result
        d = result.decision
        exp = labels.get(claim.claim_id, {})
        clause_cites = [c for c in d.citations if CLAUSE_RE.match(c)]
        retrieved = sorted(result.store.clause_ids())
        required = exp.get("required_citations", [])
        rows.append({
            "claim_id": claim.claim_id,
            "perturbation": exp.get("perturbation", ""),
            "expected_decision": exp.get("coverage_decision"), "decision": d.decision.value,
            "expected_route": exp.get("route"), "route": d.route.value,
            "expected_fraud_risk": exp.get("fraud_risk"), "fraud_risk": d.fraud_risk,
            "fraud_score": d.fraud_score,
            "expected_amount": exp.get("eligible_amount_eur"), "eligible_amount": d.eligible_amount_eur,
            "required_citations": required, "clause_citations": clause_cites, "retrieved_clauses": retrieved,
            "citations": d.citations,
            "citation_errors": validate_decision(d, result.store),
            "support": check_support(d, result.store),
            "decision_ok": d.decision.value == exp.get("coverage_decision"),
            "route_ok": d.route.value == exp.get("route"),
            "risk_ok": d.fraud_risk == exp.get("fraud_risk"),
            "citations_ok": set(required) <= set(clause_cites),
            # Only scored when the label states an amount (the public dev labels do not).
            "amount_ok": ("eligible_amount_eur" not in exp)
                         or (d.eligible_amount_eur is not None
                             and abs(exp["eligible_amount_eur"] - d.eligible_amount_eur) < 0.01),
            "retrieval_recall": (len(set(required) & set(retrieved)) / len(required)) if required else None,
            "error_states": [s.value for s in d.error_states],
            "rejected_outputs": len(result.rejected_outputs),
            "regenerated": any(st.stage == "arbiter" and st.status == "partial" for st in result.stages),
            "explanation": d.explanation,
            "latency_ms_mean": round(statistics.mean(latencies[claim.claim_id]), 3),
            "llm_usage": result.llm_usage,
        })
    return {"rows": rows, "runs": runs, "latencies": latencies, "metrics": metrics(rows, runs, latencies)}


def metrics(rows: list[dict], runs: dict[str, RunResult], latencies: dict[str, list[float]]) -> dict:
    n = len(rows)
    acc = lambda k: round(sum(r[k] for r in rows) / n, 3) if n else None  # noqa: E731
    all_ok = sum(r["decision_ok"] and r["route_ok"] and r["citations_ok"] and r["amount_ok"] for r in rows)

    # Route confusion matrix (rows = expected, cols = predicted).
    cm = {e: {p: 0 for p in ROUTES} for e in ROUTES}
    for r in rows:
        cm[r["expected_route"]][r["route"]] += 1
    route_prf = {}
    for c in ROUTES:
        tp = cm[c][c]
        fp = sum(cm[e][c] for e in ROUTES if e != c)
        fn = sum(cm[c][p] for p in ROUTES if p != c)
        p = tp / (tp + fp) if tp + fp else None
        rc = tp / (tp + fn) if tp + fn else None
        route_prf[c] = {"precision": None if p is None else round(p, 3), "recall": None if rc is None else round(rc, 3),
                        "support": tp + fn}

    # Fraud as a binary task: positive = case expected to go to fraud review.
    tp = sum(r["expected_route"] == "fraud_review" and r["route"] == "fraud_review" for r in rows)
    fp = sum(r["expected_route"] != "fraud_review" and r["route"] == "fraud_review" for r in rows)
    fn = sum(r["expected_route"] == "fraud_review" and r["route"] != "fraud_review" for r in rows)
    tn = n - tp - fp - fn
    prec = tp / (tp + fp) if tp + fp else None
    rec = tp / (tp + fn) if tp + fn else None
    f1 = 2 * prec * rec / (prec + rec) if prec and rec else None

    all_cites = [c for r in rows for c in r["citations"]]
    invalid = sum(len(r["citation_errors"]) > 0 for r in rows)
    all_lat = [x for xs in latencies.values() for x in xs]
    stage_fail: dict[str, list[int]] = {}
    for res in runs.values():
        for s in res.stages:
            if s.status == "skipped":
                continue
            stage_fail.setdefault(s.stage, []).append(int(s.status in {"failed", "partial"}))
    llm_costs = [r["llm_usage"].get("cost_usd", 0.0) for r in rows if r["llm_usage"]]
    retr = [r["retrieval_recall"] for r in rows if r["retrieval_recall"] is not None]
    return {
        "n_claims": n,
        "decision_accuracy": acc("decision_ok"),
        "route_accuracy": acc("route_ok"),
        "fraud_risk_band_accuracy": acc("risk_ok"),
        "required_citation_recall": acc("citations_ok"),
        "eligible_amount_exact_match": acc("amount_ok"),
        "fully_correct_rate": round(all_ok / n, 3) if n else None,
        "human_review_rate": round(sum(r["route"] != "automatic" for r in rows) / n, 3) if n else None,
        "automatic_rate": round(sum(r["route"] == "automatic" for r in rows) / n, 3) if n else None,
        "decisions_with_invalid_citation": invalid,
        "citations_total": len(all_cites),
        "citation_existence_rate": 1.0 if not invalid else round(1 - invalid / n, 3),
        "contract_retrieval_recall": round(statistics.mean(retr), 3) if retr else None,
        "rejected_outputs": sum(r["rejected_outputs"] for r in rows),
        "regenerated_outputs": sum(r["regenerated"] for r in rows),
        "schema_errors": sum(any(st.stage == "store_validation" and st.status == "failed" for st in res.stages)
                             for res in runs.values()),
        "citation_support_rate": round(sum(r["support"]["supporting"] for r in rows)
                                       / max(1, sum(r["support"]["citations"] for r in rows)), 3),
        "unsupported_citations": {r["claim_id"]: r["support"]["unsupported"] for r in rows if r["support"]["unsupported"]},
        "decisions_missing_required_support": {r["claim_id"]: r["support"]["missing"]
                                               for r in rows if r["support"]["missing"]},
        "route_confusion_matrix": cm,
        "route_precision_recall": route_prf,
        "fraud_review_binary": {"tp": tp, "fp": fp, "fn": fn, "tn": tn,
                                "precision": None if prec is None else round(prec, 3),
                                "recall": None if rec is None else round(rec, 3),
                                "f1": None if f1 is None else round(f1, 3)},
        "fraud_scores": {r["claim_id"]: r["fraud_score"] for r in rows},
        "fraud_thresholds": {"medium": MEDIUM_THRESHOLD, "high": HIGH_THRESHOLD},
        "latency_ms": {"mean": round(statistics.mean(all_lat), 3), "p95": round(_p95(all_lat), 3),
                       "max": round(max(all_lat), 3), "runs": len(all_lat)},
        "stage_failure_rate": {k: round(sum(v) / len(v), 3) for k, v in stage_fail.items()},
        "llm_cost_usd_per_claim": round(statistics.mean(llm_costs), 5) if llm_costs else 0.0,
    }


def extraction_check(sample_dir: Path, contract: Path) -> dict:
    """Field-level comparison with data/sample-claim/expected-evidence-store.json."""
    expected = json.loads((sample_dir / "expected-evidence-store.json").read_text(encoding="utf-8"))
    res = Orchestrator(contract, use_llm=False).run(load_single_claim(sample_dir / "claim.json"))
    store = res.store
    def img(stem):
        return store.get(f"ev-image-{stem}")
    est = store.first("estimate_amount")
    inc = store.first("incident_date")
    checks = {
        "incident_date": (expected["evidences"][0]["attributes"]["incident_date"],
                          inc.attributes["incident_date"] if inc else None),
        "estimate_amount_eur": (expected["evidences"][1]["attributes"]["amount_eur"],
                                est.attributes["amount_eur"] if est else None),
        "left_side_severity": ("moderate", img("damage-left-side").attributes["severity"] if img("damage-left-side") else None),
        "left_side_damage_present": (True, img("damage-left-side").attributes["damage_detected"] if img("damage-left-side") else None),
        "front_bumper_severity": ("none", img("damage-front-bumper").attributes["severity"] if img("damage-front-bumper") else None),
        "rear_view_severity": ("none", img("damage-rear-view").attributes["severity"] if img("damage-rear-view") else None),
        "coverage_collision": (True, "collision_damage" in (store.first("policy_coverage").attributes["coverage"]
                                                            if store.first("policy_coverage") else [])),
        "fraud_score_low": (True, store.fraud.score < MEDIUM_THRESHOLD),
        "consistency_status": (expected["consistency"]["status"], store.consistency.status),
    }
    fields = {k: {"expected": e, "got": g, "match": e == g} for k, (e, g) in checks.items()}
    return {"fields": fields, "exact_match_rate": round(sum(v["match"] for v in fields.values()) / len(fields), 3),
            "decision": res.decision.model_dump(mode="json")}


def weight_sensitivity(dataset_dirs: list[Path], contract: Path) -> list[dict]:
    """Re-run with all fraud weights scaled, to show how stable the routes are."""
    original = dict(WEIGHTS)
    out = []
    try:
        for scale in (0.6, 0.8, 1.0, 1.2, 1.4):
            for k in WEIGHTS:
                audit.WEIGHTS[k] = min(0.99, original[k] * scale)
            rows = [r for d in dataset_dirs for r in run_split(d, contract, repeats=1)["rows"]]
            out.append({"weight_scale": scale,
                        "route_accuracy": round(sum(r["route_ok"] for r in rows) / len(rows), 3),
                        "fraud_band_accuracy": round(sum(r["risk_ok"] for r in rows) / len(rows), 3)})
    finally:
        audit.WEIGHTS.update(original)
    return out
