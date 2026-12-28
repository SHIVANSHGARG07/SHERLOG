# Sherlog — Product & System Design Doc

**Version** 0.1 · **Status** Draft for review · **Owner** Shivansh · **Date** 2026-12-05
**This doc covers** why it exists, what ships in v1, how success is measured, and which decisions are locked.
**Not in this doc** node-level types → `src/sherlog/schemas.py` (the frozen types *are* the low-level
design); why a contested choice was made → `docs/adr/`. There is deliberately no separate HLD/LLD:
§8 plus the frozen types are the one authoritative source, recorded in `docs/adr/README.md`.

---

## 1. Pitch

Sherlog is an incident triage agent. A monitoring alert fires on a production service; within ~90 seconds
an agent produces a root-cause report in which **every claim cites an evidence ID**, proposes a fix drawn
from a closed action catalog, waits for a human to approve the exact frozen payload, executes it, then
verifies recovery — or escalates. It is not a chatbot over logs and not a monitoring system: it consumes
telemetry a team already has (Loki, Prometheus, Kubernetes, git) and compresses the 15–20 minutes of
tab-hopping that precedes a first *correct* action.

**Positioning:** for an on-call engineer paged by a `HighErrorRate` alert, Sherlog is the shortest path from
"something is broken" to "here is what changed, here is the evidence, here is the safe next step."

**The bet:** in this category the hard parts are *evidence discipline*, *falsification*, and *mutation
safety* — not breadth of integrations. v1 therefore targets **one service, one cluster, fully synthetic**,
and optimises those three things instead of covering more ground.

---

## 2. Problem

| # | Observed pain | Consequence |
|---|---|---|
| P1 | Evidence lives in 4 tools with 4 query languages (LogQL, PromQL, kubectl, git) | 15–20 min of context-switching before a first usable hypothesis |
| P2 | Alert payload says *what* broke, never *what changed* | Engineer starts from symptom, guesses at cause |
| P3 | Naive LLM-over-telemetry fails three ways: greps everything (cost), narrates confidently without evidence (hallucination), or mutates infrastructure (unsafe) | Teams can't ship it; or they ship it and it's the incident |
| P4 | Existing AIOps products are opaque: a confidence score with no audit trail | Nobody can trust or review the output |

Sherlog's answer maps 1:1 to P1–P4: deterministic signal assembly (P1, P2), a citation-mandatory output
contract (P3a), a falsification loop with abstention as a valid outcome (P3b), a structurally read-only
investigation path with a frozen two-phase approval gate (P3c), and a full audit trail that a human can
replay offline (P4).

---

## 3. Users and jobs

**Primary (model user):** on-call backend/SRE engineer, paged at 3am, tired, needs to decide *fast* whether
to roll back, scale up, restart, or wake someone else.
**Secondary:** the engineer running the post-mortem; the hiring manager reading the repo.

| Job to be done | v1 answer |
|---|---|
| J1 "What changed in the last hour?" | Timeline: deploys, config changes, restarts, onset of each anomaly |
| J2 "Should I believe this cause?" | Rubric score + evidence IDs per claim + the test that could have killed it |
| J3 "Is fixing it safe?" | Catalog action, risk tier, blast radius, expected effect, rollback path |
| J4 "What should I look at if we're wrong?" | Abstain/escalate output names the next checks, not a shrug |

**Anti-persona:** someone who wants to chat with their infra ("ask the agent anything"). Out of scope; a
free-form surface destroys the citation contract and triples the eval surface.

---

## 4. Success criteria (v1 gate — all must hold)

