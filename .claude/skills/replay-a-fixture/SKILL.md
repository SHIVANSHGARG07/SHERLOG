---
name: replay-a-fixture
description: Use when replaying, inspecting or changing a recorded incident fixture. Explains make replay, make demo, the approval hash, and the rule that fixtures are re-recorded rather than hand-edited.
---

# Replay a recorded incident

Fixtures are the test corpus: `fixtures/<id>/bundle.json` is meta + incident + every recorded
tool call (format frozen in `src/sherlog/fixtures.py`). Replay never reaches a backend — a
missing call raises `MissingRecording` instead of going live (M6).

## Steps

```bash
make replay ID=f1                  # every recorded call replays and matches: 11 calls, 0 mismatches
make demo ID=f1                    # graph on the fixture: cited RCA + frozen approval payload
make demo ID=f1 --approve <hash>   # only after reading the payload; it executes nothing without it
```

- The approval hash covers `{action, args}` only (`RemediationPlan.payload_hash`). Editing the
  draft after approval invalidates it — that is the point (ADR-0004).
- `make ui` opens the Streamlit screen (needs `SHERLOG_MODEL_*`); it renders the same hash.
- Abstain is a valid outcome: D5's report names the next checks, not a cause.

## Rules

- Never hand-edit `bundle.json` to make something pass. Re-record instead.
- A fixture from an older `contract_version` is re-recorded, not reinterpreted.
- `cached=True` is only legal on a repeated `(tool, args)` pair — it proves the gateway deduped.
- Replay enforces the same 25-call budget as a live run (M9).
