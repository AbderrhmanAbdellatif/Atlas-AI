# QA Handoff — Atlas AI Phase 1 (remediation round 6)

This document is the contract for the independent review: what is handed
over, what it claims, how to verify each claim, and — just as explicitly —
what it does **not** claim.

---

## 1. Scope

| Field | Value |
|---|---|
| Milestone | Phase 1 — Foundation (v0.1.0) |
| Round 1 | `bce7e5b` — FAIL, 10 defects (QA-001…QA-010) |
| Round 2 | `da4533d` — FAIL, 4 defects (F-01…F-04) |
| Round 3 | `e87d760` — FAIL, 1 defect (R-01), 6 cases |
| Round 4 | `485ff25` — FAIL, 2 defects (RF-01, RF-02), 5 cases |
| Round 5 | `9e3165d` — FAIL, 1 defect (AC-01), 3 cases + CI startup_failure |
| This submission | branch `fix/phase1-qa-remediation`, SHA in §7 |
| Purpose | Fix AC-01; diagnose the Actions startup failure with evidence |
| Out of scope | Phases 2–6, live trading (permanently) |

## 2. AC-01 — root cause and fix

### Root cause: processor **ordering**, not the policy

Round 4 established the binary policy: bytes are reduced to
`<bytes len=N>` and never decoded, because a bare credential in a byte
string has no key name, no URL and no structure, so no sanitizer downstream
could recognise it.

`structlog.processors.UnicodeDecoder()` sat in `shared_processors`. Those run
**before** `tail_processors`, where the type policy lives. So for a value
sitting directly in the event dict the sequence was:

```
UnicodeDecoder        bytes -> str      <-- the policy is now blind
...
to_safe_json_value    str -> str        <-- sees a string, applies nothing
JSONRenderer          emits the string
```

The two processors are in direct contradiction: one exists to decode bytes
into text, the policy exists never to render byte content. Nested bytes
happened to be safe only because `UnicodeDecoder` does not recurse into
dictionaries — so the round-4 tests passed while the top-level case leaked.
The defect was the order, and the pair of processors coexisting at all.

### Fix

1. **`UnicodeDecoder` is removed.** Its purpose contradicts the policy.
2. **`enforce_binary_policy` is installed as the first value-touching
   processor**, in `shared_processors`, so it applies to structlog events and
   to stdlib records (via `foreign_pre_chain`) alike, before any stage can
   decode or stringify.
3. **`normalize_binary`** (new, in `app/redaction.py`) is deliberately
   narrower than `to_safe_json_value`: it touches bytes-like values only,
   preserves container types, and leaves unknown objects alone. It has to be,
   because it runs while the event still holds live objects — an `exc_info`
   triple that `format_exc_info` consumes later, and structlog's own
   bookkeeping keys. Those keys are skipped explicitly.

The resulting order is: binary policy → context/level/timestamp →
`format_exc_info` → message scrub → redaction → final JSON-type
normalisation → renderer.

## 3. Files modified

| File | Change |
|---|---|
| `app/redaction.py` | `normalize_binary` — narrow, order-independent binary normaliser |
| `app/observability.py` | `enforce_binary_policy` as the first value-touching processor; `UnicodeDecoder` removed |
| `tests/unit/test_serialization_safety.py` | +14 tests, including the ordering invariant |
| `scripts/diagnose_actions.py` | **New.** Read-only GitHub Actions diagnostic (§5) |
| `docs/QA_HANDOFF.md` | This document |

No existing test was weakened, deleted or skipped; the reviewer's files are
byte-identical (`git status --porcelain reports/` is empty for them).

## 4. Results — actual output

Environment: Windows-10-10.0.26200-SP0, Python 3.11.9, existing `.venv`.
Evidence: `reports/evidence/acceptance2/` (`.log`, `.xml`, `.exit` each).

