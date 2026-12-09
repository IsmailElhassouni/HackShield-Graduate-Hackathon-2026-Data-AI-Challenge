import json

import pytest
from fastapi.testclient import TestClient

from vericlaim.portal import create_app, process_all


@pytest.fixture(scope="module")
def runs():
    return process_all()


@pytest.fixture
def client(runs, tmp_path):
    log = tmp_path / "reviews.jsonl"
    c = TestClient(create_app(runs, review_log=log))
    c.log = log
    return c


def test_queue_lists_only_claims_for_review(client, runs):
    page = client.get("/").text
    for cid, (_, r) in runs.items():
        assert (f"/claims/{cid}'" in page) == r.decision.needs_human_review
    assert "CLM-SYN-003" in page and "CLM-SYN-001'" not in page


def test_claim_page_resolves_every_citation(client, runs):
    for cid, (_, r) in runs.items():
        page = client.get(f"/claims/{cid}").text
        assert "not in the EvidenceStore" not in page, cid
        for c in r.decision.citations:
            assert c in page


def test_review_is_logged_with_override_flag(client):
    resp = client.post("/claims/CLM-SYN-003/review", data={
        "reviewer": "tester", "final_decision": "not_covered", "final_amount_eur": "",
        "note": "Estimate predates incident, see ev-pdf-estimate-date."}, follow_redirects=False)
    assert resp.status_code == 303
    entry = json.loads(client.log.read_text().splitlines()[-1])
    assert entry["machine_decision"] == "undetermined" and entry["overrides_machine"] is True
    assert "tester" in client.get("/claims/CLM-SYN-003").text
    assert client.get("/api/claims/CLM-SYN-003").json()["reviews"][0]["final_decision"] == "not_covered"


@pytest.mark.parametrize("form,msg", [
    ({"reviewer": "t", "final_decision": "covered", "note": "short"}, "justification"),
    ({"reviewer": "t", "final_decision": "approved", "note": "long enough note"}, "Final decision"),
    ({"reviewer": "t", "final_decision": "not_covered", "final_amount_eur": "100", "note": "long enough note"}, "Only a covered"),
    ({"reviewer": "t", "final_decision": "covered", "final_amount_eur": "abc", "note": "long enough note"}, "number"),
])
def test_invalid_review_is_rejected_and_not_logged(client, form, msg):
    resp = client.post("/claims/CLM-SYN-002/review", data=form)
    assert msg in resp.text
    assert not client.log.exists()


def test_unknown_claim_is_404(client):
    assert client.get("/claims/NOPE").status_code == 404
    assert client.post("/claims/NOPE/review", data={"reviewer": "t", "final_decision": "covered",
                                                    "note": "long enough note"}).status_code == 404
