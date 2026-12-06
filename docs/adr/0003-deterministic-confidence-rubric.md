# ADR-0003 — Confidence comes from a deterministic rubric, not from the model

**Status:** Accepted · **Date:** 2026-12-05

## Context

The run loop needs a number that decides whether to write an RCA or to abstain, and the report
needs a confidence the reader can act on. There are two candidate sources for it: ask the model,
or compute it.

An LLM asked *"how confident are you?"* returns a plausible-looking number that is **uncorrelated
with evidence quality** — it is a language model, not a calibrated estimator. It will happily
report 0.85 for a hypothesis supported by a single log line, and 0.6 for one supported by four
independent sources, because the number is generated text, not a measurement.

Two further constraints make self-report untenable: the score must be **reproducible** in replay
(M6), and it must be **explainable** to a human who is deciding whether to approve a rollback.

## Decision

Confidence is **computed by a rubric** over the evidence set, never asserted by the model:

| Signal | Weight |
|---|---|
| Evidence from ≥ 3 independent sources (logs ∧ metrics ∧ k8s ∧ git) | +0.35 |
| Fault onset aligns with the hypothesis mechanism (± 90 s) | +0.25 |
| Falsification test passed (the prediction held) | +0.20 |
| Competing hypothesis ruled out with positive evidence | +0.10 |
| Temporal coincidence only (single source) | −0.15 |
| Contradicting evidence left unaddressed | −0.30 |

Routing: ≥ 0.75 → synthesise RCA; < 0.40 after full budget → abstain. **Weights and thresholds are
configuration, not constants**, because W4's eval is what actually decides them.

The structural half of this decision already exists in code: `HypothesisDraft` — the object the
model is allowed to emit — **has no `confidence` field**, so the model cannot set it even if it
tries. `Hypothesis.confidence` is only ever written by the scorer.

## Alternatives considered

| Alternative | Why rejected |
|---|---|
| **LLM self-report (0–1)** | Uncalibrated, unreproducible under replay, and unexplainable — "why 0.85?" has no answer. |
| **LLM self-report with a calibration prompt** | Shifts the problem: we would be tuning a prompt to fake a measurement we can compute directly. |
| **Logprob-based confidence** | Genuinely tempting, but logprobs measure token uncertainty, not evidence sufficiency. A fluent wrong answer has high confidence. |
| **No score, just a boolean verdict** | We need a knob to stop the loop early, and the report needs to communicate *how sure*. A boolean throws information away. |

## Consequences

**Good:** deterministic and testable (same evidence → same score, snapshot-tested); every point is
attributable to a named signal, so the report can show *why* the number is what it is; the model
cannot inflate it.

**Bad:** the weights are a guess until W4 measures them, and **tuning them on the eval set is
exactly the self-deception this project is designed to avoid** — hence the two held-out cases and
the requirement to publish the tuning history.

**Neutral:** the rubric becomes a tunable knob, which means the eval report must state the rubric
version alongside the accuracy number.

## Revisit if

- a calibrated, per-evidence estimator appears (e.g. entailment scoring of each claim against its
  evidence) and survives the 8-case eval, or
- the rubric's ceiling is hit — cases where confidence is high but the diagnosis is wrong would
  indicate a missing signal, not bad weights.
