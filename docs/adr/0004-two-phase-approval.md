# ADR-0004 — Two-phase approval on a frozen payload

**Status:** Accepted · **Date:** 2026-12-05

## Context

The agent proposes a mutation and a human approves it. The obvious implementation — show the plan,
get a "yes", then execute — has a well-known hole:

> The human approves *plan A*. The agent executes *plan B*, which is very slightly different
> (another revision, one more replica, a different namespace), and every log line still says
> "approved".

This is not hypothetical. Any step between approval and execution that can re-generate or
"improve" the plan re-opens the gap: a retry, a re-validation, a model call that reformats the
arguments. The dangerous part is not the intent, it is the **distance between what was read and
what was run**.

An approval also has to survive an audit question months later: *who approved exactly what, and
when?* Prose approvals cannot answer that.

## Decision

Approval is a **two-phase commit on a frozen payload**:

1. `draft_remediation` produces the plan; its **hash is `sha256(canonical_json(action, args))`**.
2. The UI shows the plan **together with that hash**, the blast radius, and the exact verify query.
3. The approval records the hash it was granted for, plus approver identity and timestamp.
4. `execute_remediation` **re-computes the hash and aborts on mismatch** before touching anything.
5. Any edit creates a **new draft with a new hash** and requires a fresh approval.

The hash covers `action` and `args` only. Everything else in the plan (`expected_effect`,
`blast_radius`, `verify`) is context for the human — the mutation is fully described by action plus
arguments, and hashing prose would invalidate approvals on a wording change.

Risk is **not** an input to this: `risk` is derived from the action by the policy table
(`ACTION_RISK`), so an agent cannot mark a config patch as low risk to slip it past review.

## Alternatives considered

| Alternative | Why rejected |
|---|---|
| **Single-phase: approve then execute whatever the planner last produced** | The substitution hole above. This is the default in most agent demos. |
| **Approval by free-text description** | Not machine-checkable at execution time, so nothing prevents drift. |
| **Digital signature over the whole plan** | Stronger, but it moves the trust problem to key management and does not close a hole that a hash already closes. For a single-operator demo it is ceremony. |
| **No approval for low-risk actions (auto-execute)** | Explicitly out of scope for v1. One auto-executed restart on the wrong service is enough to lose the argument. |

## Consequences

**Good:** "the human approved what actually ran" becomes a checked invariant, not a hope; the audit
trail answers *who approved exactly what*; edits produce deliberate friction, which is correct for
a system whose failure mode is acting confidently on a wrong diagnosis.

**Bad:** the approval UI must render the hash and must not silently re-run the planner between
approval and execution; a plan that is correct but re-worded needs re-approval (we accept the
friction).

**Neutral:** `RollbackSpec` goes through the same typing and validation as the primary action, so a
rollback cannot be the weak link.

## Revisit if

- evidence shows edits are common and the re-approval loop is the bottleneck (then: allow
  parameter-level approval, still hash-checked), or
- we introduce execution retries — a retry after partial failure must re-assert the same hash.
