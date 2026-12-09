# VeriClaim prototype: TODO squad name

Explainable, traceable triage of automobile insurance claims, built for HackShield Graduate Hackathon E2 (Data & AI challenge).
The original starter-kit README is kept in [STARTER_KIT.md](STARTER_KIT.md).

Given a claim file, the prototype validates it, analyses three types of input (claim form, damage images, repair-estimate PDF or text) and writes structured evidence to an **EvidenceStore**. It then retrieves the applicable contract clauses, computes an **explainable fraud-risk score** and produces one of three outcomes: **covered**, **not covered**, or **sent to human / fraud review**. Every claim in the decision cites an `evidence_id` or clause id that is checked to exist.

| Result (2026-12-09) | Dev split (4 public cases) | Held-out split (15 perturbed cases) |
|---|---|---|
| Decision accuracy | 100% | 100% |
| Route accuracy | 100% | 100% |
| Required clauses cited | 100% | 100% |
| Decisions with an invalid citation | 0 | 0 |
| Human / fraud review rate | 50% | 60% |
| Latency per claim (mean / p95) | ~2 ms / ~3 ms | ~4 ms / ~13 ms |
| Cost per claim | 0 (no paid API on the decision path) | 0 |

**Read these numbers with care:** the same team wrote the decision rules and the held-out labels, and every case is synthetic. They show the pipeline does what it was designed to do. They do not show real-world accuracy. See [Limitations](#limitations).

## Install

Requires Python 3.10+ (tested with 3.13 on Windows 11).

```powershell
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

## Run

```powershell
# The four synthetic cases, with full traces in results/runs/
python -m vericlaim run

# One case, with the draft letter
python -m vericlaim run --claim CLM-SYN-003 --letter

# The single-folder demo claim
python -m vericlaim run --claim-file data/sample-claim/claim.json

# Full evaluation: dev + held-out splits, extraction check, weight sensitivity
python -m vericlaim evaluate
#   -> results/metrics.json, results/example-decision.json, results/dashboard.html, results/traces/

# Tests (4 cases, blind arbiter, invented-citation rejection, perturbations, agent crash)
python -m pytest -q

# Regenerate the held-out set and the PDF report
python scripts/build_holdout.py
python scripts/build_report.py
```

Open `results/dashboard.html` in a browser for the per-claim view.

### Optional: Claude for letter wording

The decision path is fully deterministic and needs no API key. Optionally, Claude (`claude-opus-5-5` through the official `anthropic` SDK) can reword the outcome letter. It receives only the decision and the cited evidence text, never the raw files. A reworded letter is used only if it cites nothing outside the decision and keeps the eligible amount. Otherwise the template letter is kept and the rejection is logged.

```powershell
pip install anthropic
ant auth login                  # or set ANTHROPIC_API_KEY / LLM_API_KEY in your shell or local .env
$env:VERICLAIM_LLM = "1"
python -m vericlaim run --claim CLM-SYN-001 --letter
```

### Optional: VehiDE evaluation of the image agent

VehiDE (Kaggle, Apache 2.0, about 2.35 GB) is not in the repository. Download it into `data/vehide/` following [data/vehide/README.md](data/vehide/README.md), then run:

```powershell
python scripts/eval_vehide.py --root data/vehide --limit 500
```

## Architecture

```text
claim file ──> intake validation ──> deterministic orchestrator (code, not a model)
                                     │            │             │            │
                                 form agent   image agent   document agent  policy agent
                                     └────────────┴──────┬──────┴────────────┘
                                                         v
                                                   EvidenceStore  <── contract retrieval (BM25 per decision need)
                                                         │
                                      consistency auditor + fraud aggregator (read the store only)
                                                         │
                                       schema validation (contracts/evidence-store.schema.json)
                                                         │
                                      blind arbiter (JSON copy of the store, no file access)
                                                         │
                                      citation validator ── invalid? -> rejected, safe human_review
                                                         │
                                       decision + draft letter (+ optional Claude wording, validated)
```

| Module | Role |
|---|---|
| `vericlaim/intake.py` | Loads both input layouts and records `invalid_input` / `low_quality` issues without crashing |
| `vericlaim/agents/form_agent.py` | Date, peril, description (zones, severity, hedging), declared amount, attachment inventory |
| `vericlaim/agents/image_agent.py` | SVG: red-overlay geometry gives damage area and severity. Raster: quality gate plus colour heuristic |
| `vericlaim/agents/document_agent.py` | PDF (pypdf text layer) or text: amount, date, zone, reference. A scan with no text layer is rejected as `low_quality` |
| `vericlaim/agents/policy_agent.py` | Policy period vs incident date, cover list, deductible |
| `vericlaim/contract_rag.py` | Parses clauses. For each decision need, BM25 ranks them and a gate checks the clause title matches the peril. Clause numbers are never hard-coded |
| `vericlaim/audit.py` | Consistency findings and noisy-OR fraud score, `1 - Π(1 - wᵢ)`, each signal citing its evidence |
| `vericlaim/arbiter.py` | Ordered decision rules over the EvidenceStore only |
| `vericlaim/validator.py` | JSON-schema check, citation existence, decision coherence, safe fallback |
| `vericlaim/orchestrator.py` | Stages, retries, timings, error states, trace |
| `vericlaim/evaluate.py` | Metrics: accuracy, confusion matrix, fraud P/R/F1, citation rates, latency, failure rates |

### Error states

`invalid_input`, `low_quality`, `extraction_failed`, `citation_invalid` and `needs_human_review` (as defined in ARCHITECTURE.md) are attached to the decision and to each traced stage.

### Fraud signals

| Code | Weight | Meaning |
|---|---:|---|
| `estimate_predates_incident` | 0.55 | Estimate dated before the declared incident |
| `amount_inflated_major` | 0.45 | Declared amount differs from the estimate by more than ×1.5 |
| `declared_before_incident` | 0.40 | Declaration timestamp earlier than the incident date |
| `zone_contradiction_image` | 0.35 | Declared zone does not match the damage on the images |
| `severity_mismatch` | 0.25 | "Major" damage declared, images show at most moderate damage |
| `estimate_unrelated_to_event` | 0.15 | Estimate concerns a different part of the vehicle than the declaration |
| `recent_policy` | 0.15 | Incident within 30 days of the policy start |
| `amount_gap_minor` | 0.10 | 15–50% gap between declared and estimated amounts |
| `hedged_narrative` / `late_declaration` | 0.10 | Weak cues, never decisive alone |
| `unwitnessed_event` | 0.05 | "Overnight", "no witness" |

Bands: low < 0.25 ≤ medium < 0.50 ≤ high. A material contradiction (clause C-04) sends the claim to fraud review whatever the score. Missing evidence is never a fraud signal (clause C-03): it gives the band `unknown` and a human review. The weights are hand-set priors, because no labelled fraud data comes with the kit. `python -m vericlaim evaluate` reports routes and bands with every weight scaled from ×0.6 to ×1.4.

## Data

| Dataset | Source | Use |
|---|---|---|
| Synthetic claims, policies, contract | Starter kit `data/synthetic-dataset/` | Dev split (4 cases) |
| Sample claim | Starter kit `data/sample-claim/` | Extraction check against `expected-evidence-store.json` |
| Held-out perturbations | Generated by `scripts/build_holdout.py` into `data/holdout/` (synthetic, written for this project) | 15 cases: corrupt or unsupported files, scanned PDF, out-of-period, unknown policy, contradictions, false-positive traps |
| VehiDE | Kaggle, Apache 2.0 (not committed) | Optional image-agent evaluation |

No real personal data, credentials or redistributed datasets are in the repository.

## Limitations

- **Synthetic, self-labelled evaluation.** 19 cases in total, and the held-out labels were written by the same team that wrote the rules. 100% is an upper bound. A truly independent test set is needed.
- **The image agent is not a trained detector.** On the starter SVGs it reads a drawn red overlay. On photos it uses a colour heuristic with low confidence. Training a damage detector on VehiDE is the main next step.
- **Rules are hand-written for one short contract** (5 clauses). New perils, languages or contract structures need new vocabulary and gates.
- **Text-layer PDFs only.** Scanned PDFs are rejected to human review, with no OCR.
- **The fraud weights are priors, not learned.** Precision and recall come from 4 positive cases.
