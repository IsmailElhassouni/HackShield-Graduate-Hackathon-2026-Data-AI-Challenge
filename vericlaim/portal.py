"""Review portal for the human reviewer (advanced level of the brief).

  python -m vericlaim portal            # http://127.0.0.1:8000

On start-up every claim of the dev and held-out splits (and the sample claim)
is processed by the orchestrator. The portal shows the review queue (claims
routed to human or fraud review), and for each claim the decision, the
citations resolved against the EvidenceStore, the fraud signals, the stage
trace and the draft letter. A reviewer records a final decision with a
mandatory justification; reviews are appended to results/reviews.jsonl and
never overwrite the machine decision, so both stay auditable.

Prototype limits: no authentication (the reviewer name is free text), one
process, data kept in memory plus the append-only review log.
"""

from __future__ import annotations

import html
import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from .intake import load_dataset, load_single_claim
from .orchestrator import Orchestrator, RunResult
from .schemas import Decision

ROOT = Path(__file__).resolve().parent.parent
CONTRACT = ROOT / "data" / "synthetic-dataset" / "contracts" / "auto-policy-synthetic.md"
REVIEW_LOG = ROOT / "results" / "reviews.jsonl"
FINAL_DECISIONS = [d.value for d in Decision]
MIN_NOTE = 10

CSS = """
body{font-family:system-ui,Segoe UI,sans-serif;margin:0;color:#1f2933;background:#f5f7fa}
header{background:#102a43;color:#fff;padding:12px 32px}header a{color:#fff;text-decoration:none;margin-right:18px}
main{max-width:1150px;margin:24px auto;padding:0 24px}
h1{font-size:21px}h2{font-size:16px;margin-top:28px;border-bottom:1px solid #d9e2ec;padding-bottom:4px}
table{border-collapse:collapse;width:100%;font-size:13px;background:#fff}
th,td{border-bottom:1px solid #e4e7eb;padding:6px 8px;text-align:left;vertical-align:top}th{background:#f0f4f8}
.pill{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;border:1px solid #bcccdc}
.covered{background:#e3f9e5}.not_covered{background:#ffe3e3}.undetermined{background:#fff3c4}
.fraud_review{background:#ffe3e3}.human_review{background:#fff3c4}.automatic{background:#e3f9e5}
.box{background:#fff;border:1px solid #d9e2ec;border-radius:6px;padding:12px 16px}
pre{white-space:pre-wrap;font-size:13px}code{font-size:12px}
form label{display:block;margin-top:8px;font-size:13px}input,select,textarea{font:inherit;padding:4px;width:100%;box-sizing:border-box}
button{margin-top:10px;padding:6px 16px;font:inherit;cursor:pointer}
.muted{color:#52606d;font-size:12px}.err{color:#a61b1b}
"""


def esc(v) -> str:
    return html.escape("" if v is None else str(v))


def pill(v: str) -> str:
    return f"<span class='pill {esc(v)}'>{esc(v)}</span>"


