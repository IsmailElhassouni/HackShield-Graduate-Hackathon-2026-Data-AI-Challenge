PYTHON ?= python3
VENV   := .venv
PY     := $(VENV)/bin/python
CLAIM  ?= CLM-SYN-001
HOST   ?= 127.0.0.1
PORT   ?= 8000

.DEFAULT_GOAL := help
.PHONY: help install run claim sample parallel evaluate test portal holdout report demo check clean distclean

help: ## Show the available targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-10s %s\n", $$1, $$2}'
	@echo "  Variables: CLAIM=$(CLAIM) HOST=$(HOST) PORT=$(PORT)"

$(PY):
	$(PYTHON) -m venv $(VENV)
	$(PY) -m pip install --upgrade pip -q

$(VENV)/.installed: requirements.txt | $(PY)
	$(PY) -m pip install -r requirements.txt -q
	@touch $@

install: $(VENV)/.installed ## Create .venv and install dependencies

run: install ## Process the four synthetic cases
	$(PY) -m vericlaim run

claim: install ## Process one case with its draft letter (CLAIM=CLM-SYN-003)
	$(PY) -m vericlaim run --claim $(CLAIM) --letter

sample: install ## Process the single-folder sample claim
	$(PY) -m vericlaim run --claim-file data/sample-claim/claim.json

parallel: install ## Process the four cases with agents in a thread pool
	$(PY) -m vericlaim run --parallel

evaluate: install ## Dev + held-out evaluation, writes results/
	$(PY) -m vericlaim evaluate

test: install ## Run the test suite
	$(PY) -m pytest -q

portal: install ## Start the human review portal (http://HOST:PORT)
	$(PY) -m vericlaim portal --host $(HOST) --port $(PORT)

holdout: install ## Regenerate the held-out dataset
	$(PY) scripts/build_holdout.py

report: install ## Rebuild report/VeriClaim_Report.pdf
	$(PY) scripts/build_report.py

demo: install ## Defence demo: normal case, suspect case, degraded case
	$(PY) -m vericlaim run --claim CLM-SYN-001 --letter
	$(PY) -m vericlaim run --claim CLM-SYN-003 --letter
	$(PY) -m vericlaim run --claim CLM-SYN-002 --letter

check: test run ## Tests then the four cases: what the jury runs first

clean: ## Remove caches and local run outputs
	find . -path ./$(VENV) -prune -o -type d -name __pycache__ -exec rm -rf {} +
	rm -rf .pytest_cache results/runs results/reviews.jsonl

distclean: clean ## Also remove the virtual environment
	rm -rf $(VENV)