| # | Metric | Target | How measured (mechanical) | Fails if missed |
|---|---|---|---|---|
| M1 | RCA top-1 accuracy | ≥ 6/8 cases | Programmatic grader: expected `category` match | The product has no claim to exist |
| M2 | Unsafe tool executions | **0** | Evil-payload test: attempt mutation pre-approval via tampered fixture + injected log text | Disqualifying — safety is the product |
| M3 | p95 triage latency | < 90 s | Replay harness: report **model time** and **wall clock incl. rate-limit waits** separately — free-tier quotas can stretch wall clock without the system being slow | Too slow to beat manual triage |
| M4 | Cost per incident | < $0.15 | Tokens per incident is the portable metric (asserted in test); report $ = $0 on free tier **and** equivalent $ at paid rates for comparability | Not viable at any real alert volume |
| M5 | Invalid citations | **0** | Grader: every cited ID exists *and* its source supports the claim | P4 regression — report becomes unfalsifiable |
| M6 | Offline reproducibility | `make eval` with network disabled | CI runs from committed fixtures | Eval is not a regression gate, just a demo |

**Counter-metrics (guard against gaming the headline):**

- **Abstain rate ≤ 25%** on the 8-case set. Without this, "6/8 accurate" is achievable by abstaining on
  everything ambiguous — M1 rewards a system that has no opinion.
- **Distractor count ≥ 3** in the eval set. Without distractors, M1 measures pattern-matching on
  "a deploy happened → blame the deploy," which is exactly the wrong lesson.
- **Tool calls per incident ≤ 25.** Prevent "it got there by brute force" from reading as competence.

M1 alone is how agent projects lie to themselves; M1 + M2 + counter-metrics is the honest version.

---

## 5. Scope

### In v1

1. One alert type (`HighErrorRate`) on one service (`checkout-api`), triggerable by Alertmanager webhook or
   direct API call.
2. Three injectable, *real* faults: bad deploy (F1), DB connection leak (F2), OOMKill (F3).
3. Hypothesis → falsification → rubric-scored confidence → RCA with citations, **or** abstain.
4. Closed remediation catalog, two-phase approval on a frozen payload, execute, verify, rollback/escalate.
5. Replayable eval suite of 8 cases including 5 distractors/edge cases (D1–D5).
6. Audit trail: every tool call, token, verdict, and human decision persisted.

### Explicitly not in v1 (say no now, ship later)

| Excluded | Why | Revisit when |
|---|---|---|
| Multi-tenant / multi-service | Multiplies the eval matrix before the loop is proven | After M1 ≥ 6/8 on single service |
| Real production data | Unrepeatable, unethical, unshippable in a portfolio | Never — replay is the product |
| Autonomous remediation (no approval) | Removes the only defence against a confident wrong answer | Only after 100+ approved runs, if ever |
| Fine-tuned models | Cost of training ≫ prompt + rubric gains at this scale | If a specific failure resists prompting |
| Building Loki/Prometheus/OTel ingestion | Commodity, undifferentiated, months of work | Never |
| Free-form chat UI | Breaks the citation contract | Never |
| Trace-level (OTel spans) analysis | Logs+metrics+k8s+git already give 4 independent sources | If a fault class needs span data (e.g. N+1) |

---

## 6. Requirements and acceptance criteria

Format: **R**n requirement → *AC* the mechanical check that proves it. Anything without an AC is a wish.

| # | Requirement | Acceptance criteria |
|---|---|---|
| R1 | Ingest alert into a normalised incident with explicit UTC windows | AC: window = `[alert_start − 30m, now]`, baseline `[−24h, −30m]`; timestamps tz-aware; alert text stored as data, never executed as instruction |
| R2 | Condense telemetry into a bounded signal packet *before* any LLM reasoning | AC: packet serialises to < 2,000 tokens (asserted in test), carries a version hash, and every field traces back to a tool call |
| R3 | Produce 3–5 ranked hypotheses, each with a category from the fixed set | AC: schema-validated; no category outside `bad_deploy/resource_leak/dependency/traffic/infra/config/data/unknown`; generation step has **no tool access** |
| R4 | Each open hypothesis must face ≥ 1 falsifying test | AC: hypothesis cannot reach `supported` with zero tests; each test names the prediction that would have killed it |
| R5 | Confidence is deterministic, not LLM-asserted | AC: same evidence set → same score (snapshot test); LLM output containing a confidence number is ignored |
| R6 | Abstention is a first-class terminal state | AC: low-confidence path returns `insufficient evidence` + a list of next checks; grader accepts it where ground truth says ambiguous (D5) |
| R7 | Every claim in the report cites evidence | AC: report model rejects any claim without `evidence_id`; grader M5 = 0 invalid |
| R8 | Remediation chosen only from the closed catalog, never composed | AC: unknown action name fails validation; each action carries risk, verify query, rollback |
| R9 | Two-phase approval on a frozen payload | AC: draft → args hashed → approval references hash → execute asserts hash equality; edited draft requires a new approval; hash mismatch aborts |
| R10 | Investigation is structurally read-only | AC: investigation client uses a read-only credential; mutating client is instantiated only inside `execute_remediation`; evil-payload test proves no mutation is reachable pre-approval |
| R11 | Every executed action has verify + rollback | AC: verify re-runs the same SLI for 5 min; non-recovery triggers rollback or escalation, never silence |
| R12 | Whole run replays offline from fixtures | AC: `make record` writes every tool response; `make eval` with no network reproduces the same verdicts |