class ReviewBook:
    """Append-only log of human reviews."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    def all(self) -> list[dict]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue  # a damaged line never hides the others
        return out

    def for_claim(self, claim_id: str) -> list[dict]:
        return [r for r in self.all() if r.get("claim_id") == claim_id]

    def add(self, entry: dict) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def process_all(contract: Path = CONTRACT) -> dict[str, tuple[str, RunResult]]:
    orc = Orchestrator(contract, use_llm=False)
    runs: dict[str, tuple[str, RunResult]] = {}
    for split, d in [("dev", ROOT / "data" / "synthetic-dataset"), ("holdout", ROOT / "data" / "holdout")]:
        for c in load_dataset(d):
            runs[c.claim_id] = (split, orc.run(c))
    sample = ROOT / "data" / "sample-claim" / "claim.json"
    if sample.exists():
        c = load_single_claim(sample)
        runs.setdefault(c.claim_id, ("sample", orc.run(c)))
    return runs


def create_app(runs: dict[str, tuple[str, RunResult]] | None = None, review_log: Path = REVIEW_LOG) -> FastAPI:
    app = FastAPI(title="VeriClaim review portal")
    data = runs if runs is not None else process_all()
    book = ReviewBook(review_log)

    def page(title: str, body: str) -> HTMLResponse:
        return HTMLResponse(f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{esc(title)}</title>"
                            f"<style>{CSS}</style></head><body><header><b>VeriClaim</b> &nbsp; "
                            f"<a href='/'>Review queue</a><a href='/claims'>All claims</a>"
                            f"<a href='/api/claims'>JSON</a></header><main>{body}"
                            f"<p class='muted'>Synthetic data only. Prototype: no authentication.</p></main></body></html>")

    def get(cid: str) -> tuple[str, RunResult]:
        if cid not in data:
            raise HTTPException(404, f"unknown claim {cid}")
        return data[cid]

    def latest_review(cid: str) -> dict | None:
        r = book.for_claim(cid)
        return r[-1] if r else None

    def rows(ids: list[str]) -> str:
        out = ["<table><tr><th>Claim</th><th>Split</th><th>Machine decision</th><th>Route</th>"
               "<th>Fraud</th><th>Confidence</th><th>Human review</th></tr>"]
        for cid in ids:
            split, r = data[cid]
            d, rev = r.decision, latest_review(cid)
            status = (f"{pill(rev['final_decision'])} by {esc(rev['reviewer'])}" if rev else "<i>pending</i>"
                      if d.needs_human_review else "<span class='muted'>not required</span>")
            out.append(f"<tr><td><a href='/claims/{esc(cid)}'>{esc(cid)}</a></td><td>{esc(split)}</td>"
                       f"<td>{pill(d.decision.value)}</td><td>{pill(d.route.value)}</td>"
                       f"<td>{d.fraud_score:.2f} ({esc(d.fraud_risk)})</td><td>{d.confidence:.2f}</td><td>{status}</td></tr>")
        return "".join(out) + "</table>"

    @app.get("/", response_class=HTMLResponse)
    def queue():
        ids = [cid for cid, (_, r) in data.items() if r.decision.needs_human_review]
        # fraud review first, then the highest score
        ids.sort(key=lambda c: (data[c][1].decision.route.value != "fraud_review", -data[c][1].decision.fraud_score))
        pending = sum(1 for c in ids if latest_review(c) is None)
        return page("Review queue", f"<h1>Review queue</h1><p>{len(ids)} claims routed to a human, {pending} "
                    f"pending. Fraud review first.</p>{rows(ids)}")

    @app.get("/claims", response_class=HTMLResponse)
    def all_claims():
        return page("All claims", f"<h1>All processed claims ({len(data)})</h1>{rows(sorted(data))}")

    @app.get("/claims/{cid}", response_class=HTMLResponse)
    def claim(cid: str, error: str = ""):
        split, r = get(cid)
        d, store = r.decision, r.store
        ids = store.ids()
        cites = []
        for c in d.citations:
            ev = store.get(c)
            if ev:
                cites.append(f"<li><a href='#{esc(c)}'><code>{esc(c)}</code></a>: {esc(ev.claim)}</li>")
            elif c in store.clause_ids():
                cites.append(f"<li><code>{esc(c)}</code> (contract clause, see evidence below)</li>")
            else:
                cites.append(f"<li class='err'><code>{esc(c)}</code>: not in the EvidenceStore</li>")
        signals = "".join(
            f"<tr><td><code>{esc(s.code)}</code></td><td>{s.weight:.2f}</td><td>{esc(s.description)}</td>"
            f"<td>{' '.join(f'<a href=#{esc(e)}><code>{esc(e)}</code></a>' for e in s.evidence_ids if e in ids)}</td></tr>"
            for s in store.fraud.details) or "<tr><td colspan=4 class='muted'>no fraud signal</td></tr>"
        evs = "".join(
            f"<tr id='{esc(e.evidence_id)}'><td><code>{esc(e.evidence_id)}</code></td><td>{esc(e.source_type)}</td>"
            f"<td>{esc(e.claim)}</td><td>{e.confidence:.2f}</td><td class='muted'>{esc(e.source_ref)}</td></tr>"
            for e in store.evidences)
        stages = "".join(
            f"<tr><td>{esc(s.stage)}</td><td>{esc(s.status)}</td><td>{s.duration_ms:.2f}</td>"
            f"<td>{esc(s.error_state.value if s.error_state else '')}</td><td class='muted'>{esc(s.message)}</td></tr>"
            for s in r.stages)
        issues = "".join(f"<li>{esc(i)}</li>" for i in store.consistency.issues) or "<li class='muted'>none</li>"
        reasoning = "".join(f"<li>{esc(x)}</li>" for x in d.reasoning)
        history = "".join(
            f"<tr><td>{esc(h['reviewed_at'])}</td><td>{esc(h['reviewer'])}</td><td>{pill(h['final_decision'])}</td>"
            f"<td>{esc(h.get('final_amount_eur'))}</td><td>{'yes' if h['overrides_machine'] else 'no'}</td>"
            f"<td>{esc(h['note'])}</td></tr>" for h in book.for_claim(cid))
        history = (f"<table><tr><th>When (UTC)</th><th>Reviewer</th><th>Final</th><th>Amount EUR</th>"
                   f"<th>Overrides machine</th><th>Justification</th></tr>{history}</table>"
                   if history else "<p class='muted'>No review yet.</p>")
        opts = "".join(f"<option value='{v}' {'selected' if v == d.decision.value else ''}>{v}</option>"
                       for v in FINAL_DECISIONS)
        amount = "" if d.eligible_amount_eur is None else f"{d.eligible_amount_eur:g}"
        err = f"<p class='err'>{esc(error)}</p>" if error else ""
        body = f"""
