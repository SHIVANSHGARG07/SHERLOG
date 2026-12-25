# Sherlog

[![check](https://github.com/SHIVANSHGARG07/SHERLOG/actions/workflows/check.yml/badge.svg)](https://github.com/SHIVANSHGARG07/SHERLOG/actions/workflows/check.yml)
[![secret-scan](https://github.com/SHIVANSHGARG07/SHERLOG/actions/workflows/secret-scan.yml/badge.svg)](https://github.com/SHIVANSHGARG07/SHERLOG/actions/workflows/secret-scan.yml)

An incident triage agent. An alert fires; within ~90 seconds an agent produces an evidence-backed
root cause in which **every claim cites an evidence ID**, proposes a remediation from a closed
action catalog, waits for a human to approve the **exact frozen payload**, executes it, and verifies
recovery — or escalates.

Not a chatbot over logs, and not a monitoring system: it consumes telemetry a team already has
(Loki, Prometheus, Kubernetes, git) and compresses the 15–20 minutes of tab-hopping that precedes a
first *correct* action.

## Status

| Phase | Scope | State |
|---|---|---|
| **W0** | Contracts: data model, eval contract, fixture contract, decisions | ✅ 5 / 5 — `make check` green |
| **W1** | Victim system + observability + bad deploy | ✅ `make up` green; `make gate-w1` 7/7 in 135 s |
| **W2** | 4 MCP servers + record/replay | ✅ 4 servers + gateway + record/replay; 8 fixtures recorded and replaying offline (11 calls / 0 mismatches each) |
| **W3** | Agent graph (F1 diagnosed from fixtures) | ✅ graph + falsification loop; every fixture diagnosed or abstained offline |
| **W4** | Hypothesis loop + rubric + eval harness | 🟡 harness + grader + deterministic rubric + OpenAI-compatible adapter; 8/8 fixtures pass offline with a scripted backend; real M1 pending a model key ← portfolio line |
| **W5** | Approval gate + execute + verify | 🟡 approval gate + approval workflow + draft policy + kubectl executor + Prometheus SLI reader + verify/rollback loop wired into the graph; harness grades the chosen action; evil-payload test (M2 = 0); W6 approval UI next |
| W6 | UI + report + demo | 🟡 pipeline + `make demo` CLI (investigate → frozen payload → approve by hash); Streamlit UI + eval report next |

**The graph replays every fixture offline, but no model has been measured yet.** The victim runs:
`make up` builds `checkout-api`, applies the stack on kind, and `make inject FAULT=bad_deploy`
performs the bad rollout the F1 case is written against. The graph and rubric run from committed
fixtures with a scripted backend; `make eval` needs `SHERLOG_MODEL_BASE_URL`,
`SHERLOG_MODEL_API_KEY` and `SHERLOG_MODEL_NAME` to measure a real model, and fails loudly without
them.

## Documents

| Read this | For |
|---|---|
| [`docs/design.md`](docs/design.md) | Why it exists, what ships, success metrics, scope, requirements, architecture, risks |
| [`docs/adr/`](docs/adr/) | Why the contested choices were made |
| [`evals/cases.yaml`](evals/cases.yaml) | What "correct" means — 8 cases including distractors and an abstain case |

## Try it

```bash
uv sync
make check      # ruff + mypy --strict + pytest
make demo ID=f1 # investigate a fixture, show the frozen payload; approve with --approve HASH
make help       # every target; unimplemented ones fail loudly
```

Requires [uv](https://docs.astral.sh/uv/). Python 3.12 is pinned by `.python-version` — the system
Python is never touched.

## What is deliberately unusual here

- **Confidence is computed, not claimed.** The model cannot emit a confidence score at all: the
  object it is allowed to return has no such field (`HypothesisDraft`). The number comes from a
  rubric over the evidence set — see [ADR-0003](docs/adr/0003-deterministic-confidence-rubric.md).
- **"I don't know" is a valid answer.** Abstaining is a first-class terminal state, and the eval
  contract refuses to load without an abstain case.
- **The exam is designed to catch a lucky guess.** Three of eight cases are distractors where the
  obvious suspect is innocent; two are held out so prompt tuning cannot be scored against them.
- **The human approves a hash, not a description.** See
  [ADR-0004](docs/adr/0004-two-phase-approval.md).