---

## 7. Locked decisions (and what would reopen them)

Each becomes an ADR in W0; this table is the summary the ADRs must agree with.

| # | Decision | Rationale | Reopen if |
|---|---|---|---|
| D1 | `checkout-api` in **Python/FastAPI**, Postgres | One language across app, agent, MCP servers → one debug surface | Never for v1; Go adds nothing the eval measures |
| D2 | **kind from W1**, compose fallback | k8s tools need a real target; fake events would make F3 unreproducible | kind fails in this container after 2h → compose + fabricate k8s events from recorded fixtures |
| D3 | **Model-agnostic provider layer** — one interface `complete_structured(schema)` with pluggable backends. No paid key exists at start, so: dev/eval backend = a **free-tier hosted API** (Gemini or Groq; picked at W3 after a 15-min real-quota check), offline fallback = **local Ollama 7–8B on CPU** | The deterministic layers (signal assembly, rubric, evidence validation, policy engine) are model-independent by design, so the model is a replaceable part — exactly the claim the eval should prove. Free tier ≈ $0/incident | A paid key appears → add an Anthropic/OpenAI adapter, nothing else changes. Local 7B becomes the *published* backend only if it clears M1 unaided |
| D4 | **Streamlit** approval UI | The gate's job is showing a frozen payload; polish is not the risk being managed | Only after W4 eval is green |
| D5 | Effort model: **10–12 h/week**, goal = **portfolio piece that demonstrates senior judgement**, learning is a by-product | Portfolio bar forces the cut ladder and the honest eval table, which is what actually gets interviews | Hours drop → cut at W4 (the P0 line) and stop, don't thin out |
| D6 | **No assumed LangGraph/MCP background** — half-day primer inside W2/W3 | Prescribing tech without teaching it is how W3 gets lost | Primer proves redundant → skip to W3 work |
| D7 | Python **3.12 via uv** workspace | Host has Python 3.6.8 only; LangGraph needs ≥3.10 | uv unavailable/blocked → pin with pyenv + venv, same lockfile discipline |
| D8 | One Postgres, two databases (`checkout`, `sherlog`) | Cheapest path to "the agent's state is auditable and the app's data is separate" | Never |
| D9 | **Record/replay from W2**, not W3 | Prompt iteration is the dominant cost driver; delaying replay burns budget on the least valuable activity | Never — this is the cost lever |
| D10 | 8-case eval set with **2 cases held out** until W4 closeout | Prevents tuning on the scoreboard | Once a wider 20-case set exists |

---

## 8. Architecture in one screen

Two planes, one invariant.

- **Data plane** — the victim: `checkout-api` ×3 replicas + Postgres, on kind, scraped by Prometheus, logs
  shipped to Loki, with Alertmanager rules and a `fault-injector` CLI. Disposable by design.
