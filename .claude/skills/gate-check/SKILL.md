---
name: gate-check
description: Use before any commit or push in this repo. Runs the local gate — ruff, mypy --strict, pytest — explains the common failures, lists the extra check required per touched area (replay, w1 gate, eval), and the attribution rules for the commit.
---

# Gate check (before every commit)

```bash
make check        # ruff + mypy --strict + pytest — the one gate CI runs
```

A step is done when a command proves it. If `make check` is not green, do not commit.

## When a check fails

| Failure | Fix |
|---|---|
| `ruff` E501 / formatting | wrap the line, or `uv run ruff format <file>` on the file you touched only |
| `ruff` ARG002 on a protocol method | declare the protocol params positional-only (`/`) and prefix the unused impl params with `_` |
| `mypy --strict` | add the annotation; do not hide a real mismatch with `# type: ignore` |
| pytest | fix the cause — never widen a timeout or add a retry to make it pass |

## Extra checks by area touched

| Touched | Run |
|---|---|
| `src/sherlog/mcp/**`, `tests/test_replay.py` | `make replay ID=f1` — 11 calls, 0 mismatches |
| `platform/`, `apps/`, `tests/test_w1_gate.py` | `make gate-w1` — needs `make up`; 7 assertions |
| `evals/`, `src/sherlog/evals/**` | `make eval` needs `SHERLOG_MODEL_*`; without a key it must fail loudly |
| `docs/design.md` §8.2 names | update the contract table and its tests in the same change |

## Commit

- Small, one logical change; conventional subject; the body explains why, not the diff.
- Attribution per `CLAUDE.md`: the `Co-Authored-By` trailer when an agent wrote it and a human
  reviewed it; `--author` only when the agent authored the commit.
- Push, then confirm CI (`check` + `secret-scan`) is green.
