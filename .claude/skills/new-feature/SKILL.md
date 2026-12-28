---
name: new-feature
description: Use before adding or changing any feature in this repo. Enforces the order — read the contract, survey existing related code, tests and docs first, write the design note (or a backlog row), pick a version-checked API, slice the work into small non-breaking pieces each with a proving command, write offline tests, run the local gates, commit in small parts with attribution, and verify CI.
---

# New feature workflow (Sherlog)

Order matters. A feature that starts with code gets retro-fitted into the contracts
afterwards, and this repo treats its contracts as frozen. Every step below exists because
skipping it has already cost a debugging session (K1 cgroup v1, MCP SDK 2.x rename).

## 0. Read the contract before touching anything

1. `CLAUDE.md` — the gate, the frozen files, the attribution rule.
2. `docs/design.md` — §5 scope, §6 R1–R12, §7 locked decisions, §8.2 telemetry contract.
3. `docs/adr/` index — a decision already made is not relitigated in a PR.
4. `docs/backlog.md` — if the idea is there, its trigger says whether it may proceed.

## 1. Survey what already exists — always before designing

The feature is usually an extension of something that exists. Find it first:

```bash
rg -n "<concept>" src/ tests/ docs/ fixtures/   # who already mentions it
rg -n "^(def|class) " src/sherlog/              # where the seams are
make help                                       # which commands already exist
ls fixtures/ evals/                             # what the exam already covers
```

Answer these in writing before coding:

- Which existing module does this extend? If "none", say why a new file is justified
  (design §8.1 layout).
- Which tests already cover the area, and what exactly do they pin?
- Does it touch a frozen contract — `src/sherlog/schemas.py`, `evals/cases.yaml`,
  `fixtures/`, design §8.2 names — or a locked decision (§7)? If yes, write an ADR **before**
  the code.
- Does it contradict §5 "explicitly not in v1"? If yes, it is a `docs/backlog.md` row with a
  trigger, not a sprint item.

## 2. Research before choosing an API

Check the installed version first, then the docs for *that* version; the web shows the latest
major, the lockfile shows what you actually have. Already paid for: MCP SDK 2.x renamed
`FastMCP` to `MCPServer` (`mcp.server.mcpserver`).

```bash
uv run python -c "import <lib>; print(getattr(<lib>, '__version__', '?'))"
uv add <lib>          # only via uv; never hand-edit pyproject.toml or uv.lock
```

Record the version-specific finding in the design note so the next agent does not re-learn it.

## 3. Write the design note — short, before code

Put it where this repo keeps decisions:

- behaviour change → a changelog row in `docs/design.md` (§13) and a section if it needs one;
- contested or locked choice → `docs/adr/00NN-slug.md` (Context → Decision → Alternatives →
  Consequences → Revisit if) plus a row in `docs/adr/README.md`;
- not now → a row in `docs/backlog.md` with the trigger that would earn it a slot.

The note answers, a few lines each:

1. **Problem** — what fails today, with the evidence (test, gate, eval number).
2. **Scope check** — why §5/§7 do not forbid it.
3. **Contract impact** — schemas / fixtures / evals / §8.2 names touched, or "none".
4. **Actions** — the closed list of files and commands to change.
5. **Unit tests** — every behaviour to pin, including the failure case.
6. **Gate** — the single command that proves the slice (a test beats a demo).
7. **Revisit if** — the condition that reopens the decision.

## 4. Slice it small and non-breaking

- One slice = one proving command + one commit. Pushable on its own.
- Prefer additive changes. If a signature must change, update every caller in the same slice.
- Never leave `main` red: run the gate before each commit.
- If step 1 said this needs an ADR, the ADR lands **before** the code, in its own commit.

## 5. Tests

- Pure logic first: functions that take a gateway/backend/config so tests inject a fake.
- Offline by default — `make check` must never need a cluster, a network or a model key.
- Assert the failure path too: missing fixture raises, budget exceeded raises, bad input raises.
- A skip is a silent pass. Deselect with a marker (`w1`) and give it its own target instead.
- One test per claim in the design note, plus the one that proves the guard rail (M2, M5).

## 6. Verify locally

```bash
make check            # ruff + mypy --strict + pytest — the gate, always
make replay ID=f1     # if fixtures or replay changed: 11 calls, 0 mismatches
make gate-w1          # only if cluster paths changed (needs `make up`)
```

If something fails, fix it — do not widen a timeout or add a retry to make it pass.

## 7. Commit and push in small parts

- One logical change per commit; conventional subject (`feat(w2): …`, `fix(w1-gate): …`).
- Body explains **why** (the decision), not the diff.
- Attribution follows `CLAUDE.md` → Attribution: `Co-Authored-By: Claude
  <81847+claude@users.noreply.github.com>` when the agent wrote it and a human reviewed it;
  `--author="Claude <81847+claude@users.noreply.github.com>"` only when the agent authored the
  commit.
- Push, then confirm CI (`check` + `secret-scan`) is green before moving on.

## 8. Close out the docs

- `docs/design.md` changelog row — the change is not real until the design says so.
- `README.md` status table if a phase moved; `docs/eval-report.md` if a metric moved.
- If code and design disagree at the end, fix the drift — do not leave it sitting.

## Guard rails (do not do)

- Do not edit a frozen contract without an ADR.
- Do not bypass `make check` (`--no-verify`, skipping tests, loosening an assertion).
- Do not refactor unrelated code in the same commit.
- Do not add files, docs or abstractions nobody asked for.
- When a fault disappears without explanation, find the cause before proceeding.