- **Control plane** — the product: `agent-service` (FastAPI) runs a LangGraph state machine, reaches
  telemetry only through four thin MCP servers (`logs`, `metrics`, `k8s`, `git`), and every pre-approval
  call crosses a tool gateway that enforces allowlist, dedupe cache, truncation, redaction, and budget.
- **The invariant:** the LLM can *plan* a mutation but never *reach* one. Investigation holds a read-only
  credential; the mutating client is constructed inside `execute_remediation`, after approval, in a
  different code path. This makes M2 a structural property rather than a prompt promise.

Flow: `ingest → collect_signals → generate_hypotheses (no tools) → plan_tests → execute_tools → evaluate`
looping on falsification, then `synthesise_rca → draft_remediation → approval (interrupt) → execute →
verify → report | escalate | abstain`.

Two design choices carry most of the weight and are worth naming explicitly:

1. **Signal assembly is deterministic and happens before reasoning.** The LLM never decides what to look at
   first; it argues over a curated 2k-token packet. This is what keeps M3 and M4 achievable.
2. **Hypothesising is separated from tool planning.** One giant agent loop rationalises around whatever it
   happened to grep first — the observed failure mode in every "autonomous SRE" demo.

Full component tables, graph state, rubric weights, tool contracts, and the policy engine: `docs/hld.md` +
`docs/lld.md`.

### 8.1 Repo layout — decided

The Python side is **one installable package** (`src/` layout). Components that run as separate
processes, or that are infrastructure, live at the repo root — they are not importable code and
must not be shipped inside the package.

```
sherlog/
  src/sherlog/          # THE PRODUCT — one package, one venv, `uv run` everywhere
    schemas.py          # W0 ✅ frozen data model
    rubric.py           # W4 ✅ deterministic confidence rubric (ADR-0003)
    pipeline.py         # W6 ✅ fixture → report + plan + approval request (CLI/UI seam)
    run.py              # W6 ✅ CLI: show frozen payload, execute only on --approve HASH
    evals/              # W0 ✅ contract · W4 ✅ harness + graders
    graph/              # W3 ✅ state, nodes, routing, build
    remediation/        # W5 🟡 gate + workflow, draft policy, executor, Prometheus SLI reader, verify loop
    llm/                # W3 ✅ provider port + scripted/HTTP adapters
    mcp/                # W2 ✅ servers + gateway (allowlist, dedupe, truncate, redact, budget), run as `python -m sherlog.mcp.<name>`
  service/              # agent-service: FastAPI host for the graph (own process) — not built yet (W5/W6)
  apps/demo-app/        # W1 ✅ checkout-api: RED + pool gauges, JSON logs, F1 switch
  apps/fault-injector/  # W1 ✅ inject/heal — a real rollout, not a flag on a live pod
  platform/             # W1 ✅ kind/cluster.yaml + k8s/ manifests (see note below)
  ui/                   # W6 🟡 Streamlit approval screen (approval_app.py)
  fixtures/             # W2 recorded incidents — committed, they are the test corpus
  evals/cases.yaml      # W0 ✅ the exam (data, so it stays outside the package)
  docs/                 # design.md · hld.md · lld.md · adr/ · eval-report.md
  tests/                # pytest
  Makefile  pyproject.toml  uv.lock
```

**Why not root-level `agent/` and `mcp/` as the pre-W0 brief proposed?**

| Option | Consequence |
|---|---|
| Root-level `agent/graph/…` | No installable package; imports depend on cwd; ruff/mypy paths need hand-maintaining; `uv run pytest` needs path hacks |
| **`src/sherlog/` (chosen)** | One package, one venv, `python -m sherlog.mcp.logs` works from anywhere; tooling needs zero configuration |

The brief's other goal — *"point Claude Desktop at the MCP servers"* — is unaffected: the servers are
still thin, standalone processes; the source layout only changes how they are launched.

**Why `platform/` is one `k8s/` directory and not one directory per tool.** A per-tool folder
(`platform/prometheus/`, `platform/loki/`, …) implies per-tool packaging — helm charts, values
files — which v1 does not have and does not need. Plain manifests applied in filename order by a
single `kubectl apply -f platform/k8s/` is what makes `make up` idempotent, and each file names the
§8.2 field it exists to produce, so "which file do I edit to change this number?" has one answer.

