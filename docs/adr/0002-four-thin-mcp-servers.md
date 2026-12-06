# ADR-0002 — Four thin MCP servers, not one, and not direct clients

**Status:** Accepted · **Date:** 2026-12-05

## Context

The agent needs four kinds of telemetry: logs (Loki), metrics (Prometheus), cluster state
(kubectl), and history (git). Two questions have to be answered before W2:

1. **How does the model reach them?** Raw clients, LangChain tools, or MCP servers?
2. **How many MCP servers?** One per data source, or one aggregating server?

The constraint that decides this is not elegance — it is **least privilege**. The investigation
phase must be *structurally* unable to mutate anything (M2 = 0 unsafe executions). A capability
boundary you can point at beats a promise in a prompt.

## Decision

**Four MCP servers** — `logs`, `metrics`, `k8s`, `git` — each exposing a small, parameterised,
side-effect-declared tool set. All investigation tools are **read-only**, and the investigation
client is constructed with **read-only credentials**. Mutating operations are not tools at all in
that client's view; they live in `execute_remediation` behind a separate client and a separate
credential, instantiated only after approval.

## Alternatives considered

| Alternative | Why rejected |
|---|---|
| **One mega-server** | Simplest to run, but a single process holding kube credentials that can `rollout undo` puts the mutation capability one bad argument away from the investigation path. The blast radius of a bug becomes the whole cluster. |
| **Direct clients inside the agent** (import `kubernetes`, call Prometheus HTTP) | Faster to write, but then "which capabilities exist" is defined by whoever imports what. There is no reviewable surface, and no way to run the same tooling outside the agent. |
| **LangChain tools only** | Ties the capability layer to the agent framework. The tools then cannot be used from Claude Desktop, which is a stated goal — the servers should be useful without us. |

## Consequences

**Good:** the read/mutate split is visible in the repo layout and in the credentials, not just in
code review; each server is testable in isolation; the same servers are reusable outside the agent.

**Bad:** four processes to start (compose/kind handles it); shared envelope and truncation code
lives in `sherlog/mcp/common` and can drift if not exercised; the model sees four tool namespaces
instead of one, which costs a little prompt budget.

**Neutral:** every tool returns the same bounded `ToolResult` envelope, so the model cannot tell
which backend it is talking to — that uniformity is what makes the servers swappable.

## Revisit if

- operating four servers becomes the dominant cost of running the demo (then: one server with
  namespaced tools, keeping the credential split), or
- a sixth data source appears that shares a credential with an existing one.
