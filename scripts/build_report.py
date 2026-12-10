"""Build the submission PDF report from results/ (run `python -m vericlaim evaluate`
and `python scripts/probe_failure_modes.py` first).

    python scripts/build_report.py   ->  report/VeriClaim_Report.pdf
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from reportlab.graphics.shapes import Drawing, Line, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, Preformatted, SimpleDocTemplate, Spacer,
                                Table, TableStyle)

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "results"
OUT = ROOT / "report" / "VeriClaim_Report.pdf"

INK, INK2, RULE, SERIES = "#191919", "#666666", "#d9e2ec", "#257de0"

ss = getSampleStyleSheet()
H1 = ParagraphStyle("H1", parent=ss["Heading1"], fontSize=15, spaceBefore=14, spaceAfter=6, textColor=INK)
H2 = ParagraphStyle("H2", parent=ss["Heading2"], fontSize=12, spaceBefore=10, spaceAfter=4, textColor=INK)
BODY = ParagraphStyle("B", parent=ss["BodyText"], fontSize=9.5, leading=13, textColor=INK)
SMALL = ParagraphStyle("S", parent=BODY, fontSize=8, leading=10.5, textColor=INK2)
CELL = ParagraphStyle("C", parent=BODY, fontSize=8, leading=10)
TITLE = ParagraphStyle("T", parent=ss["Title"], fontSize=22, alignment=TA_CENTER, textColor=INK)
CODE = ParagraphStyle("Code", fontName="Courier", fontSize=7.2, leading=8.6, textColor=INK)


def P(t, s=BODY):
    return Paragraph(t, s)


def pct(v):
    return "n/a" if v is None else f"{v * 100:.0f}%"


def table(rows, widths, header=True, font=8):
    data = [[c if not isinstance(c, str) else Paragraph(c, CELL) for c in r] for r in rows]
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    style = [("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor(RULE)), ("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("FONTSIZE", (0, 0), (-1, -1), font), ("TOPPADDING", (0, 0), (-1, -1), 3),
             ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
    if header:
        style.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f5f7fa")))
    t.setStyle(TableStyle(style))
    return t


def fraud_chart(rows):
    """Horizontal bars: fraud score per claim, with the two routing thresholds."""
    w, bar_h, gap, left, top = 16 * cm, 9, 3, 2.6 * cm, 14
    h = top + len(rows) * (bar_h + gap) + 26
    plot_w = w - left - 1.6 * cm
    d = Drawing(w, h)
    y0 = h - top
    for t, lab in ((0.25, "medium 0.25"), (0.50, "high 0.50")):
        x = left + t * plot_w
        d.add(Line(x, 18, x, y0 + 4, strokeColor=colors.HexColor(INK2), strokeWidth=0.6, strokeDashArray=[2, 2]))
        d.add(String(x + 2, y0 + 5, lab, fontSize=6.5, fillColor=colors.HexColor(INK2)))
    for i, r in enumerate(rows):
        y = y0 - (i + 1) * (bar_h + gap)
        d.add(String(left - 4, y + 2, r["claim_id"], fontSize=6.8, textAnchor="end", fillColor=colors.HexColor(INK)))
        bw = max(0.0, r["fraud_score"]) * plot_w
        if bw > 0:
            d.add(Rect(left, y, bw, bar_h, fillColor=colors.HexColor(SERIES), strokeColor=None))
        label = f"{r['fraud_score']:.2f}  {r['route'].replace('_', ' ')}"
        d.add(Rect(left + bw + 2, y, len(label) * 3.3 + 2, bar_h, fillColor=colors.white, strokeColor=None))
        d.add(String(left + bw + 3, y + 2, label, fontSize=6.5, fillColor=colors.HexColor(INK2)))
    d.add(Line(left, 18, left + plot_w, 18, strokeColor=colors.HexColor(RULE), strokeWidth=0.6))
    for v in (0, 0.5, 1.0):
        d.add(String(left + v * plot_w, 8, f"{v:.1f}", fontSize=6.5, textAnchor="middle", fillColor=colors.HexColor(INK2)))
    return d


def main() -> None:
    m = json.loads((RES / "metrics.json").read_text(encoding="utf-8"))
    probes = json.loads((RES / "failure-modes.json").read_text(encoding="utf-8")) if (RES / "failure-modes.json").exists() else []
    vehide = json.loads((RES / "vehide-eval.json").read_text(encoding="utf-8")) if (RES / "vehide-eval.json").exists() else None
    dev, ho = m["dev"], m["holdout"]
    dm, hm = dev["metrics"], ho["metrics"]
    trace = json.loads((RES / "traces" / "dev" / "CLM-SYN-003.json").read_text(encoding="utf-8"))
    ex1 = json.loads((RES / "example-decision.json").read_text(encoding="utf-8"))
    s = []

    # ------------------------------------------------------------ cover
    s += [Spacer(1, 2.2 * cm), P("VeriClaim", TITLE),
          P("Explainable and traceable automobile claim triage", ParagraphStyle("st", parent=BODY, alignment=TA_CENTER, fontSize=12)),
          Spacer(1, 4), P(f"HackShield Graduate Hackathon E2 · Data &amp; AI challenge · report generated {date.today().isoformat()}",
                          ParagraphStyle("st2", parent=SMALL, alignment=TA_CENTER)), Spacer(1, 1 * cm)]
    s.append(table([["Team name (as registered)", "jnon"],
                    ["Branch", "BRANCH_jnon"],
                    ["Repository (fork)", "github.com/IsmailElhassouni/HackShield-Graduate-Hackathon-2026-Data-AI-Challenge"],
                    ["Member 1", "Mahfoud El Mehdi · mehdimahfoud321@gmail.com"],
                    ["Member 2", "Ismail Elhassouni · ismailelhassouni999@gmail.com"]], [5 * cm, 11 * cm], header=False, font=9))
    s += [Spacer(1, 0.8 * cm), P("<b>Summary.</b> VeriClaim takes an automobile claim file and produces a decision: covered, "
          "not covered, or sent to a human or fraud reviewer. It comes with an explainable fraud-risk score and a citation for "
          "every claim in the decision. Three kinds of input are analysed: the claim form, damage images and repair-estimate "
          "documents (text or PDF). The decision is made by deterministic code from a validated EvidenceStore and never from the "
          "raw files. On the 4 public synthetic cases and on 15 held-out perturbed cases, decisions, routes and required clause "
          f"citations are all correct and no decision cites a missing piece of evidence. Mean processing time is "
          f"{hm['latency_ms']['mean']:.1f} ms per claim and there is no paid API call on the decision path. These results come from synthetic "
          "data labelled by the team that wrote the rules, so they are an upper bound (Section 9). The image agent is the weakest "
          "component: it is not a trained detector, and it fails simple probes on photographs (Section 8)."), PageBreak()]

    # ------------------------------------------------------------ 1 description
    s += [P("1. Project description", H1),
          P("The challenge asks for a prototype that receives and validates a claim file, analyses at least two types of input, "
            "extracts structured evidence, identifies the applicable policy clauses, scores fraud risk with explanations, decides "
            "covered / not covered / human review, handles missing, contradictory or invalid inputs, and reports measurable results."),
          P("Our design choice: <b>the decision is never taken by a language model</b>. A deterministic orchestrator runs specialist "
            "agents that turn each input into structured evidence. A blind arbiter then decides from that evidence alone, and a "
            "validator rejects any output that cites something that does not exist. This makes every decision reproducible and "
            "auditable. The probabilistic parts (reading images and documents) are confined to the specialists, and their "
            "confidence is recorded. A language model (Claude) is optional and used only to reword the outcome letter, under "
            "validation.")]

    # ------------------------------------------------------------ 2 architecture
    s += [P("2. Architecture and workflow", H1),
          Preformatted(
              "claim file -> intake validation -> deterministic orchestrator (code)\n"
              "                  |            |              |              |\n"
              "             form agent   image agent   document agent   policy agent\n"
              "                  +------------+-------+------+--------------+\n"
              "                                       v\n"
              "                                 EvidenceStore <-- contract retrieval (BM25 per decision need)\n"
              "                                       |\n"
              "                 consistency auditor + fraud aggregator (read the store only)\n"
              "                                       |\n"
              "                 schema validation (contracts/evidence-store.schema.json)\n"
              "                                       |\n"
              "                 blind arbiter (JSON copy of the store, no file access)\n"
              "                                       |\n"
              "                 citation validator -- invalid -> rejected, safe human_review\n"
              "                                       |\n"
              "                 decision + draft letter (+ optional Claude wording, validated)", CODE),
          Spacer(1, 6),
          table([["Stage", "What it does", "Deterministic?"],
                 ["Intake", "Accepts both starter-kit layouts. Missing fields, bad dates, unknown policy, missing / empty / unsupported files are recorded as invalid_input or low_quality, never raised as crashes.", "Yes"],
                 ["Form agent", "Incident date, peril, description (vehicle zones, declared severity, hedging and unwitnessed terms, FR/EN), declared amount, attachment inventory.", "Yes (keyword rules)"],
                 ["Image agent", "SVG: finds red damage overlays geometrically and measures damage area relative to the vehicle body (severity bands &lt;3%, &lt;15%, otherwise severe); view and side read from metadata. Raster: quality gate (size, contrast) plus a colour heuristic, confidence capped at 0.45.", "Yes, but a heuristic"],
                 ["Document agent", "Text or PDF (pypdf text layer): total amount (FR/EN number formats), date, zone, reference. A PDF with no text layer is rejected as low_quality (no OCR).", "Yes (regex)"],
                 ["Policy agent", "Effective period vs incident date, cover list, deductible.", "Yes"],
                 ["Contract retrieval", "Parses the contract into clauses. For each decision need (coverage, exclusion, evidence requirement, fraud review, deductible), BM25 ranks the clauses and a gate checks the clause title matches the claim's peril. Clause numbers are never hard-coded.", "Yes"],
                 ["Auditor + fraud", "Cross-checks dates, amounts, severity and zones across modalities. Noisy-OR score 1 - Π(1 - w) over explainable signals, each citing evidence ids.", "Yes"],
                 ["Arbiter", "11 ordered rules: fatal intake, policy, period, exclusion, cover, evidence gaps (C-03), contradictions / high risk (C-04), medium risk, clause, amount, covered (C-01 + C-05).", "Yes"],
                 ["Validator", "JSON schema, unique ids, every citation resolves, coherence (an automatic decision cites a clause, a covered decision has an amount). Failure leads to rejection and a safe human review.", "Yes"]],
                [3 * cm, 10.6 * cm, 2.6 * cm]),
          P("<b>Blind arbiter.</b> The arbiter receives a JSON round-trip copy of the EvidenceStore. A test re-runs it with every "
            "file-reading function disabled and checks the decision is identical "
            "(<font face='Courier'>test_arbiter_is_blind_to_raw_files</font>).", SMALL),
          P("<b>Robustness rule for declines.</b> An exclusion or missing cover leads to an automatic decline only if the decision does "
            "not depend on which reading of the evidence is right. For CLM-SYN-004 the estimate describes body damage, which suggests "
            "a collision, but the policy covers third-party liability only, so a collision reading would be declined too. The decline "
            "stands, and the inconsistency is still reported.", SMALL)]

    # ------------------------------------------------------------ 3 datasets
    s += [P("3. Datasets and sources", H1),
          table([["Dataset", "Source / licence", "Use"],
                 ["Synthetic claims, policies, contract (5 clauses)", "Starter kit, data/synthetic-dataset (fictional)", "Dev split: the 4 required cases"],
                 ["Sample claim + expected EvidenceStore", "Starter kit, data/sample-claim (fictional)", "Field-level extraction check"],
                 ["Held-out perturbation set (15 claims)", "Written for this project by scripts/build_holdout.py (fictional; labels fixed before the first run)", "Held-out split"],
                 ["VehiDE", "Kaggle, Apache 2.0 per the dataset page; not committed", "Optional image-agent evaluation (scripts/eval_vehide.py)"]],
                [5 * cm, 6.2 * cm, 4.8 * cm]),
          P("Held-out cases: clean rear collision; real PDF + raster image; incident before policy start; corrupt image; unsupported "
            ".docx attachment; missing incident date; unknown policy; image zone contradicting the declaration; glass claim with no "
            "contract clause; collision on a liability-only policy; scanned PDF with no text; two false-positive traps (small amount "
            "gap + recent policy; a hedging word); estimate dated before the incident; declaration timestamp before the incident.", SMALL)]
    if vehide:
        s.append(P(f"VehiDE run: {vehide['images']} images, detection recall {pct(vehide['damage_detection_recall'])}, "
                   f"localisation hit rate {pct(vehide['localisation_hit_rate'])}. {vehide['note']}"))
    else:
        s.append(P("<b>VehiDE was not run for this report</b>: downloading it requires each team's own Kaggle account. The evaluator "
                   "is ready (python scripts/eval_vehide.py). Until it is run, the image agent has no measured performance on real photos.", SMALL))

    # ------------------------------------------------------------ 4 technologies
    s += [P("4. Models, algorithms and technologies", H1),
          table([["Component", "Technique / library"],
                 ["Language, schemas", "Python 3.13, Pydantic 2 (typed models), jsonschema (Draft 2020-12, validates the starter-kit contract)"],
                 ["Text extraction", "pypdf (PDF text layer), regular expressions with FR/EN number and date formats, accent-folded bilingual vocabulary"],
                 ["Image analysis", "SVG geometry parsing (xml.etree, path bounding boxes, HSV colour test); Pillow for raster quality gate and colour heuristic"],
                 ["Contract retrieval", "BM25 (k1 = 1.4, b = 0.75), implemented in-house over clause title + text, with a peril gate based on the clause title"],
                 ["Fraud score", "Noisy-OR aggregation of hand-weighted, explainable signals; bands 0.25 / 0.50; C-04 material-contradiction rule"],
                 ["Claim-type classification", "Deterministic FR/EN keyword evidence per domain (auto, home, liability, health); declared domain field wins; non-auto or ambiguous goes to a human"],
                 ["Decision", "Ordered rule engine (blind arbiter) + citation validator (existence and support) + one regeneration, then safe fallback"],
                 ["Optional LLM", "Claude Opus 5.5 (claude-opus-5-5) via the official anthropic SDK, low effort, server-side refusal fallback; letter wording only, output validated"],
                 ["Orchestration", "Deterministic code; optional thread pool for the four specialists, merged in a fixed order (identical outputs, tested)"],
                 ["Review portal", "FastAPI + Uvicorn: review queue, claim page with resolved citations, reviewer decision with mandatory justification, append-only log"],
                 ["Tests, reports", "pytest (41 tests), static HTML dashboard, ReportLab (this PDF)"]],
                [4 * cm, 12 * cm])]

    # ------------------------------------------------------------ 5 modifications
    s += [P("5. Modifications to the starter project", H1),
          table([["Added / changed", "Content"],
                 ["vericlaim/ (new package)", "intake, classify, agents (form, image, document, policy), contract_rag, audit, arbiter, validator, support, orchestrator, letter, llm, evaluate, report_html, portal, CLI"],
                 ["tests/test_pipeline.py", "19 tests: 4 cases, deductible, no accusation, citation existence, schema, blind arbiter, invented-citation rejection, arbiter crash, missing file, out-of-period date, unreadable image, missing description, agent crash, retrieval gates, fraud score, LLM letter validation, parallel = sequential on all 19 cases, parallel overlap of waiting agents, regeneration of an invalid output, citation support (wrong amount, irrelevant citation, fraud review without signal evidence), claim-type classification (home, health, declared domain, ambiguous), instructions injected in an estimate"],
                 ["tests/test_portal.py", "8 tests: review queue content, every citation resolved on every claim page, review logged with override flag, 4 invalid reviews refused and not logged, unknown claim"],
                 ["data/holdout/", "15 held-out synthetic claims, policies, labels and files (SVG, PNG, PDF, corrupt / unsupported files)"],
                 ["scripts/", "build_holdout.py, eval_vehide.py, probe_failure_modes.py, build_report.py"],
                 ["results/", "metrics.json, example-decision.json, dashboard.html, traces/ (full EvidenceStore + stage trace per claim), failure-modes.json"],
                 ["README.md / STARTER_KIT.md", "New README (install, run, architecture, limits); original README kept as STARTER_KIT.md"],
                 [".gitignore, .env.example, requirements.txt", "Ignore .venv, local runs and VehiDE images; VERICLAIM_LLM flag; dependencies"],
                 ["Unchanged", "contracts/evidence-store.schema.json and all starter data files are used as provided"]],
                [4.6 * cm, 11.4 * cm])]

    # ------------------------------------------------------------ 6 protocol
    s += [P("6. Test cases and experimental protocol", H1),
          P("1. <b>Dev split</b>: the 4 public cases (data/synthetic-dataset, labels in expected-results.json). "
            "2. <b>Held-out split</b>: 15 perturbed cases whose labels were derived from the contract and the case design before the "
            "pipeline was first run on them. One label (CLM-H-007, fraud band) was corrected from 'unknown' to 'low' before that "
            "first run, to match the design rule that a band is 'unknown' only when evidence is missing. "
            "3. <b>Extraction check</b>: data/sample-claim against expected-evidence-store.json, field by field. "
            "4. <b>Perturbation tests</b> in pytest (missing file, modified date, unreadable image, invented citation, agent crash). "
            "5. <b>Weight sensitivity</b>: all fraud weights scaled ×0.6 to ×1.4. "
            "6. <b>Failure-mode probes</b> on inputs outside the synthetic style. "
            f"7. <b>Latency</b>: each claim run {dm['latency_ms']['runs'] // max(1, dm['n_claims'])} times on one Linux machine (Python 3.13), "
            "wall-clock time of the whole pipeline, specialists run sequentially (the default)."),
          P("A case counts as fully correct when the decision, the route, the required clause citations and (where labelled) the "
            "eligible amount all match. The fraud band is scored separately.", SMALL)]

    # ------------------------------------------------------------ 7 results
    def mrow(name, k, f=pct):
        return [name, f(dm[k]), f(hm[k])]
    s += [P("7. Results and metrics", H1),
          table([["Metric", "Dev (n=4)", "Held-out (n=15)"],
                 mrow("Decision accuracy", "decision_accuracy"), mrow("Route accuracy", "route_accuracy"),
                 mrow("Fully correct (decision + route + clauses + amount)", "fully_correct_rate"),
                 mrow("Fraud-risk band accuracy", "fraud_risk_band_accuracy"),
                 mrow("Required clause citations present", "required_citation_recall"),
                 mrow("Eligible amount exact match", "eligible_amount_exact_match"),
                 mrow("Contract retrieval recall (required clauses retrieved)", "contract_retrieval_recall"),
                 mrow("Human + fraud review rate", "human_review_rate"),
                 ["Decisions citing a non-existent evidence or clause", str(dm["decisions_with_invalid_citation"]), str(hm["decisions_with_invalid_citation"])],
                 mrow("Citations that support the decision (rule-based check, vericlaim/support.py)", "citation_support_rate"),
                 ["Rejected / regenerated arbiter outputs", f"{dm['rejected_outputs']} / {dm['regenerated_outputs']}",
                  f"{hm['rejected_outputs']} / {hm['regenerated_outputs']}"],
                 ["EvidenceStore schema errors", str(dm["schema_errors"]), str(hm["schema_errors"])],
                 ["Latency per claim, mean / p95 (ms)", f"{dm['latency_ms']['mean']:.1f} / {dm['latency_ms']['p95']:.1f}",
                  f"{hm['latency_ms']['mean']:.1f} / {hm['latency_ms']['p95']:.1f}"]],
                [9 * cm, 3.5 * cm, 3.5 * cm]),
          Spacer(1, 6), P("Required test cases", H2),
          table([["Case", "Expected", "Obtained", "Fraud score", "Clauses cited"]] + [
              [r["claim_id"], f"{r['expected_decision']} / {r['expected_route']} / {r['expected_fraud_risk']}",
               f"{r['decision']} / {r['route']} / {r['fraud_risk']}", f"{r['fraud_score']:.2f}", ", ".join(r["clause_citations"])]
              for r in dev["rows"]], [2.6 * cm, 5 * cm, 5 * cm, 1.6 * cm, 1.8 * cm]),
          P(f"CLM-SYN-001 eligible amount: {ex1['eligible_amount_eur']:g} EUR (estimate 1850 EUR minus the 300 EUR deductible).", SMALL)]

    cm_ = hm["route_confusion_matrix"]
    routes = list(cm_)
    s += [P("Held-out route confusion matrix (rows expected, columns obtained)", H2),
          table([[""] + routes] + [[e] + [str(cm_[e][p]) for p in routes] for e in routes], [3.4 * cm] + [3 * cm] * 3),
          P("Held-out cases", H2),
          table([["Case", "Perturbation", "Obtained (expected)", "Score"]] + [
              [r["claim_id"], r["perturbation"],
               f"{r['decision']} / {r['route']} / {r['fraud_risk']}"
               + ("" if (r["decision_ok"] and r["route_ok"] and r["risk_ok"]) else
                  f" (expected {r['expected_decision']} / {r['expected_route']} / {r['expected_fraud_risk']})"),
               f"{r['fraud_score']:.2f}"] for r in ho["rows"]], [2.4 * cm, 5.6 * cm, 6.4 * cm, 1.6 * cm])]

    ex = m["sample_claim_extraction"]
    s += [P("Extraction check on data/sample-claim", H2),
          table([["Field", "Expected", "Obtained", "Match"]] + [[k, str(v["expected"]), str(v["got"]), "yes" if v["match"] else "no"]
                                                              for k, v in ex["fields"].items()], [5 * cm, 3.6 * cm, 3.6 * cm, 1.6 * cm]),
          P(f"Field exact match: {pct(ex['exact_match_rate'])}. The sample claim itself is routed to <b>human review</b>: its inline "
            "policy states no effective period, so the incident date cannot be checked against clause C-01. We count this as correct "
            "caution rather than an error, but it is a case where the system is stricter than the starter-kit example implies.", SMALL)]

    # ------------------------------------------------------------ 8 examples
    s += [PageBreak(), P("8. Examples: correct predictions, errors and false positives", H1),
          P("Correct prediction: CLM-SYN-003 (fraud review)", H2),
          P(f"Score {trace['decision']['fraud_score']} (high). Explanation produced: <i>{trace['decision']['explanation']}</i>"),
          table([["Signal (weight)", "Description", "Evidence"]] + [
              [f"{d['code']} ({d['weight']})", d["description"], ", ".join(d["evidence_ids"])]
              for d in trace["evidence_store"]["fraud"]["details"]], [4.2 * cm, 7 * cm, 4.8 * cm]),
          P("The letter says the claim requires additional verification and does not prejudge the outcome. No accusation is made.", SMALL),
          P("Correct prediction: CLM-SYN-001 (covered)", H2),
          P(f"Citations: {', '.join(ex1['citations'])}. Explanation: <i>{ex1['explanation']}</i>"),
          P("Errors found during development (fixed, kept here for transparency)", H2),
          table([["Error", "Cause", "Fix"],
                 ["CLM-SYN-004 scored fraud risk 0.62 (high); expected low", "The attached estimate concerns body damage, not the engine. Its date was still compared with the incident date, so one irrelevant document produced two signals.", "Date and amount checks apply only when the estimate concerns the declared event; an unrelated estimate counts once (0.15)."],
                 ["A claim with no description was rejected without citing C-03", "Contract retrieval was skipped after a fatal intake error, so the clause was not in the store and could not be cited.", "The evidence-requirement clause is retrieved even when intake fails."],
                 ["Scorer marked CLM-SYN-001 wrong", "The public labels have no amount; the scorer expected none.", "The amount is scored only when labelled."]],
                [4.4 * cm, 6 * cm, 5.6 * cm]),
          P("Measured failure modes (probes outside the synthetic style)", H2),
          table([["Probe", "Expected", "Obtained", "Outcome"]] + [[p["probe"], p["expected"], p["got"], p["kind"]] for p in probes],
                [6.4 * cm, 3 * cm, 3.6 * cm, 3 * cm]),
          P("These are the system's real weaknesses: the raster image heuristic reacts to red paint (false positive) and misses damage "
            "that is not red (false negative); the document agent misses English 'Amount due' layouts and dates written in words; "
            "the vocabulary does not know 'passenger door'. None of these appear in the 19 evaluated cases, which is why the case "
            "metrics are perfect and why they are not evidence of real-world accuracy.", SMALL)]

    # ------------------------------------------------------------ fraud
    fb_d, fb_h = dm["fraud_review_binary"], hm["fraud_review_binary"]
    all_rows = dev["rows"] + ho["rows"]
    s += [KeepTogether([P("Fraud-detection performance", H2),
          P(f"Treating 'sent to fraud review' as the positive class: dev TP {fb_d['tp']}, FP {fb_d['fp']}, FN {fb_d['fn']}, "
            f"TN {fb_d['tn']}; held-out TP {fb_h['tp']}, FP {fb_h['fp']}, FN {fb_h['fn']}, TN {fb_h['tn']}. Precision, recall and F1 "
            f"are {fb_h['precision']}, {fb_h['recall']} and {fb_h['f1']} on held-out, but with only 4 positive cases overall these "
            "figures carry very little statistical weight. Both false-positive traps (CLM-H-012, CLM-H-013) stayed below the medium threshold.")]),
          KeepTogether([fraud_chart(sorted(all_rows, key=lambda r: -r["fraud_score"])),
                        P("Fraud score per claim (dev + held-out), with the medium (0.25) and high (0.50) routing thresholds. "
                          "Bars are labelled with the route taken. Claims routed to fraud review below 0.50 were sent there by the "
                          "C-04 material-contradiction rule, not by the score.", SMALL)]),
          P("Sensitivity of the hand-set weights", H2),
          table([["Weight scale", "Route accuracy", "Fraud band accuracy"]] +
                [[f"×{x['weight_scale']}", pct(x["route_accuracy"]), pct(x["fraud_band_accuracy"])] for x in m["weight_sensitivity"]],
                [3.5 * cm, 4 * cm, 4 * cm]),
          P("Routes do not change across the range, because routing rests on the C-03 / C-04 rules more than on the score. "
            "Band labels shift at the edges (×0.6, ×0.8, ×1.4), so the band thresholds are the fragile part.", SMALL)]

    # ------------------------------------------------------------ 9 accuracy, time, cost, limits
    s += [P("9. Decision accuracy, review rate, processing time, cost and limitations", H1),
          table([["", "Value"],
                 ["Decision accuracy (dev / held-out)", f"{pct(dm['decision_accuracy'])} / {pct(hm['decision_accuracy'])}"],
                 ["Human + fraud review rate (dev / held-out)", f"{pct(dm['human_review_rate'])} / {pct(hm['human_review_rate'])} (both splits are deliberately rich in problem cases)"],
                 ["Processing time", f"mean {hm['latency_ms']['mean']:.1f} ms, p95 {hm['latency_ms']['p95']:.1f} ms, max {hm['latency_ms']['max']:.0f} ms per claim on held-out (the max is the first PDF parse loading pypdf)"],
                 ["Cost per claim, decision path", "No API call: compute only (milliseconds of one CPU core)"],
                 ["Cost per claim, optional Claude letter", "Not measured for this report (no run with credentials). Order of magnitude at claude-opus-5-5 list prices ($4 / $20 per million input / output tokens), assuming about 800 input and 300 output tokens: about $0.009 per letter. TODO: measure with VERICLAIM_LLM=1."],
                 ["Agent failure rate", "0% on dev. On held-out, intake 20% and image / document / policy agents about 7% each: these are the deliberate corrupt, unsupported, scanned and unknown-policy cases, all handled with an observable error state."]],
                [5.2 * cm, 10.8 * cm]),
          P("Limitations", H2),
          P("• <b>Evaluation validity</b>: 19 synthetic cases, with the held-out labels written by the rule authors. The perfect scores "
            "are an upper bound.<br/>"
            "• <b>Image agent</b>: on the starter SVGs it reads drawn overlays and metadata; on photos it is a colour heuristic with known "
            "false positives and false negatives (Section 8). It has not been measured on VehiDE.<br/>"
            "• <b>Rule coverage</b>: the vocabulary, perils and gates are written for one 5-clause contract in French and English. "
            "A real policy wording would need a larger clause model.<br/>"
            "• <b>Documents</b>: only PDFs with a text layer; no OCR, no table extraction.<br/>"
            "• <b>Fraud</b>: hand-set weights with no labelled fraud data. The score is a routing aid, never proof.<br/>"
            "• <b>Out of scope</b>: audio, claim history across files, persistence and authentication.")]

    # ------------------------------------------------------------ 10 challenges
    s += [P("10. Challenges and future improvements", H1),
          P("<b>Challenges.</b> (1) Keeping the arbiter blind while still letting it cite contract clauses: we solved it by "
            "writing the retrieved clauses into the EvidenceStore. (2) Avoiding double counting when one document is irrelevant "
            "(CLM-SYN-004). (3) Separating 'missing evidence' from 'suspicious evidence', as required by clauses C-03 and C-04. "
            "(4) Deciding automatically without overreaching: the robustness rule declines only when every reading of the evidence "
            "leads to a decline."),
          table([["Priority", "Improvement", "Expected effect"],
                 ["1", "Train a damage detector / segmenter (e.g. YOLO-seg) on VehiDE and replace the raster heuristic; measure on an undamaged control set", "Real image evidence; fixes both measured image failures"],
                 ["2", "Independent test set labelled by someone outside the team, plus a fraud dataset with labels (e.g. the public Kaggle vehicle-claim fraud set) to learn the weights", "Credible accuracy and fraud metrics"],
                 ["3", "OCR for scanned estimates and a layout-aware extractor (or a validated LLM extractor writing to the same schema)", "Fewer human reviews for unreadable documents"],
                 ["4", "Clause model for real policy wordings (sections, sub-limits, exclusions lists) with embedding retrieval alongside BM25", "Generalises beyond the 5-clause contract"],
                 ["5", "Review portal: add authentication and roles, persist reviews in a database, and feed overrides back into the evaluation set (the portal itself is built: python -m vericlaim portal)", "Accountable human-in-the-loop operation and feedback data"]],
                [1.6 * cm, 9 * cm, 5.4 * cm])]

    OUT.parent.mkdir(exist_ok=True)

    def footer(canvas, doc):
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor(INK2))
        canvas.drawString(2 * cm, 1.2 * cm, "VeriClaim · HackShield E2 · synthetic data only")
        canvas.drawRightString(A4[0] - 2 * cm, 1.2 * cm, f"page {doc.page}")

    SimpleDocTemplate(str(OUT), pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm, topMargin=1.8 * cm,
                      bottomMargin=1.8 * cm, title="VeriClaim report", author="Team jnon").build(
        s, onFirstPage=footer, onLaterPages=footer)
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