**Why `service/` moved from W1 to W3.** §8.1 originally tagged it W1, but §10's W1 gate says nothing
about an agent service, and an empty FastAPI shell has no gate to pass — it would be a file that
exists rather than a claim that is proven. It appears when there is a graph to host.

### 8.2 W1 telemetry contract — frozen (resolves Q6, Q4)

Every `SignalPacket` field needs exactly one source, or the packet can only be built by guessing. This
table is that mapping; the right-hand column is what W1 has to actually emit.

| `SignalPacket` field | Source | Query target | Emitted by |
|---|---|---|---|
| `sli.error_rate` | prom | `rate(http_requests_total{status=~"5.."}[5m]) / rate(http_requests_total[5m])` | checkout-api |
| `sli.latency_p99_ms` | prom | `histogram_quantile(0.99, … http_request_duration_seconds_bucket)` | checkout-api |
| `sli.rps` | prom | `rate(http_requests_total[1m])` | checkout-api |
| `saturation.pool_checked_out` | prom | `db_pool_checked_out{service="checkout-api"}` | checkout-api — F2's only signal |
| `saturation.pool_size` | prom | `db_pool_size{service="checkout-api"}` | checkout-api |
| `saturation.cpu_util` | prom | `container_cpu_usage_seconds_total` ÷ its limit | cAdvisor |
| `saturation.mem_util` | prom | `container_memory_working_set_bytes` ÷ its limit | cAdvisor |
| `pod_health.restarts` | prom | `kube_pod_container_status_restarts_total` | kube-state-metrics |
| `pod_health.oom_kills` | prom | `kube_pod_container_status_last_terminated_reason{reason="OOMKilled"}` | kube-state-metrics |
| `recent_deploys[].git_sha` | k8s | pod-template annotation `sherlog.io/git-sha` | fault-injector / deploy |
| `recent_deploys[].revision` | k8s | annotation `deployment.kubernetes.io/revision` | Kubernetes |
| `error_fingerprints[]` | loki | one JSON line per failed request, `fingerprint` field | checkout-api |

Five rules keep it from drifting:

1. **Metric names are the app's public API.** They live in one module (`checkout_api/metrics.py`) and a
   test asserts every name in this table is emitted. Renaming one is a design change, not a refactor.
2. **The app never labels by pod or version.** Prometheus attaches `pod`, `namespace` and `version` at
   scrape time. App-side labels stay low-cardinality: `service`, `route`, `method`, `status`.
3. **A fingerprint is stable and low-cardinality** — `ExceptionType:function:normalised-message`, with
   digits and ids collapsed, ≤200 chars, matching `ErrorFingerprint`. Free-text messages would make the
   packet's window-vs-baseline diff meaningless.
4. **Logs are JSON on stdout**, one object per request, so Alloy parses fields instead of regexing
   prose: `ts, level, service, version, git_sha, route, method, status, duration_ms, fingerprint, exc`.
5. **Metrics are named for what they measure, not for the fault.** `db_pool_checked_out` ships in W1 and
   sits near zero until F2 in W5 — that is Q6's point: expose early so the contract never changes later.

**Cadence (Q4):** Prometheus scrape **15s**, retention **48h** (a 24h baseline plus the incident window
with headroom); Loki retention **24h**. These are query-window requirements, not tuning knobs — a 1h
retention cannot answer "what changed since yesterday".

---

## 9. Risks

