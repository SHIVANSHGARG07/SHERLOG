# 3-minute demo

The story: an alert fires → the agent explains what changed with cited evidence → proposes one
action from a closed catalog → the human approves a **hash** → execute → verify (or roll back /
escalate). Nothing mutates before approval.

## Before the clock

```bash
uv sync
make up                                   # optional for a live execute: kind + Prometheus + Loki
export SHERLOG_MODEL_BASE_URL=...         # free tier: Groq / Gemini OpenAI endpoint / local Ollama
export SHERLOG_MODEL_API_KEY=...
export SHERLOG_MODEL_NAME=...
```

Without the three variables `make demo` / `make ui` / `make eval` fail loudly with the exact
names — a scripted backend is never silently substituted for a model (design D3).

## 0:00 — the evidence is replayable (20 s)

```bash
make replay ID=f1      # 11 calls, 0 mismatches — offline, from the committed fixture
```

Say: every tool envelope the graph will read is recorded; replay never falls back to the network.

## 0:20 — investigate (read-only) and show the frozen payload (40 s)

```bash
make demo ID=f1
```

Point at: the cited RCA (every claim carries `E#` ids) → the plan from the closed catalog
(`rollout_undo` to revision 15, risk `medium`, blast radius, 300 s verify query, rollback to
revision 16) → the `payload hash`. Note it stops at **"not executing: approval required"** —
investigation has no mutation client at all.

## 1:00 — approve the hash, execute, verify (40 s)

```bash
uv run python -m sherlog.run f1 --approve <the hash from above> --approver shivansh
```

First show the refusal: type a wrong hash → `FAIL: hash does not match the frozen payload;
nothing executed` (zero kubectl calls, zero SLI reads). Then run with the real hash: the gate
re-computes `sha256(canonical(action, args))`, executes through `KubectlMutationClient`, then
re-reads the alert SLI across the verify window. Outcome is `recovered`, `rolled_back` (typed
`RollbackSpec`), `escalated` (e.g. `restart_pods` has no rollback), or `no_action` — never silence.

## 1:40 — the approval UI (40 s)

```bash
make ui
```

Pick `f1` → **Investigate** → the screen shows the same RCA, plan, blast radius, verify query and
hash → type the hash → **Approve & execute** → outcome and verification samples. Wrong hash is
refused in place; no backend shows a loud error and renders nothing.

## 2:20 — the abstain path (20 s)

```bash
make demo ID=d5
```

The incident is inconclusive: the graph **abstains** with `next_checks`, and the plan is
`escalate` with no verify/rollback — there is nothing safe to mutate.

## 2:40 — the exam (20 s)

```bash
make eval-cold
```

Prints per-case verdicts, the M1 target (6/8), the M7 abstain-rate counter-metric gate, tokens per
incident (M4) and the rubric version (`adr-0003/v1`). Without a model key `make eval` fails loudly
with the three env vars to set.

## Lines worth saying if a question comes

- **M2 is structural**: `graph/`, `mcp/`, `llm/`, `evals/` cannot import the gate/executor/verify
  and there is no client to call; an injected log line stays inert in `evidence.excerpt` and never
  reaches the model prompt (summaries only). Evil-payload tests prove it.
- **The rubric exposed a real bug**: F3 had been recorded 6 minutes after F2, inheriting F2's
  connection errors; DEPENDENCY outranked INFRA under real weights. Fixed by clean re-recording
  (D3 + F3), not by tweaking the scoreboard.
- **Missing facts escalate**: F3's snapshot has no memory limit, so the graph proposes `escalate`
  naming the missing fact instead of guessing `patch_config` arguments.
- The honest M1–M6 table and known gaps live in [`docs/eval-report.md`](eval-report.md).
