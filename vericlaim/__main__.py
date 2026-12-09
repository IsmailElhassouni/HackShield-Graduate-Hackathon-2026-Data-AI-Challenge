"""Command line interface.

  python -m vericlaim run --dataset data/synthetic-dataset [--claim CLM-SYN-001]
  python -m vericlaim run --claim-file data/sample-claim/claim.json
  python -m vericlaim evaluate            # dev + holdout splits, writes results/
  python -m vericlaim portal              # human review portal on http://127.0.0.1:8000
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .intake import load_dataset, load_single_claim
from .orchestrator import Orchestrator

ROOT = Path(__file__).resolve().parent.parent
CONTRACT = ROOT / "data" / "synthetic-dataset" / "contracts" / "auto-policy-synthetic.md"
RESULTS = ROOT / "results"


def _print_result(res) -> None:
    d = res.decision
    print(f"\n=== {d.claim_id} ===")
    print(f"decision : {d.decision.value}   route: {d.route.value}   confidence: {d.confidence}")
    print(f"fraud    : score {d.fraud_score} ({d.fraud_risk})")
    if d.eligible_amount_eur is not None:
        print(f"eligible : {d.eligible_amount_eur:g} EUR")
    print(f"cites    : {', '.join(d.citations)}")
    print(f"why      : {d.explanation}")
    for s in d.fraud_signals:
        print(f"  signal : {s}")
    for i in res.store.consistency.issues:
        print(f"  issue  : {i}")
    for r in res.rejected_outputs:
        print(f"  REJECTED {r['stage']}: {r['errors']}")
    print("stages   : " + " | ".join(f"{s.stage}:{s.status}" for s in res.stages) + f"  ({res.wall_ms} ms wall, {res.total_ms} ms summed over stages)")


def cmd_run(args) -> int:
    orc = Orchestrator(Path(args.contract), use_llm=args.llm, parallel=args.parallel)
    claims = [load_single_claim(Path(args.claim_file), Path(args.policies) if args.policies else None)] \
        if args.claim_file else load_dataset(Path(args.dataset))
    if args.claim:
        claims = [c for c in claims if c.claim_id == args.claim]
        if not claims:
            print(f"claim {args.claim} not found", file=sys.stderr)
            return 2
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    for c in claims:
        res = orc.run(c)
        _print_result(res)
        (out_dir / f"{c.claim_id}.json").write_text(json.dumps(res.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        if args.letter:
            print("\n" + res.letter)
    print(f"\nFull traces written to {out_dir}")
    return 0


def cmd_evaluate(args) -> int:
    from .evaluate import extraction_check, run_split, weight_sensitivity
    from .report_html import write_dashboard

    RESULTS.mkdir(exist_ok=True)
    contract = Path(args.contract)
    splits = {"dev": ROOT / "data" / "synthetic-dataset", "holdout": ROOT / "data" / "holdout"}
    summary = {}
    for name, d in splits.items():
        res = run_split(d, contract, repeats=args.repeats, use_llm=args.llm)
        summary[name] = {"metrics": res["metrics"], "rows": res["rows"]}
        traces = RESULTS / "traces" / name
        traces.mkdir(parents=True, exist_ok=True)
        for cid, run in res["runs"].items():
            (traces / f"{cid}.json").write_text(json.dumps(run.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        m = res["metrics"]
        print(f"[{name}] n={m['n_claims']} decision={m['decision_accuracy']} route={m['route_accuracy']} "
              f"fraud_band={m['fraud_risk_band_accuracy']} citations={m['required_citation_recall']} "
              f"review_rate={m['human_review_rate']} invalid_citations={m['decisions_with_invalid_citation']} "
              f"latency_mean={m['latency_ms']['mean']}ms p95={m['latency_ms']['p95']}ms")
        for r in res["rows"]:
            ok = r["decision_ok"] and r["route_ok"] and r["citations_ok"] and r["amount_ok"]
            print(f"   {'OK ' if ok else 'ERR'} {r['claim_id']}: {r['decision']}/{r['route']} risk={r['fraud_risk']} "
                  f"(expected {r['expected_decision']}/{r['expected_route']} risk={r['expected_fraud_risk']})")
    summary["sample_claim_extraction"] = extraction_check(ROOT / "data" / "sample-claim", contract)
    summary["weight_sensitivity"] = weight_sensitivity(list(splits.values()), contract)
    print(f"[sample-claim extraction] exact match {summary['sample_claim_extraction']['exact_match_rate']}")
    (RESULTS / "metrics.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    first = json.loads((RESULTS / "traces" / "dev" / "CLM-SYN-001.json").read_text(encoding="utf-8"))["decision"]
    (RESULTS / "example-decision.json").write_text(json.dumps(first, indent=2, ensure_ascii=False), encoding="utf-8")
    write_dashboard(summary, RESULTS / "dashboard.html")
    print(f"Wrote {RESULTS / 'metrics.json'}, {RESULTS / 'example-decision.json'}, {RESULTS / 'dashboard.html'}")
    return 0


def cmd_portal(args) -> int:
    from .portal import serve
    print(f"Processing claims, then serving the review portal on http://{args.host}:{args.port}")
    serve(args.host, args.port)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="vericlaim")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="process claims and print decisions")
    r.add_argument("--dataset", default=str(ROOT / "data" / "synthetic-dataset"))
    r.add_argument("--claim", help="only this claim id")
    r.add_argument("--claim-file", help="a single claim.json (sample-claim layout)")
    r.add_argument("--policies", help="policies.json for --claim-file")
    r.add_argument("--contract", default=str(CONTRACT))
    r.add_argument("--out", default=str(RESULTS / "runs"))
    r.add_argument("--letter", action="store_true", help="print the draft letter")
    r.add_argument("--llm", action="store_true", default=None, help="let Claude reword letters (needs credentials)")
    r.add_argument("--parallel", action="store_true", help="run the four specialist agents in a thread pool")
    r.set_defaults(func=cmd_run)
    e = sub.add_parser("evaluate", help="run dev + holdout splits and write results/")
    e.add_argument("--contract", default=str(CONTRACT))
    e.add_argument("--repeats", type=int, default=20, help="runs per claim for latency statistics")
    e.add_argument("--llm", action="store_true", default=False)
    e.set_defaults(func=cmd_evaluate)
    w = sub.add_parser("portal", help="serve the human review portal (FastAPI)")
    w.add_argument("--host", default="127.0.0.1")
    w.add_argument("--port", type=int, default=8000)
    w.set_defaults(func=cmd_portal)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
