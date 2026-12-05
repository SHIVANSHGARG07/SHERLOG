# Sherlog — project remote control.
# Run `make` or `make help` to see everything.
.DEFAULT_GOAL := help
SHELL := /bin/bash
UV := uv

.PHONY: help check lint types test fmt up down eval eval-cold record replay inject heal gate-w1 psql logs clean

help: ## show this help
	@grep -hE '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

# ---- quality gates ----------------------------------------------------------
check: lint types test ## run everything CI runs (THE gate)

lint: ## ruff: style + bug detection
	@$(UV) run ruff check .

types: ## mypy --strict
	@$(UV) run mypy

test: ## pytest
	@$(UV) run pytest

fmt: ## auto-format and auto-fix
	@$(UV) run ruff format .
	@$(UV) run ruff check --fix .

# ---- not built yet: fail loudly, never silently pass ------------------------
up: ## [W1] start cluster + observability stack
	@echo "FAIL: 'make up' lands in W1 — not implemented yet." >&2; exit 1

down: ## [W1] stop everything
	@echo "FAIL: 'make down' lands in W1 — not implemented yet." >&2; exit 1

inject: ## [W1] inject a fault: make inject FAULT=bad_deploy
	@echo "FAIL: 'make inject' lands in W1 — not implemented yet." >&2; exit 1

heal: ## [W1] reverse the injected fault
	@echo "FAIL: 'make heal' lands in W1 — not implemented yet." >&2; exit 1

gate-w1: ## [W1] the 7-assertion W1 gate
	@echo "FAIL: 'make gate-w1' lands in W1 — not implemented yet." >&2; exit 1

record: ## [W2] record a live run into fixtures/: make record ID=f1
	@echo "FAIL: 'make record' lands in W2 — not implemented yet." >&2; exit 1

replay: ## [W2] replay a recorded incident: make replay ID=f1
	@echo "FAIL: 'make replay' lands in W2 — not implemented yet." >&2; exit 1

eval: ## [W4] run the 8-case suite offline (replay)
	@echo "FAIL: 'make eval' lands in W4 — not implemented yet." >&2; exit 1

eval-cold: ## [W4] run the 8-case suite against the live model
	@echo "FAIL: 'make eval-cold' lands in W4 — not implemented yet." >&2; exit 1

psql: ## [W1] open the sherlog database
	@echo "FAIL: 'make psql' lands in W1 — not implemented yet." >&2; exit 1

logs: ## [W1] tail the agent service logs
	@echo "FAIL: 'make logs' lands in W1 — not implemented yet." >&2; exit 1

clean: ## remove local caches (never touches fixtures/)
	@rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov .coverage
	@find . -type d -name __pycache__ -prune -exec rm -rf {} +
	@echo "cleaned"
