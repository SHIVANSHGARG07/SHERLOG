# Working in this repo — instructions for any coding agent

`docs/design.md` and `docs/adr/` are the authoritative sources. This file is the short version:
the rules that are easiest to break by accident, and the ones a reviewer would hold us to.

## The gate

- **`make check` must be green before any commit.** It runs `ruff`, `mypy --strict` and `pytest`.
- **`make gate-w1` is separate**: it needs a live kind cluster (`make up`) and proves the
  observability path end to end. It is *deselected* from `make check` on purpose — deselection is
  visible, a skip would be a silent pass.
- A step is done when a command proves it, not when a file exists.

## Skills

Step-by-step procedures live in `.claude/skills/`:

- `new-feature` — before adding or changing any feature: survey existing code and tests first,
  write the design note, slice it non-breaking, run the gates.
- `gate-check` — before any commit: what `make check` covers, the extra check per area, the
  attribution rules.
- `replay-a-fixture` — replaying or changing a recorded incident (`make replay`, `make demo`).

## Dependencies and tooling

- Python 3.12 through `uv`. Add dependencies with `uv add` / `uv add --dev`.
- Never hand-edit `pyproject.toml` or `uv.lock` to change versions.

## Frozen contracts — changing these is a decision, not a refactor

- `src/sherlog/schemas.py` — the data model. Every other layer speaks these types.
- `evals/cases.yaml` — the exam. Written before the agent existed, on purpose.
- `fixtures/` — the recorded test corpus; replay depends on its shape.
- `docs/design.md` §8.2 — the telemetry contract. Metric and label names are the app's public API.
- If code and design disagree, one of them is wrong. Fix the drift; do not let it sit.

## What the product is (so an edit doesn't quietly change it)

- Every claim cites an evidence ID. `Claim` and `TimelineEntry` cannot be constructed without one.
- Abstaining is a first-class terminal state, not a failure.
- Confidence comes from the rubric, never from the model: `HypothesisDraft` has no confidence field.
- Investigation is structurally read-only; mutation exists only behind the approval gate
  (ADR-0002, ADR-0004).

## Judgement expected from an agent

- Don't add files, docs or abstractions nobody asked for.
- Fail loudly: a check that silently passes is worse than a check that fails.
- Don't tune on the scoreboard — two eval cases are held out (D10).
- When a fault disappears without explanation, find the cause. Masking it with a retry or a wider
  timeout turns a real signal into noise.

## Attribution

Work produced with an AI agent says so, in the commit itself — `git log` is the audit trail, and a
claim about who wrote what should be checkable without asking:

```
Co-Authored-By: Claude <81847+claude@users.noreply.github.com>
```

The trailer is added when the agent wrote the code and a human reviewed it. A commit where the
human made the decision and the agent only typed does not need it; a commit the agent did not
touch must not carry it. That distinction is the point — an attribution that appears everywhere
means nothing.