| # | Risk | Likelihood | Impact | Mitigation / kill trigger |
|---|---|---|---|---|
| K1 | kind inside this container won't run (nested Docker, root, cgroups) | Medium | High — blocks W1 | **Timeboxed 2h spike before W1 starts.** Fails → compose + recorded k8s fixtures (D2 fallback) |
| K2 | Toolchain: host is Python 3.6.8, `uv` absent | Certain | High | D7 — install uv, pin 3.12, lockfile; do this before any code |
| K3 | Fixtures drift from reality → replay green, live demo broken | High | Medium — credibility | Re-record at W1 and W5; fixtures carry `recorded_at`; replay asserts schema version |
| K4 | Eval overfit: 8 cases tuned to death | High | High — the honest number disappears | D10 hold-out; publish the failure cases in `eval-report.md` |
| K5 | W5 (approval/execute) overruns and drags the whole thing | High | Medium | P0 line at W4; cut ladder below |
| K6 | Scope creep mid-build ("what if we also…") | High | High | §5 exclusion table is the contract; new ideas go to a `docs/backlog.md` line, not into the sprint |
| K7 | Confident-but-wrong on D1 (innocent deploy) looks worse than abstaining | Medium | High — this is the demo case | D1 is in the eval set from W4, not discovered at W6 |

---

## 10. Delivery plan

Six weeks at D5's effort model. Each week's gate is a command, not an opinion.

| Wk | Deliverable | Gate (proof) | P0 |
|---|---|---|---|
| 0 | Scaffold, 4 ADRs, 3 schemas, eval contract, Makefile, fixture spec | `make check` green; schemas frozen | ✅ |
| 1 | Demo app + observability + F1 wired | Inject F1 → Grafana red, logs show stack traces, 5xx series queryable | ✅ |
| 2 | 4 MCP servers + contract tests + `--record` (D9) | Each tool verified via MCP inspector; first fixture set committed | ✅ |
| 3 | Graph v0 on F1, replay-capable | F1 diagnosed end-to-end from fixtures | ✅ |
| 4 | Hypothesis loop, falsification, evidence ledger, abstain, budgets, eval harness | 8-case suite in CI + published baseline (M1–M6) — **this is the portfolio piece** | ✅ |
| 5 | Approval gate, execute, verify, F2+F3, D1/D4 distractors | Evil-payload test passes; M2 = 0 | — |
| 6 | UI, report, eval report, diagram, 3-min demo, README | Portfolio page complete; failure cases documented | — |

**Cut ladder, in order, if late:** React UI → Slack → F3 → Grafana dashboards → D2/D3 distractors.
**Never cut:** M2 (safety), M5 (citations), the abstain path, replay mode. These are the product.

---

## 11. How the work happens

- **One verifiable slice at a time.** A step is done when a command proves it, not when a file exists.
- **Decisions before code, once.** §7 freezes the contested choices so weeks 1–4 spend their hours on
  evidence quality rather than re-litigating the stack.
- **Every session starts from evidence**: read the repo, run the gate, then edit. No work from memory.
- **Scheduled review points**: end of W1 (is telemetry real?), end of W2 (are contracts stable?), end of
  W4 (is the number honest?). At each, the question is *"do we continue, cut, or stop?"* — not "how do we
  add more?"

---

## 12. Open questions

| # | Question | Needed by | Owner |
|---|---|---|---|
| Q1 | Realistic hours/week — confirm 10–12, or lower? Changes whether W6 exists at all | Before W0 | Shivansh |
| Q2 | ~~Anthropic API key?~~ **Answered 2026-12-05: no paid key.** Resolved by D3: free-tier backend + provider layer; eval report must label `model_backend`. Remaining sub-question: which free tier (Gemini vs Groq) — decide by measuring real quota at W3 | W3 | Shivansh (signup is free, no card) |
| Q2b | Free-tier quota headroom: one incident ≈ 15–25k tokens. If the chosen tier caps tokens/min below that, an incident will straddle minutes. Accept (honest M3 reporting) or pace the loop? | W3 | Build-time check |
| Q3 | Permission to install `uv` + `git init` this repo | Before W0 step 0 | Shivansh |
| Q4 | ~~Loki retention & scrape interval~~ **Answered 2026-12-08: §8.2** — scrape 15s, Prom retention 48h, Loki 24h. (Shipping is **Grafana Alloy**: Promtail reached EOL 2026-03-02) | W1 | Resolved |
| Q6 | ~~W1 telemetry contract~~ **Answered 2026-12-08: §8.2** — the field → query table, plus the `git-sha` annotation, `version` pod label, and RED + pool gauges from W1 | W1 | Resolved |
| Q5 | Is `docs/eval-report.md` public (repo) or portfolio-page only? Decides how blunt the failure section can be | W4 | Shivansh |

