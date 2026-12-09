import builtins
import copy
import json
import pathlib
import shutil
from pathlib import Path

import pytest

from vericlaim import orchestrator as orch_mod
from vericlaim.arbiter import arbitrate
from vericlaim.audit import Finding, score_fraud
from vericlaim.contract_rag import ContractIndex
from vericlaim.intake import load_dataset, load_policies, normalise_claim
from vericlaim.letter import accept_llm_letter
from vericlaim.orchestrator import Orchestrator
from vericlaim.schemas import ErrorState
from vericlaim.validator import validate_store

ROOT = Path(__file__).resolve().parent.parent
DS = ROOT / "data" / "synthetic-dataset"
CONTRACT = DS / "contracts" / "auto-policy-synthetic.md"
EXPECTED = {e["claim_id"]: e for e in json.loads((DS / "expected-results.json").read_text())}


@pytest.fixture(scope="module")
def orc():
    return Orchestrator(CONTRACT, use_llm=False)


@pytest.fixture(scope="module")
def runs(orc):
    return {c.claim_id: orc.run(c) for c in load_dataset(DS)}


def raw_claims():
    return json.loads((DS / "claims.json").read_text())


def run_raw(orc, raw, base=DS):
    return orc.run(normalise_claim(raw, base, load_policies(DS / "policies.json"), "test"))


# ---------------------------------------------------------- the four cases
@pytest.mark.parametrize("cid", sorted(EXPECTED))
def test_synthetic_cases_match_expected(runs, cid):
    d, exp = runs[cid].decision, EXPECTED[cid]
    assert d.decision.value == exp["coverage_decision"]
    assert d.route.value == exp["route"]
    assert d.fraud_risk == exp["fraud_risk"]
    assert set(exp["required_citations"]) <= set(d.citations)


def test_case_001_applies_deductible(runs):
    d = runs["CLM-SYN-001"].decision
    assert d.eligible_amount_eur == 1550 and not d.needs_human_review


def test_case_003_never_accuses(runs):
    d = runs["CLM-SYN-003"].decision
    assert d.decision.value == "undetermined" and "not proof of fraud" in d.explanation
    assert d.fraud_score < 1.0


# ------------------------------------------------------------ traceability
def test_every_citation_exists_in_store(runs):
    for r in runs.values():
        ids, clauses = r.store.ids(), r.store.clause_ids()
        for c in r.decision.citations:
            assert c in ids or c in clauses, c


def test_store_matches_json_schema(runs):
    for r in runs.values():
        assert validate_store(r.store) == []


def test_arbiter_is_blind_to_raw_files(runs, monkeypatch):
    """Re-run the arbiter with all file access disabled: the decision must not change."""
    stores = {cid: r.store for cid, r in runs.items()}

    def forbidden(*a, **k):
        raise AssertionError("arbiter tried to read a file")
    monkeypatch.setattr(builtins, "open", forbidden)
    monkeypatch.setattr(pathlib.Path, "open", forbidden)
    monkeypatch.setattr(pathlib.Path, "read_text", forbidden)
    monkeypatch.setattr(pathlib.Path, "read_bytes", forbidden)
    for cid, store in stores.items():
        assert arbitrate(store).model_dump() == runs[cid].decision.model_dump()


def test_invented_citation_is_rejected():
    def lying_arbiter(store):
        d = arbitrate(store)
        return d.model_copy(update={"citations": d.citations + ["ev-invented-proof", "C-99"]})
    res = Orchestrator(CONTRACT, use_llm=False, arbiter=lying_arbiter).run(load_dataset(DS)[0])
    assert res.decision.route.value == "human_review"
    assert ErrorState.CITATION_INVALID in res.decision.error_states
    assert res.rejected_outputs and "ev-invented-proof" in str(res.rejected_outputs[0]["errors"])
    assert "ev-invented-proof" not in res.decision.citations


