# Architecture Decision Records

One file per decision. The format is Michael Nygard's: **Context → Decision → Alternatives →
Consequences → Revisit if**. An ADR is immutable once accepted: to change a decision, write a new
ADR and mark the old one `Superseded by ADR-00NN`. That way the history cannot quietly rewrite
itself.

## Index

| ADR | Decision | Status |
|---|---|---|
| [0001](0001-langgraph-for-the-run-loop.md) | LangGraph for the run loop, not a plain Python loop | Accepted |
| [0002](0002-four-thin-mcp-servers.md) | Four thin MCP servers, not one, and not direct clients | Accepted |
| [0003](0003-deterministic-confidence-rubric.md) | Confidence from a deterministic rubric, not from the model | Accepted |
| [0004](0004-two-phase-approval.md) | Two-phase approval on a frozen payload | Accepted |

## Where the other W0 documents live

The pre-W0 plan called for separate `docs/hld.md` and `docs/lld.md`. They are **deliberately not
created**, to avoid three describing the same system and drifting apart:

| Question | Authoritative source |
|---|---|
| Why this product exists, what ships, how success is measured | `docs/design.md` §1–§7 |
| How the system is put together, and where each file goes | `docs/design.md` §8 |
| What the data looks like (graphs, evidence, actions, report) | `src/sherlog/schemas.py` — the frozen types *are* the low-level design |
| What "correct" means for the eval | `evals/cases.yaml` + `src/sherlog/evals/contract.py` |
| Why a contested choice was made | this directory |

Consequence: a reviewer has one place to look per question, and code changes that disagree with the
design show up as a doc bug rather than being absorbed by a stale HLD.

## Writing a new ADR

1. Next free number, `docs/adr/00NN-short-slug.md`.
2. Fill the five sections. Keep it to one page — if it does not fit, the decision is not clear yet.
3. Add the row to the index above.
4. Never edit an accepted ADR's Decision section; supersede it instead.