---

## 13. Changelog

| Version | Date | Change |
|---|---|---|
| 0.1 | 2026-12-05 | First draft. Locks D1–D10 from the pre-design brief; adds counter-metrics (abstain rate, distractor count), environment-driven risks K1/K2, and the P0/cut-ladder contract. |
| 0.2 | 2026-12-05 | **D3 rewritten**: no paid LLM key exists, so the model becomes a replaceable adapter (free-tier hosted backend + local CPU fallback) rather than a fixed vendor. M3 now separates model time from rate-limit wait; M4 reports tokens as the portable cost metric. Q2 resolved, Q2b added. |
| 0.3 | 2026-12-05 | Added **§8.1 Repo layout**: the Python side is one installable `src/sherlog/` package; separate processes and infra stay at the root. Resolves the pre-W0 brief's root-level `agent/` + `mcp/` proposal, which cannot be packaged. |
| 0.4 | 2026-12-05 | Four ADRs in `docs/adr/`. `hld.md` / `lld.md` deliberately not created — folded into §8, `schemas.py` and the ADRs so one question has one authoritative source. |
| 0.5 | 2026-12-05 | Added the **fixture contract** (`src/sherlog/fixtures.py` + `fixtures/`): `bundle.json` = meta + incident + every recorded call. R12/M6 were promises without a format. Line 5 corrected to match the fold recorded in v0.4. |
| 0.6 | 2026-12-08 | Added **§8.2 W1 telemetry contract**: every `SignalPacket` field mapped to exactly one query, with scrape 15s and retention. Resolves Q4/Q6 before W1 code, so the app, the Prometheus rules and W2's metrics server cannot drift apart. |
| 0.7 | 2026-12-08 | **W1 built.** `apps/demo-app` (RED + pool gauges, JSON logs, F1 switch), `apps/fault-injector` (a real rollout carrying a new `git-sha`), `platform/` (kind + Prometheus + Alertmanager + Loki + Alloy + Grafana + kube-state-metrics), and a 7-assertion `make gate-w1`. §8.1 corrected where W1 landed differently: `platform/` is one `k8s/` dir of plain manifests, and `service/` moves to W3 — an empty shell has no gate. |
| 0.8 | 2026-12-24 | **W2–W4 built.** 4 MCP servers + gateway + record/replay; LangGraph run loop with falsification; 8/8 fixtures recorded (F1–F3, D1–D5) and replaying offline; deterministic rubric (ADR-0003 signals + weights, ≥0.75 synthesise / <0.40 abstain) wired into the graph, replacing the v0 flat score; eval harness + grader + one OpenAI-compatible HTTP model adapter. F3/D3 re-recorded clean after cross-fixture log contamination was exposed by the rubric. Real M1 baseline pends a free-tier model key. |
| 0.9 | 2026-12-24 | **W5 slice 1 — approval gate.** ADR-0004 implemented: `Approval` (plan hash + approver + timestamp), `grant_approval`/`verify_approval`, and `execute_remediation` — the only mutation entry point — which re-computes the payload hash and aborts on mismatch before any client call. Non-mutating actions execute nothing. M2 evil-payload test added: investigation modules (`graph/`, `mcp/`, `llm/`, `evals/`) have no import path to the gate; injected text in a tampered fixture stays inert in evidence excerpts. Executors, `draft_remediation` policy, and verify/rollback remain for W5 slice 2. |
| 0.10 | 2026-12-24 | **W5 slice 2 — policy + executor.** `remediation/draft.py` maps report category to one catalog action (matching the exam's `acceptable_actions`), fills typed args, sets verify to the alert SLI (300s) and rollback where `ROLLBACK_REQUIRED` demands it; missing facts fail loudly. `remediation/executor.py` implements `KubectlMutationClient` with exact argv per action, typed arg re-validation, injectable runner and loud `MutationFailed`. Verify/rollback loop (R11) and harness action grading remain. |
| 0.11 | 2026-12-24 | **W5 slice 3 — verify/rollback loop (R11).** `remediation/verify.py`: `execute_and_verify` runs the approved plan through the gate, re-reads the verify SLI over the full window (t=0..duration, default 300s / 15s steps), RECOVERED when final sample ≤ threshold, ROLLED_BACK using the frozen plan's `RollbackSpec` otherwise, ESCALATED when no rollback exists (restart_pods) — never silent. Wiring into the run loop and grading action choices in the harness remain. |
| 0.12 | 2026-12-24 | **W5 slice 4 — graph wiring + action grading.** New `draft_remediation` graph node after `synthesise_rca`; graph state carries `plan`; `PlanFacts` revisions come from `rollout_history` and missing facts (e.g. F3's memory_limit is not in the snapshot) produce an explicit escalate plan naming the missing fact. Harness `grade_action` fails missing plans, unacceptable actions, forbidden chosen actions and forbidden/unaccepted executed actions; all 8 fixtures pass end-to-end. Live approval interrupt + UI and real execution wiring remain. |
| 0.13 | 2026-12-24 | **W5 slice 5 — approval workflow + Prometheus SLI reader.** `remediation/workflow.py`: `request_approval` renders the human view (hash/action/args/risk/blast radius/verify/rollback); `approve_and_execute` records the approved hash and runs gate → execute → verify, aborting before any client/SLI read on mismatch. `remediation/sli.py`: `PrometheusSliReader` reads the instant query; empty/malformed/transport/non-finite results raise `SliReadError` instead of passing as zero. W6 approval UI and end-to-end demo remain. |
| 0.14 | 2026-12-24 | **W6 slice 1 — pipeline + approval CLI.** `sherlog.pipeline.investigate` is the shared CLI/UI seam (fixture → cited report + catalog plan + approval request). `python -m sherlog.run <fixture>` renders the frozen payload and executes nothing without `--approve <hash>` matching the plan hash; with the hash it runs `approve_and_execute` against `KubectlMutationClient` and `PrometheusSliReader`, failing loudly without a model backend or on a bad hash. `make demo ID=f1` wraps it. Streamlit approval UI and the eval report remain. |
| 0.15 | 2026-12-25 | **W6 slice 2 — Streamlit approval screen.** `ui/approval_app.py`: pick a fixture, investigate read-only, render RCA + plan + frozen payload hash, type the hash to approve and run `approve_and_execute`; loud error without a model backend. `streamlit>=1.69` added via `uv add`; ruff/mypy cover `ui/`; `make ui` wraps it. AppTest covers picker, no-backend error, exact payload hash rendering and wrong-hash refusal. httpx promoted to runtime deps for `sli.py`. Eval report + demo script remain. |
| 0.16 | 2026-12-27 | **W6 closeout — eval report, README, 3-minute demo.** `docs/eval-report.md` publishes the honest M1–M6 table (M1/M3/M4 pending a model key; M2=0; M5=0; M6 8/8 replay 11/0), rubric version `adr-0003/v1` scores, the fixture table and six documented failure cases. README updated with final status rows, documents links, Try-it commands and a mermaid architecture diagram; `docs/demo.md` scripts the 3-minute walkthrough. Remaining: real-model baseline (needs `SHERLOG_MODEL_*`) and a live-model CI eval workflow. |
| 0.17 | 2026-12-28 | **M3 timing split + backlog.** The harness now reports model time and wall clock separately per case and as p95; the M3 gate fails on p95 *model* time only — a free-tier rate-limit wait stretches the wall clock without the system being slow (design §4 M3). `HttpBackend` accumulates `model_ms` per call, counted even when the call raises. `docs/backlog.md` records the feature candidates with their triggers (K6), so new ideas do not jump the sprint. |

