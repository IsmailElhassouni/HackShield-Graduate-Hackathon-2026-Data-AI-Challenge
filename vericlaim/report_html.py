"""Static HTML dashboard of evaluation results (results/dashboard.html). No server needed."""

from __future__ import annotations

import html
from pathlib import Path

CSS = """
body{font-family:system-ui,Segoe UI,sans-serif;margin:32px;color:#1f2933;max-width:1200px}
h1{font-size:22px}h2{font-size:17px;margin-top:32px;border-bottom:1px solid #d9e2ec;padding-bottom:4px}
.tiles{display:flex;flex-wrap:wrap;gap:12px}.tile{border:1px solid #d9e2ec;border-radius:6px;padding:10px 14px;min-width:140px}
.tile b{display:block;font-size:20px}.tile span{font-size:12px;color:#52606d}
table{border-collapse:collapse;width:100%;font-size:13px;margin-top:8px}th,td{border-bottom:1px solid #e4e7eb;padding:6px;text-align:left;vertical-align:top}
th{background:#f5f7fa}.ok{color:#18794e;font-weight:600}.err{color:#b42318;font-weight:600}code{font-size:12px}
.small{font-size:12px;color:#52606d}
"""


def _pct(v) -> str:
    return "n/a" if v is None else f"{v * 100:.0f}%"


def _split(name: str, data: dict) -> str:
    m = data["metrics"]
    tiles = [
        ("Decision accuracy", _pct(m["decision_accuracy"])), ("Route accuracy", _pct(m["route_accuracy"])),
        ("Fraud band accuracy", _pct(m["fraud_risk_band_accuracy"])),
        ("Required clauses cited", _pct(m["required_citation_recall"])),
        ("Human/fraud review rate", _pct(m["human_review_rate"])),
        ("Invalid-citation decisions", str(m["decisions_with_invalid_citation"])),
        ("Citations supporting the decision", _pct(m.get("citation_support_rate"))),
        ("Rejected / regenerated outputs", f"{m.get('rejected_outputs', 0)} / {m.get('regenerated_outputs', 0)}"),
        ("Fraud-review F1", "n/a" if m["fraud_review_binary"]["f1"] is None else f"{m['fraud_review_binary']['f1']:.2f}"),
        ("Latency mean / p95", f"{m['latency_ms']['mean']:.1f} / {m['latency_ms']['p95']:.1f} ms"),
    ]
    out = [f"<h2>{html.escape(name)} split ({m['n_claims']} claims)</h2><div class='tiles'>"]
    out += [f"<div class='tile'><b>{v}</b><span>{html.escape(k)}</span></div>" for k, v in tiles]
    out.append("</div><table><tr><th>Claim</th><th>Case</th><th>Decision</th><th>Route</th><th>Fraud</th>"
               "<th>Eligible</th><th>Clauses cited</th><th>Result</th><th>Explanation</th></tr>")
    for r in data["rows"]:
        ok = r["decision_ok"] and r["route_ok"] and r["citations_ok"] and r["amount_ok"]
        exp = f"<div class='small'>expected {r['expected_decision']} / {r['expected_route']} / {r['expected_fraud_risk']}</div>"
        out.append(
            f"<tr><td><code>{r['claim_id']}</code></td><td class='small'>{html.escape(r['perturbation'])}</td>"
            f"<td>{r['decision']}{exp}</td><td>{r['route']}</td><td>{r['fraud_score']:.2f} ({r['fraud_risk']})</td>"
            f"<td>{'' if r['eligible_amount'] is None else f'{r['eligible_amount']:g} EUR'}</td>"
            f"<td>{', '.join(r['clause_citations'])}</td>"
            f"<td class='{'ok' if ok else 'err'}'>{'correct' if ok else 'error'}</td>"
            f"<td class='small'>{html.escape(r['explanation'])}</td></tr>")
    out.append("</table>")
    cm = m["route_confusion_matrix"]
    routes = list(cm)
    out.append("<p class='small'>Route confusion matrix (rows expected, columns predicted)</p><table style='width:auto'><tr><th></th>"
               + "".join(f"<th>{c}</th>" for c in routes) + "</tr>")
    for e in routes:
        out.append(f"<tr><th>{e}</th>" + "".join(f"<td>{cm[e][p]}</td>" for p in routes) + "</tr>")
    out.append("</table>")
    return "".join(out)


def write_dashboard(summary: dict, path: Path) -> None:
    ex = summary["sample_claim_extraction"]
    parts = [f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>VeriClaim evaluation</title><style>{CSS}</style>"
             "</head><body><h1>VeriClaim evaluation dashboard</h1>"
             "<p class='small'>Synthetic data only. Fraud scores are risk indicators for routing, not proof of fraud.</p>"]
    for name in ("dev", "holdout"):
        parts.append(_split(name, summary[name]))
    parts.append("<h2>Sample-claim extraction vs expected EvidenceStore</h2><table><tr><th>Field</th><th>Expected</th><th>Got</th><th></th></tr>")
    for k, v in ex["fields"].items():
        parts.append(f"<tr><td>{k}</td><td>{v['expected']}</td><td>{v['got']}</td>"
                     f"<td class='{'ok' if v['match'] else 'err'}'>{'match' if v['match'] else 'differs'}</td></tr>")
    parts.append("</table><h2>Fraud-weight sensitivity (dev + holdout)</h2><table style='width:auto'>"
                 "<tr><th>Weight scale</th><th>Route accuracy</th><th>Fraud band accuracy</th></tr>")
    for s in summary["weight_sensitivity"]:
        parts.append(f"<tr><td>x{s['weight_scale']}</td><td>{_pct(s['route_accuracy'])}</td><td>{_pct(s['fraud_band_accuracy'])}</td></tr>")
    parts.append("</table></body></html>")
    path.write_text("".join(parts), encoding="utf-8")
