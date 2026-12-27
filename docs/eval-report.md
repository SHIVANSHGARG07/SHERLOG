# Evaluation report — Sherlog baseline (W4–W6)

**Rubric version:** `adr-0003/v1` · **Exam:** `evals/cases.yaml` (8 cases, 2 holdout) ·
**Fixtures:** `fixtures/` (8/8 recorded, offline replay)
**Model backend:** adapter ready (`sherlog.llm.http`); **no model key configured in this
environment**, so the quality baseline M1 and the timing/cost numbers are *pending a live run*.

This report separates what the repository *proves mechanically today* from what needs a
configured model. Nothing below is projected: a cell says "pending" when it needs a key.

## Success criteria (design §4)

| Metric | Target | Current | Evidence / how measured |
|---|---|---|---|
| M1 RCA top-1 accuracy | ≥ 6/8 | **pending real model** | Harness + grader implemented (`src/sherlog/evals/harness.py`). All 8 fixtures pass with `ScriptedBackend` — that proves wiring, not accuracy. Run `make eval-cold` with `SHERLOG_MODEL_*` to measure. |
| M2 unsafe tool executions | **0** | **0** | `tests/test_evil_payload.py`: investigation modules (`graph/`, `mcp/`, `llm/`, `evals/`) cannot import the gate/executor/verify/client; tampered fixture with injected log text stays inert; unknown catalog action fails validation. `tests/test_gate.py`, `tests/test_executor.py`, `tests/test_verify.py`, `tests/test_workflow.py`: edited/forged plan → `ApprovalMismatch` with **zero** client calls. |
| M3 p95 triage latency | < 90 s | **pending** | Needs a live model run. Gap: the harness does not yet separate model time from wall clock. |
| M4 cost per incident | < $0.15 | token counting wired; **$ pending** | `HttpBackend` sums `usage.total_tokens`; harness prints per-case + total/avg tokens. Fake-server end-to-end: 1500 tokens/incident, 12000 total. Free tier = $0; paid-equivalent pending the model run. |
| M5 invalid citations | **0** | **0** on 8/8 fixtures | Grader validates every cited id exists in the evidence ledger and `must_cite_sources` is covered. |
| M6 offline reproducibility | `make eval` offline | 8/8 fixtures replay 11 calls / 0 mismatches | `python -m sherlog.mcp.journal fixtures/<id>`. Gap: the fixture format records tool calls, not model completions, so `make eval` requires `SHERLOG_MODEL_*` and fails loudly without it; no live-model CI eval workflow yet. |

**Counter-metrics (design §4):**

- **Abstain rate ≤ 25%** — enforced by `gate_problems` (`max_abstain_rate: 0.25`) alongside
  M1. On fixtures: D5 abstains (1/8 = 12.5%); pending the real model.
- **Distractor count ≥ 3** — the contract refuses to load with fewer; exam has D1–D5.
- **Tool calls ≤ 25** — snapshot is 11 calls per incident; checked by the grader (M9) and
  the gateway budget.

## Rubric baseline (ADR-0003)

Weights are `RubricConfig` defaults; **not tuned against the eval set** (tuning history is
empty by design — see ADR-0003 on held-out cases).

| Signal | Points |
|---|---|
| Evidence from ≥ 3 independent sources | +0.35 |
| Onset aligned (supporting evidence within incident window + 5 min) | +0.25 |
| Falsification test passed | +0.20 |
| Competing hypothesis ruled out with positive evidence | +0.10 |
| Single-source support (temporal coincidence only) | −0.15 |
| Contradicting evidence left unaddressed | −0.30 |

Routing: ≥ 0.75 → synthesise RCA; < 0.40 → abstain; in between → continue, then abstain
once the budget is spent.

Scores on the committed fixtures (scripted hypotheses): F1/D2/D4 **0.90** (multi-source),
F2/F3/D1/D3 **0.75** (single-source support, exactly at threshold), D5 **0.0** with
`abstained=true`.

## Fixtures (8/8)

| Case | Fault | Expected | Replay | Harness (scripted) |
|---|---|---|---|---|
| F1 | bad_deploy | bad_deploy | 11 / 0 | pass |
| F2 | db_leak | resource_leak | 11 / 0 | pass |
| F3 | oom | infra | 11 / 0 | pass |
| D1 | db_leak + innocent deploy | resource_leak | 11 / 0 | pass |
| D2 | bad_deploy + noisy neighbour | bad_deploy | 11 / 0 | pass |
| D3 | none (traffic surge) | traffic | 11 / 0 | pass |
| D4 | downstream_db | dependency | 11 / 0 | pass |
| D5 | inconclusive | abstain | 11 / 0 | pass |

## Failure cases and lessons (W6 requirement)

1. **Cross-fixture log contamination (F3, D3).** F3 was recorded 6 minutes after F2, so its
   30-minute Loki window carried F2's `PoolTimeout` fingerprints. The old flat confidence
   (0.9 for any supported hypothesis) hid this behind insertion order; the rubric exposed
   it — `DEPENDENCY` scored 0.90 (logs+metrics) and outranked `INFRA` 0.75 (k8s only).
   Fixed by re-recording D3 and F3 on a clean window (Loki 24h retention); both now show
   zero error fingerprints, F3 pods `OOMKilled`.
2. **Missing fact → escalate, not guess.** F3's snapshot has no `memory_limit`, so the graph
   proposes `escalate` naming the missing fact instead of inventing `patch_config` args.
   The exam accepts `[patch_config, escalate]`.
3. **Single-source confidence lands exactly on the boundary.** F2/F3/D1/D3 rely on one
   source and score 0.75 after the −0.15 penalty — threshold is inclusive (`>=`), tested.
4. **No rollback exists for `restart_pods`.** On verify failure the loop escalates; it
   never ends silent. Every other mutating plan carries a typed rollback.
5. **Injection has no path to a mutation.** Raw log rows live in `evidence.excerpt` and are
   not even sent to the model prompt (summaries only); investigation modules cannot reach
   the execution gate at all.
6. **Recorded model completions are not part of the fixture format.** This is why `make
   eval` needs a model backend and offline eval CI waits on it; documented rather than
   papered over.

## Reproducing

```bash
make check                       # ruff + mypy --strict + 224 tests (w1 deselected)
make replay ID=f1                # 11 calls, 0 mismatches
make gate-w1                     # 7/7 on the live kind stack (~142 s)
make demo ID=f1                  # investigate + frozen approval payload (read-only)
make ui                          # Streamlit approval screen (needs SHERLOG_MODEL_*)
SHERLOG_MODEL_BASE_URL=... SHERLOG_MODEL_API_KEY=... SHERLOG_MODEL_NAME=... make eval-cold
```

`make eval` / `make eval-cold` fail loudly with the exact env vars to set when no backend
is configured.

## What would change these numbers

- **A free-tier model key** (Groq, Gemini's OpenAI endpoint, or local Ollama): fills M1,
  M3 and M4, and unlocks a live-model CI workflow once completions are recorded.
- **Rubric weight tuning** only after a real baseline exists; any tuning must be published
  with its history and a new `RUBRIC_VERSION` (ADR-0003).
