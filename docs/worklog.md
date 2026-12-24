# Worklog

Autonomous session, newest entries on top. Timestamps are UTC.

## 2026-12-22
- **16:17** — D3 model backend: sherlog.llm.http (one OpenAI-compatible chat-completions adapter for Groq/Gemini/Ollama, configured by SHERLOG_MODEL_BASE_URL/API_KEY/NAME; non-2xx, non-JSON or schema-invalid completions raise ModelError, never coerced). Harness CLI runs all 8 fixtures with the configured model and reports passed/8 vs M1 target; Makefile eval-cold wired. Offline tests cover env config, valid completion, bad JSON, schema violation, transport failure. Real M1 number needs a provider key (unset here) — make eval still fails loudly with the exact env vars to set. make check green: 135 passed, ruff + mypy --strict clean on 40 files.
- **15:57** — D5 recorded: victim gets an inconclusive fault (2% random AmbiguousFailure, no signature); injector rolls it with the good sha. Graph abstains: all four hypotheses ruled out, category unknown, next_checks present; harness pass; replay 11/0. Fixtures now 8/8 (F1, F2, F3, D1, D2, D3, D4, D5). Next: model backend so make eval can graduate from 'no backend' to a real M1 number.
- **15:36** — D2 recorded: new noisy-neighbour deployment (scaled 1 for the run) burns CPU alongside a bad_deploy (sha a1b2c3d4 -> badc0de). Graph: bad_deploy supported, infra + resource_leak ruled out, harness pass, replay 11/0. Fixtures 7/8 — only D5 (inconclusive) left.
- **17:50** — D1 recorded: injector runs an innocent deploy (sha 1a0ce07) then db_leak with the same sha; history shows rev 24 and 25 both 1a0ce07, so BAD_DEPLOY is ruled out by the same-sha rule in either hypothesis order. resource_leak supported, harness pass. Fixtures: F1, F2, F3, D1, D3, D4 (6/8). Remaining: D2 (noisy neighbour), D5 (inconclusive), then ADR-0003 rubric weights and the model backend.
- **15:30** — README W4 status updated (5/8 fixtures). Pushed: f6a883d (rollout history + F2), 8cef017 (F3), 1580d58 (D4), 5ce023b (D3). Next: D1 needs a rubric that breaks the bad_deploy/resource_leak tie; D2 needs a noisy neighbour pod; D5 an ambiguous scenario; then D3 model backend and the CI eval workflow.

- **15:27** — D3 recorded: injector `none` scales loadgen to 2 (twice the requests, no fault); TRAFFIC judge requires rps >= 7 while the error ratio is < 2%. Graph on fixtures/d3: traffic supported, bad_deploy + resource_leak ruled out, harness pass, replay 11/0. Fixtures now: F1, F2, F3, D3, D4 (5/8).

- **15:24** — D4 recorded: injector scales postgres to 0 (app untouched, same sha); DEPENDENCY judge reads the error fingerprint (PoolTimeout / connection) AND pool not saturated — that is what separates it from F2. Graph on fixtures/d4: category dependency, bad_deploy + resource_leak ruled out, harness pass, replay 11/0.
- **15:25** — Caveat noted: error_fingerprints looks back 30m, so fixtures recorded within 30m of each other inherit earlier faults' errors (d4 sees F1's AttributeError). Harmless for the judges so far; future recordings should be spaced or use a clean window.

- **15:20** — F3 recorded: injector sets memory limit 16Mi/32Mi (same git sha), `rollout status` is skipped for oom because OOMing pods never become ready; INFRA test reads `last_reason == OOMKilled` from list_pods. Graph on fixtures/f3: category infra, bad_deploy ruled out, harness pass, replay 11 calls / 0 mismatches.

- **14:52** — Session start. HEAD `831e0ec` (F2 victim fault pushed), tree clean. Plan: rollout-history evidence → honest "new deploy" judge → re-record F1 + record F2 → verify with `make check` and CI.
- **14:55** — Code: `k8s.rollout_history` tool (ReplicaSets: revision, git_sha, created_at); snapshot now makes 11 calls; `_judge_rollout` asks "latest revision's sha differs from previous" instead of "sha is non-empty"; `wait_for_fault` is per-fault (bad_deploy: 5xx ratio; db_leak: pool gauge + 5xx); `record` reads the fault from `evals/cases.yaml` instead of assuming bad_deploy. ruff + mypy clean.
- **14:56** — Started re-record of F1 then F2 against the live kind stack.
- **15:02** — F1 re-recorded (11 calls incl. `rollout_history`). F2 record failed honestly: `wait_for_fault` timed out because the running pod image was from W1 and had no `db_leak` code. Rebuilt + loaded the image (`make image`).
- **15:04** — Second F2 attempt caught a real threshold bug: pool gauge reached 11 but the 5xx ratio stayed at 1.3% (below the 2% bad-deploy threshold). F2's signal is saturation, not ratio — wait condition changed to "pool gauge ≥ 4 AND any 5xx in 2m". Third attempt recorded `fixtures/f2` (11 calls, 0 mismatches on replay).
- **15:14** — F2 tests added (harness pass end-to-end; graph blames the pool and rules BAD_DEPLOY out). `make check`: 115 passed, ruff + mypy clean.