| Suite | Result | exit |
|---|---|---:|
| Project suite | **310 passed, 15 skipped** | 0 |
| Independent QA, rounds 1–4 (15+7+8+22, unmodified) | **52 passed** | 0 |
| **Round-5 logging contract (unmodified)** | **12 passed** (was 9 passed / 3 failed) | 0 |
| Live HTTP/TCP (copy, unmodified content) | **5 passed** | 0 |
| PostgreSQL integration | **0 passed, 15 skipped — BLOCKED** | 0 |
| `ruff check .` | All checks passed! | 0 |
| `pip check` | No broken requirements found. | 0 |

**Counts: PASS 379, FAIL 0, BLOCKED 15** (the PostgreSQL cases), plus 2
blocked Docker gates and 1 blocked CI gate. Line coverage of `app/`: 92%.

The three named cases — `event-binary`, `field-binary`,
`stdlib-extra-binary` — pass, asserted on the emitted JSON line, not on the
sanitizer's return value. New regression tests additionally pin:

- top-level bytes through all three channels, asserting `<bytes len=N>`
  appears and the emitted line still parses as JSON;
- `UnicodeDecoder` is absent from the configured chain;
- the **ordering invariant** — every processor preceding the binary policy
  must be value-neutral (only a level filter qualifies), so re-introducing a
  decoding stage ahead of it fails the suite;
- `exc_info` survives the policy, and the traceback is still logged;
- `normalize_binary` preserves container types and leaves objects alone.

No test-specific pattern was added. The fix is ordering plus the removal of
a contradictory processor.

## 5. GitHub Actions — diagnosis

**Run:** <https://github.com/AbderrhmanAbdellatif/Atlas-AI/actions/runs/35492602927>
**Status:** `startup_failure`, zero jobs.
**Cause: NOT DETERMINED. Reported as BLOCKED, with the missing access named
below rather than a guess.**

### What was established locally, with evidence

| Check | Result |
|---|---|
| `.github/workflows/ci.yml` present at the pushed commit `9e3165d` | **yes** — `git ls-tree -r 9e3165d` lists it |
| Branch matches the trigger | **yes** — `fix/phase1-qa-remediation` matches `on.push.branches: fix/**` |
| YAML parses; no tabs in indentation; no BOM; no duplicate keys | **clean** |
| Every job has `runs-on` and a `steps` list | **yes** (`tests`, `postgres`, `docker`) |
| Every step has exactly one of `uses`/`run`; every action version-pinned | **yes** — `actions/checkout@v4`, `actions/setup-python@v5`, `actions/upload-artifact@v4` |
| Expression contexts all valid; `needs` all resolvable | **yes** |
| Secrets referenced | **none** |
| Repository readable anonymously | **no** — `api.github.com/repos/…` returns **404** while the owner returns 200, i.e. the repository is private |
| Run readable anonymously | **no** — **404** on both the API and the HTML page |
| `gh` CLI available | **no** |

So the workflow file is not the cause as far as any local check can
establish, and the run's own reason is unreadable without credentials.

### One verified, separate finding

`.github/workflows/ci.yml` does **not** exist on the default branch:
`git ls-tree -r origin/main` shows no `.github/` at all, because `main` is
still at `bce7e5b`. Consequence: the **“Run workflow” button does not
appear**, since `workflow_dispatch` is offered only from the default branch.
That does not explain a `startup_failure` on a `push` run, and it is not
presented as the cause — but it does mean manual dispatch is unavailable
until the workflow reaches `main`.

### Exactly what is missing

A GitHub token that can read this private repository, with **Actions: read**
and **Metadata: read** (plus **Administration: read** for the
Actions-permissions check). With it, `scripts/diagnose_actions.py`
distinguishes the remaining candidates in one pass:

```powershell
$env:GITHUB_TOKEN = "<token>"
.venv/Scripts/python.exe scripts/diagnose_actions.py 35492602927
```

It is read-only — every call is a GET — and it reports:

| Candidate cause | How the script settles it |
|---|---|
| Actions disabled for the repository | `GET /actions/permissions` → `enabled: false` |
| An allowed-actions allow-list blocking `actions/*` | `allowed_actions: selected` + the selected list |
| The workflow disabled in the UI | `GET /actions/workflows` → `state: disabled_manually` |
| Included Actions minutes exhausted (private repo) | `GET /users/…/settings/billing/actions` → used ≥ included |
| GitHub's own stated reason | the run's `conclusion`, its jobs list, and the check-run **annotations**, which is where the startup reason is written |

I did not extract the credential stored in Windows Credential Manager for
`git push`. Using a saved credential to authenticate an unrelated API call
is not something to do unasked, so the token stays with you and the script
is the handoff.

## 6. Infrastructure — BLOCKED

`reports/evidence/acceptance2/infrastructure-availability.json`:

| Requirement | Status |
|---|---|
| `docker`, `docker-compose`, `podman` | **not on PATH** |
| WSL distributions | **none installed** |
| `psql`, `pg_ctl` | **not on PATH** |
| `gh`, `act` | **not on PATH** |
| Network to `api.github.com` | reachable (HTTP 200) |
| This repository, anonymously | **404 — private** |

Therefore **not executed and not claimed**, for the sixth round running:
PostgreSQL 16 integration (15 tests, all skipped), Docker image build,
Compose startup, migrations inside the container, container health checks,
and restart/persistence.

To close them, one of:

1. **Install Docker Desktop** locally — closes every gate on this machine.
2. **Get CI running** — diagnose with §5, then push this branch; the
   `fix/**` trigger starts the run, and the `postgres` job fails rather than
   passes if the integration tests merely skip.

## 7. Commit

| Field | Value |
|---|---|
| Branch | `fix/phase1-qa-remediation` (**not merged**) |
| Parent | `9e3165d8fdb14944bc03f250a6ad183c5ff4e9e4` |
| Review SHA | `git log -1 --format=%H` on this branch; stated in the accompanying reply |

## 8. Remaining limitations

1. **CI: never run.** `startup_failure` undiagnosed pending token access
   (§5). The workflow remains an untested artefact.
2. **`workflow_dispatch` unavailable** until the workflow reaches `main`.
3. **Docker: never executed.**
4. **PostgreSQL: never connected to.** JSONB, `timestamptz`, server-side
   CHECK, pool recovery and transaction isolation unproven on the real engine.
5. **Free-text credential detection is heuristic and incomplete.** A bare
   secret with no key name, URL or parseable structure passes. The defence is
   `app/errors.py`: not putting credentials into messages.
6. **Binary content is never logged** — `<bytes len=N>` only. A real loss of
   debugging information for upstream response bodies, accepted deliberately.
7. **Suppression loses diagnostics.** Text tripping the gate is replaced
   wholesale; `error_code`, `error_type` and `request_id` remain.
8. **Python 3.12 / Linux: not executed locally.**
9. **Lock file has no hashes**; the base image is not digest-pinned.
10. **`/info` is unauthenticated.** Loopback by default, no secrets in the
    payload.
11. **No CVE scan.**
12. **Readiness proves connectivity, not schema version.**
13. **The audit table is append-only by convention**, not by grants.
14. **The allow-list test is an `ast` scan**, so a dynamically constructed
    log call would escape it.

## 9. Evidence layout

| Path | Contents | Modified this round? |
|---|---|---|
| `reports/QA_REPORT*.md` / `.json` | Reviews, rounds 1–5 | No |
| `reports/qa_tests/`, `evidence/final/`, `evidence/release/`, `evidence/release_final/`, `evidence/acceptance/` | Reviewer tests and evidence | No |
| `reports/evidence/remediation/`, `final2/`, `release2/`, `release_final2/` | Earlier fix rounds | No |
| `reports/evidence/acceptance2/` | **This round's evidence** | New |

`test_live_http.py` writes its logs beside itself, so a copy was run from
this round's evidence directory, leaving the reviewer's copies untouched.

**Not merged.** Independent verification comes first.
