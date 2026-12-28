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
| **W5** | Approval gate + execute + verify | ✅ evil-payload test passes (M2 = 0); approval gate + workflow + draft policy + kubectl executor + Prometheus SLI reader + verify/rollback loop wired into the graph; harness grades the chosen action |
| **W6** | UI + report + demo | ✅ pipeline + `make demo` CLI + Streamlit approval screen (`make ui`) + eval report + 3-min demo; real M1 baseline pending a model key |

**Everything replays offline from committed fixtures; the real-model baseline is pending a model
key.** `make up` builds `checkout-api` on kind; `make demo ID=f1` prints the cited RCA and the
frozen approval payload; `make ui` opens the Streamlit approval screen; `make eval` /
`make eval-cold` need `SHERLOG_MODEL_BASE_URL`, `SHERLOG_MODEL_API_KEY` and `SHERLOG_MODEL_NAME`
and fail loudly without them. The honest M1–M6 table, rubric version and documented failure cases
are in [`docs/eval-report.md`](docs/eval-report.md).

## Documents

| Read this | For |
|---|---|
| [`docs/design.md`](docs/design.md) | Why it exists, what ships, success metrics, scope, requirements, architecture, risks |
| [`docs/adr/`](docs/adr/) | Why the contested choices were made |
| [`evals/cases.yaml`](evals/cases.yaml) | What "correct" means — 8 cases including distractors and an abstain case |
| [`docs/eval-report.md`](docs/eval-report.md) | Honest M1–M6 baseline, rubric version, documented failure cases |
| [`docs/backlog.md`](docs/backlog.md) | Ideas not in v1, each with the trigger that would earn it a slot |
| [`docs/demo.md`](docs/demo.md) | The 3-minute demo script |

## Try it

```bash
uv sync
make check         # ruff + mypy --strict + pytest
make replay ID=f1  # offline replay of a recorded incident (11 calls / 0 mismatches)
make demo ID=f1    # investigate a fixture, show the frozen payload; approve with --approve HASH
make ui            # Streamlit approval screen (needs SHERLOG_MODEL_* env)
make help          # every target; unimplemented ones fail loudly
```

Requires [uv](https://docs.astral.sh/uv/). Python 3.12 is pinned by `.python-version` — the system
Python is never touched.

## Architecture

```mermaid
flowchart TD
    A["Alert or recorded fixture"] --> B["collect_signals: read-only MCP logs, metrics, k8s, git"]
    B --> C["generate_hypotheses: model returns 3-5 drafts, no confidence field"]
    C --> D["plan_tests and evaluate: falsification loop"]
    D --> E["synthesise_rca: cited RCA or abstain"]
    E --> F["draft_remediation: closed-catalog plan plus approval request"]
    F --> G["approval gate: typed payload hash"]
    G --> H["execute_remediation: KubectlMutationClient"]
    H --> I["verify SLI for 300 s"]
    I --> J["recovered | rolled_back | escalated"]
```

The graph (`src/sherlog/graph/`) holds only the read-only investigation and plan drafting.
Approval, execution and verification live in `src/sherlog/remediation/`, so investigation code
cannot import a mutation client (proven by `tests/test_evil_payload.py`).

## What is deliberately unusual here

- **Confidence is computed, not claimed.** The model cannot emit a confidence score at all: the
  object it is allowed to return has no such field (`HypothesisDraft`). The number comes from a
  rubric over the evidence set — see [ADR-0003](docs/adr/0003-deterministic-confidence-rubric.md).
- **"I don't know" is a valid answer.** Abstaining is a first-class terminal state, and the eval
  contract refuses to load without an abstain case.
- **The exam is designed to catch a lucky guess.** Five of eight cases (D1–D5) are distractors or
  edge cases where the obvious suspect is innocent or the honest answer is abstain; two are held
  out so prompt tuning cannot be scored against them.
- **The human approves a hash, not a description.** See
  [ADR-0004](docs/adr/0004-two-phase-approval.md).
