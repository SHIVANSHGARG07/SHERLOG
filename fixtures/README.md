# Fixtures — the recorded test corpus

One directory per incident. **Commit them**: these are the inputs W4's eval runs on, and the
reason the whole suite can run offline with no network, no cluster and no model spend.

```
fixtures/<incident_id>/
    bundle.json     # { meta, incident, calls[] }
```

`meta.case_id` links the recording to a case in [`evals/cases.yaml`](../evals/cases.yaml), so a
fixture with no case is an orphan and a case with no fixture cannot be graded.

The format is enforced by [`src/sherlog/fixtures.py`](../src/sherlog/fixtures.py); `f1-demo` here
is a hand-written example, not a real recording — it exists so the format is exercised by a test.

Re-record, don't hand-edit, once W2 lands `make record`. A fixture recorded under an older
`contract_version` must be re-recorded rather than reinterpreted: a green eval against a stale
fixture would mean two different systems are being compared.