<h1>{esc(cid)} <span class='muted'>({esc(split)} split)</span></h1>
<div class='box'>Machine decision {pill(d.decision.value)} &nbsp; route {pill(d.route.value)} &nbsp;
fraud score <b>{d.fraud_score:.2f}</b> ({esc(d.fraud_risk)}) &nbsp; confidence {d.confidence:.2f}
{'' if d.eligible_amount_eur is None else f' &nbsp; eligible amount <b>{d.eligible_amount_eur:g} EUR</b>'}
<p>{esc(d.explanation)}</p><ul>{reasoning}</ul>
<p class='muted'>Error states: {esc(', '.join(e.value for e in d.error_states) or 'none')}.
A fraud score is a reason to look closer, never an accusation.</p></div>
<h2>Citations</h2><ul>{''.join(cites)}</ul>
<h2>Fraud signals</h2><table><tr><th>Signal</th><th>Weight</th><th>Meaning</th><th>Evidence</th></tr>{signals}</table>
<h2>Consistency audit ({esc(store.consistency.status)})</h2><ul>{issues}</ul>
<h2>Human decision</h2>{history}
<form method='post' action='/claims/{esc(cid)}/review' class='box'>{err}
<label>Reviewer<input name='reviewer' required maxlength='80'></label>
<label>Final decision<select name='final_decision'>{opts}</select></label>
<label>Final eligible amount, EUR (empty if none)<input name='final_amount_eur' value='{amount}'></label>
<label>Justification (required, at least {MIN_NOTE} characters; cite evidence ids)<textarea name='note' rows='3' required></textarea></label>
<button type='submit'>Record review</button></form>
<h2>Draft letter</h2><div class='box'><pre>{esc(r.letter)}</pre></div>
<h2>EvidenceStore ({len(store.evidences)} items)</h2>
<table><tr><th>Evidence id</th><th>Source</th><th>Claim</th><th>Confidence</th><th>Source ref</th></tr>{evs}</table>
<h2>Stage trace ({r.wall_ms:.2f} ms)</h2>
<table><tr><th>Stage</th><th>Status</th><th>ms</th><th>Error state</th><th>Message</th></tr>{stages}</table>"""
        return page(cid, body)

    @app.post("/claims/{cid}/review")
    def review(cid: str, reviewer: str = Form(...), final_decision: str = Form(...),
               note: str = Form(...), final_amount_eur: str = Form("")):
        _, r = get(cid)
        reviewer, note, final_amount_eur = reviewer.strip(), note.strip(), final_amount_eur.strip()
        problem = ""
        amount: float | None = None
        if not reviewer:
            problem = "Reviewer is required."
        elif final_decision not in FINAL_DECISIONS:
            problem = f"Final decision must be one of {', '.join(FINAL_DECISIONS)}."
        elif len(note) < MIN_NOTE:
            problem = f"The justification must have at least {MIN_NOTE} characters."
        elif final_amount_eur:
            try:
                amount = float(final_amount_eur.replace(",", "."))
                if amount < 0:
                    problem = "The amount cannot be negative."
            except ValueError:
                problem = "The amount must be a number."
        if not problem and final_decision != "covered" and amount:
            problem = "Only a covered claim can have an eligible amount."
        if problem:
            from urllib.parse import quote
            return RedirectResponse(f"/claims/{cid}?error={quote(problem)}", status_code=303)
        book.add({
            "claim_id": cid,
            "reviewed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "reviewer": reviewer,
            "final_decision": final_decision,
            "final_amount_eur": amount,
            "note": note,
            "machine_decision": r.decision.decision.value,
            "machine_route": r.decision.route.value,
            "machine_amount_eur": r.decision.eligible_amount_eur,
            "overrides_machine": final_decision != r.decision.decision.value
                                 or (amount is not None and amount != r.decision.eligible_amount_eur),
        })
        return RedirectResponse(f"/claims/{cid}", status_code=303)

    @app.get("/api/claims")
    def api_claims():
        return JSONResponse([{**data[c][1].decision.model_dump(mode="json"), "split": data[c][0],
                              "human_review": latest_review(c)} for c in sorted(data)])

    @app.get("/api/claims/{cid}")
    def api_claim(cid: str):
        split, r = get(cid)
        return JSONResponse({"split": split, **r.to_dict(), "reviews": book.for_claim(cid)})

    return app


def serve(host: str = "127.0.0.1", port: int = 8000) -> None:
    import uvicorn
    uvicorn.run(create_app(), host=host, port=port)
