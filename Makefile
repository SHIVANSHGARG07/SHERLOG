# Sherlog — project remote control.
# Run `make` or `make help` to see everything.
.DEFAULT_GOAL := help
SHELL := /bin/bash
UV := uv
CLUSTER ?= sherlog
CONTEXT ?= kind-$(CLUSTER)
NS ?= sherlog
IMAGE ?= sherlog/checkout-api:dev

.PHONY: help check lint types test fmt up down image stack eval eval-cold demo ui record replay inject heal gate-w1 psql logs clean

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

# ---- W1: the victim system + its observability stack -------------------------
up: ## [W1] cluster + image + whole stack (recreates an unreachable cluster)
	@if kubectl --context $(CONTEXT) get nodes >/dev/null 2>&1; then \
		echo "cluster $(CLUSTER) is reachable"; \
	else \
		echo "creating cluster $(CLUSTER) — an existing name with no context is not usable"; \
		kind delete cluster --name $(CLUSTER) >/dev/null 2>&1 || true; \
		kind create cluster --config platform/kind/cluster.yaml --wait 180s; \
	fi
	@$(MAKE) --no-print-directory image
	@$(MAKE) --no-print-directory stack

image: ## [W1] build the victim image and load it into kind
	docker build -t $(IMAGE) apps/demo-app
	kind load docker-image $(IMAGE) --name $(CLUSTER)

stack: ## [W1] apply manifests and wait for every workload (idempotent)
	kubectl --context $(CONTEXT) apply -f platform/k8s/
	@for d in postgres checkout-api kube-state-metrics prometheus alertmanager loki grafana; do \
		echo "waiting for $$d"; \
		kubectl --context $(CONTEXT) -n $(NS) rollout status deployment/$$d --timeout=240s; \
	done
	@echo "grafana http://localhost:3001 · prometheus http://localhost:9090 · loki http://localhost:3100"

down: ## [W1] delete the cluster — nothing outside it is touched
	kind delete cluster --name $(CLUSTER)

inject: ## [W1] inject a fault: make inject FAULT=bad_deploy
	@$(UV) run python apps/fault-injector/inject.py inject $(or $(FAULT),bad_deploy)

heal: ## [W1] reverse the injected fault
	@$(UV) run python apps/fault-injector/inject.py heal

gate-w1: ## [W1] the 7-assertion W1 gate (needs `make up`)
	@$(UV) run pytest -m w1 --override-ini="addopts=-q" tests/test_w1_gate.py

record: ## [W2] record a live incident into fixtures/: make record ID=f1 CASE=F1
	@$(UV) run python -m sherlog.mcp.journal record $(or $(ID),f1) $(or $(CASE),F1)

replay: ## [W2] replay a recorded incident offline: make replay ID=f1-demo
	@$(UV) run python -m sherlog.mcp.journal fixtures/$(or $(ID),f1-demo)

eval: ## [W4] run the 8-case suite from committed fixtures (needs SHERLOG_MODEL_* env)
	@$(UV) run python -m sherlog.evals.harness

eval-cold: ## [W4] run the 8-case suite against the live model (needs SHERLOG_MODEL_* env)
	@$(UV) run python -m sherlog.evals.harness

demo: ## [W6] investigate a recorded incident and show the approval payload: make demo ID=f1
	@$(UV) run python -m sherlog.run $(or $(ID),f1)

ui: ## [W6] run the Streamlit approval screen (needs SHERLOG_MODEL_* env)
	@$(UV) run streamlit run ui/approval_app.py

psql: ## [W1] open the checkout database
	@kubectl --context $(CONTEXT) -n $(NS) exec -it deploy/postgres -- psql -U sherlog -d checkout

logs: ## [W1] tail the victim's logs (JSON, one line per request)
	@kubectl --context $(CONTEXT) -n $(NS) logs -l app=checkout-api -f --tail=20 --prefix

clean: ## remove local caches (never touches fixtures/)
	@rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov .coverage
	@find . -type d -name __pycache__ -prune -exec rm -rf {} +
	@echo "cleaned"
