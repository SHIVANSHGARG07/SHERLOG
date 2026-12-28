# Backlog — ideas that are not in the v1 sprint

Design §9 K6: *a new idea goes to a backlog line, not into the sprint*. Each line below says
what it is, why it is not in v1, and **what would have to become true for it to earn a slot**.
The trigger is the point — a backlog without triggers is a wish list.

## Gaps in v1 that are not features

These are required by gates the design already wrote; they are not optional additions.

| # | Gap | Blocks | Trigger |
|---|---|---|---|
| G1 | **Real-model baseline** — `make eval-cold` against a free-tier model (D3) | M1, M3, M4 numbers in `docs/eval-report.md` | a key exists: `SHERLOG_MODEL_BASE_URL/API_KEY/NAME` |
| G2 | **Record model completions** — fixtures record tool calls, not model answers, so `make eval` cannot run offline | R12, M6 ("`make eval` with network disabled") | next available slice; needs an ADR because the fixture format is frozen |
| G3 | ~~M3 timing split~~ — done: harness reports model time and wall clock separately, gate on model time | — | closed |

## Features, ranked by what they would buy

| # | Idea | What it buys | Cost / risk | Verdict |
|---|---|---|---|---|
| B1 | **Second alert type** (`HighLatency` beside `HighErrorRate`) | proves the ingest path is not shaped around one alert | changes a frozen scope line (design §5.1); new alert rules + cases | after G1 |
| B2 | **Wider exam (20 cases)** | makes M1 statistically meaningful instead of 8 cases | D10 holds out 2 of 8 *on purpose*; widening before the baseline would be tuning on a new scoreboard | after G1 |
| B3 | **Local Ollama backend** | zero-key eval runs, D3's stated fallback | an 8B model on CPU must clear M1 unaided before it can be the published backend (D3) | after G1 |
| B4 | **Approval via Slack / email** | the approved hash arrives where an on-call engineer already is | cut ladder puts this behind the Streamlit UI, which exists | when there is a real on-call audience |
| B5 | **Trace-level (OTel spans) analysis** | N+1 and span-boundary faults that logs+metrics cannot separate | new data source, fifth MCP server, new fixture shape | only if a fault class proves it needs span data (§5) |
| B6 | **Multi-service support** | realistic topologies | multiplies the eval matrix before the loop is proven | after M1 ≥ 6/8 on one service (§5) |
| B7 | **Autonomous remediation** (no approval) | demo wow | removes the only defence against a confident wrong answer; §5 requires 100+ approved runs first | not planned |
| B8 | **Free-form chat UI** | "ask the agent anything" | breaks the citation contract and triples the eval surface (§5) | never |

## How to add a line here

1. One row: idea, what it buys, cost/risk, verdict, trigger.
2. If it contradicts design §5 or §7, name the section it reopens — a backlog entry that
   quietly overrides a locked decision is worse than no entry.
3. Nothing moves out of this file until its trigger is true **and** `design.md` is updated
   first. Code and design disagreeing is the drift this repo refuses to carry.
