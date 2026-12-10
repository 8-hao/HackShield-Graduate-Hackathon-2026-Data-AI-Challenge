export UV_PROJECT_ENVIRONMENT := $(CURDIR)/.venv

.DEFAULT_GOAL := help

.PHONY: install test validate extract clauses check-citations fraud decide decide-all run run-all degraded bench evaluate audit-kit explain lint clean help

install:
	uv sync

test:
	uv run pytest -v

validate:
	uv run python -m src.input_validation data/sample-claim

extract:
	@if [ -n "$(CLAIM_ID)" ]; then \
		uv run python -m src.evidence_builder --claim-id "$(CLAIM_ID)"; \
	else \
		uv run python -m src.evidence_builder "$(or $(TARGET),data/sample-claim)"; \
	fi

clauses:
	@if [ -n "$(CLAIM_ID)" ]; then \
		uv run python -m src.contract.retrieval --claim-id "$(CLAIM_ID)"; \
	else \
		uv run python -m src.contract.retrieval "$(or $(TARGET),data/sample-claim)"; \
	fi

check-citations:
	@if [ -n "$(CLAIM_ID)" ]; then \
		uv run python -m src.citations --claim-id "$(CLAIM_ID)" --citations $(CITATIONS) $(if $(DECISION),--decision $(DECISION)) $(if $(ROUTE),--route $(ROUTE)); \
	else \
		uv run python -m src.citations "$(or $(TARGET),data/sample-claim)" --citations $(CITATIONS) $(if $(DECISION),--decision $(DECISION)) $(if $(ROUTE),--route $(ROUTE)); \
	fi

fraud:
	@if [ -n "$(CLAIM_ID)" ]; then \
		uv run python -m src.pipeline_stages --claim-id "$(CLAIM_ID)"; \
	else \
		uv run python -m src.pipeline_stages "$(or $(TARGET),data/sample-claim)"; \
	fi

decide:
	@if [ -n "$(CLAIM_ID)" ]; then \
		uv run python -m src.decide_cli --claim-id "$(CLAIM_ID)"; \
	else \
		uv run python -m src.decide_cli "$(or $(TARGET),data/sample-claim)"; \
	fi

decide-all:
	uv run python -m src.decide_cli --all

run:
	@if [ -n "$(CLAIM_ID)" ]; then \
		uv run python -m src.run_cli run --claim-id "$(CLAIM_ID)"; \
	else \
		uv run python -m src.run_cli run "$(or $(TARGET),data/sample-claim)"; \
	fi

run-all:
	uv run python -m src.run_cli run-all

degraded:
	uv run python -m src.run_cli degraded

N ?= 20
bench:
	uv run python -m src.run_cli bench -n $(N)

evaluate:
	uv run python -m src.evaluation.runner evaluate

audit-kit:
	uv run python -m src.evaluation.runner audit-kit

explain:
	uv run python docs/explainer/build.py

lint:
	@echo "no linter configured yet"

clean:
	rm -rf .pytest_cache
	find . -path ./.venv -prune -o -type d -name __pycache__ -exec rm -rf {} +

help:
	@echo "Available targets:"
	@echo "  install         - Install dependencies into local .venv with uv sync"
	@echo "  test            - Run test suite with pytest"
	@echo "  validate        - Validate data/sample-claim dossier"
	@echo "  extract         - Extract EvidenceStore JSON (default: data/sample-claim, or CLAIM_ID=CLM-SYN-003)"
	@echo "  clauses         - Retrieve candidate contract clauses (default: data/sample-claim, or CLAIM_ID=CLM-SYN-001)"
	@echo "  check-citations - Validate CITATIONS=... for a claim (optional CLAIM_ID, DECISION, ROUTE)"
	@echo "  fraud           - Run fraud aggregator & consistency auditor (default: data/sample-claim, or CLAIM_ID=CLM-SYN-003)"
	@echo "  decide          - Run blind arbiter + citation gate (default: data/sample-claim, or CLAIM_ID=CLM-SYN-001)"
	@echo "  decide-all      - Run blind arbiter + citation gate on all 4 synthetic claims"
	@echo "  run             - Run full orchestrator with stage trace (default: data/sample-claim, or CLAIM_ID=CLM-SYN-001)"
	@echo "  run-all         - Run all 4 synthetic claims via orchestrator and write results/"
	@echo "  degraded        - Run all 13 degraded scenarios in temp copies and write results/degraded/"
	@echo "  bench           - Benchmark 4 synthetic claims (N=20 default, 1 warm-up pass) and write results/bench.md"
	@echo "  evaluate        - Verify Set T hashes, run Set T + Set D harness, and write results/evaluation.{json,md}"
	@echo "  audit-kit       - Generate manual traceability audit kit (10 clear + 3 borderline) in results/traceability_audit.md"
	@echo "  explain         - Regenerate docs/explainer/ diagrams, EXPLAINER.md, EXPLAINER.pdf, narration.md, and slideshow"
	@echo "  lint            - Run linter (placeholder)"
	@echo "  clean           - Remove .pytest_cache and __pycache__ folders"
	@echo "  help            - List available targets"