def test_crashing_arbiter_is_contained():
    def broken(store):
        raise RuntimeError("boom")
    res = Orchestrator(CONTRACT, use_llm=False, arbiter=broken).run(load_dataset(DS)[0])
    assert res.decision.route.value == "human_review" and res.rejected_outputs


# ------------------------------------------------------------ perturbations
def test_missing_attachment_goes_to_human(orc):
    raw = copy.deepcopy(raw_claims()[0])
    raw["attachments"] = ["../sample-claim/does-not-exist.svg", "../sample-claim/repair-estimate.txt"]
    res = run_raw(orc, raw)
    assert res.decision.route.value == "human_review"
    assert any("not found" in m for m in res.store.first("intake_validation").attributes["messages"])


def test_date_outside_policy_is_declined(orc):
    raw = copy.deepcopy(raw_claims()[0])
    raw["incident"]["date"] = "2025-11-17"
    res = run_raw(orc, raw)
    assert res.decision.decision.value == "not_covered" and "C-01" in res.decision.citations


def test_unreadable_image_is_low_quality(orc, tmp_path):
    shutil.copy(ROOT / "data/sample-claim/repair-estimate.txt", tmp_path / "estimate.txt")
    (tmp_path / "photo.png").write_bytes(b"not an image")
    raw = copy.deepcopy(raw_claims()[0])
    raw["attachments"] = ["photo.png", "estimate.txt"]
    res = run_raw(orc, raw, base=tmp_path)
    assert res.decision.route.value == "human_review"
    assert ErrorState.LOW_QUALITY in res.decision.error_states


def test_missing_description_is_invalid_input(orc):
    raw = copy.deepcopy(raw_claims()[0])
    raw["incident"]["description"] = ""
    res = run_raw(orc, raw)
    assert ErrorState.INVALID_INPUT in res.decision.error_states
    assert "C-03" in res.decision.citations


def test_agent_crash_is_traced_not_fatal(monkeypatch):
    def crash(_):
        raise RuntimeError("vision model unavailable")
    monkeypatch.setattr(orch_mod, "analyse_images", crash)
    res = Orchestrator(CONTRACT, use_llm=False).run(load_dataset(DS)[0])
    stage = next(s for s in res.stages if s.stage == "image_agent")
    assert stage.status == "failed" and stage.error_state == ErrorState.EXTRACTION_FAILED
    assert res.decision is not None  # the run completes with an observable state


# ------------------------------------------------------------ components
def test_contract_retrieval_gates_by_peril():
    idx = ContractIndex(CONTRACT)
    col = idx.retrieve_for_claim("collision", "lateral impact")
    assert col["coverage"][0].clause_id == "C-01" and col["exclusion"] is None
    assert col["deductible"][0].clause_id == "C-05"
    mech = idx.retrieve_for_claim("mechanical_failure", "engine failure")
    assert mech["exclusion"][0].clause_id == "C-02" and mech["coverage"] is None
    assert idx.retrieve_for_claim("glass", "windscreen")["coverage"] is None


def test_fraud_score_is_noisy_or_and_bounded():
    f1 = Finding(code="estimate_predates_incident", description="x", material=True)
    f2 = Finding(code="amount_inflated_major", description="y", material=True)
    one, _, _ = score_fraud([f1], True)
    two, _, band = score_fraud([f1, f2], True)
    assert 0 < one.score < two.score < 1 and band == "high"
    none, _, _ = score_fraud([], True)
    assert none.score == 0


def test_llm_letter_with_invented_reference_is_rejected(runs):
    d = runs["CLM-SYN-001"].decision
    bad = "Dear customer, under clause C-09 and ev-made-up your claim is covered for 1550 EUR. " * 2
    assert accept_llm_letter(bad, d)
    good = "Dear customer, your claim is covered under clauses C-01 and C-05. The eligible amount is 1550 EUR after the deductible."
    assert accept_llm_letter(good, d) == []
