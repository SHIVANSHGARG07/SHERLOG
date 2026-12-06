# ADR-0001 — LangGraph for the run loop, not a plain Python loop

**Status:** Accepted · **Date:** 2026-12-05

## Context

One incident run is a state machine: `ingest → collect_signals → generate_hypotheses →
plan_tests → execute_tools → evaluate → (loop or) synthesise_rca → draft_remediation →
approval → execute → verify → report`. Three properties are non-negotiable:

1. **Parallel fan-out and join** — signals are collected from four sources at once and must
   merge without lost writes.
2. **A human pauses the run** — approval can take an hour; the run must resume from exactly
   where it stopped, not re-run the investigation.
3. **Replay must be reproducible** — W4's eval depends on the same state transitions producing
   the same verdicts offline.

## Decision

Use **LangGraph** with a **Postgres checkpointer** as the run-time engine. Parallel branches
join through explicit **reducers** (`merge_evidence`, `merge_hypotheses`, `append` for audit).

## Alternatives considered

| Alternative | Why rejected |
|---|---|
| **Plain `async def` loop** | Parallel fan-out is easy, but resume-after-approval means serialising the whole run by hand, and every retry re-executes tool calls. We would be rebuilding a checkpointer. |
| **Temporal / Prefect** | Durable execution is excellent, but it is infrastructure built for minutes-to-days workflows with side effects. Our unit of work is 90 seconds and our side effects are exactly one, already gated. Wrong tool by two orders of magnitude. |
| **CrewAI / AutoGen** | Multi-agent abstractions we do not need. One agent, one loop, explicit nodes. Abstractions that hide the state make the eval harder to reason about. |

## Consequences

**Good:** approval/resume is free and correct; parallel collection has one merge point; the graph
is inspectable as a diagram for the README.

**Bad:** a new dependency in the critical path; LangGraph's own abstractions leak into debugging,
so Langfuse is not optional; **reducers are a footgun** — a missing reducer silently loses writes
on join, which is why each one has a test.

**Neutral:** replay determinism is *not* provided by LangGraph. We enforce it ourselves by
recording tool responses (fixtures), so the graph re-executes against identical inputs.

## Revisit if

- the graph exceeds ~12 nodes and stops being readable at a glance, or
- LangGraph's checkpoint format prevents replaying a run from a different version of the graph
  (which would break M6), or
- the approval step turns out to be synchronous in practice (nobody pauses), in which case a
  plain loop with a smaller checkpointer is honest.
