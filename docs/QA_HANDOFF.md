# QA Handoff — Atlas AI Phase 1 (remediation round 5)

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
| Round 3 | `e87d760` — FAIL, 1 defect (R-01), 6 failing cases |
| Round 4 | `485ff25` — FAIL, 2 defects (RF-01, RF-02), 5 failing cases |
| This submission | branch `fix/phase1-qa-remediation`, SHA in §8 |
| Purpose | Fix RF-01 and RF-02 structurally; tighten the logging architecture |
| Out of scope | Phases 2–6, live trading (permanently) |

## 2. Root causes

### RF-01 — the detector shared the replacer's blind spot

`_HOST_AFTER_AT` matched `[A-Za-z0-9._\-\[\]]+(:\d+)?`. For `@[::1]:5432`
the colons *inside* the brackets are part of the address, so the pattern
matched nothing, no `@` was accepted as the userinfo boundary, and the
password stayed in the text.

The severity came from the second half: `contains_credential_marker` — the
gate that is supposed to suppress anything the replacer failed on — was
**built from the same regex**. A shared grammar means a shared blind spot,
so the gate waved the text through too. Both halves failed on the same
input, in all four channels.

### RF-02 — the serializer added text after the last sanitization stage

`redact_value` had no `bytes` branch, so bytes passed through untouched.
`UnicodeDecoder` only decodes top-level values, not ones nested inside a
dict. `JSONRenderer` then fell back on `repr` — *after* every sanitization
processor had run — and wrote `b'{"password": "..."}'` into the line.

The general fault: the pipeline sanitized values but never constrained
their **types**, leaving the serializer free to invent text no stage had
checked.

## 3. Architectural changes

### 3.1 An IPv6-correct parser, and a detector built differently (RF-01)

- `_HOST_AFTER_AT` now accepts a bracketed IPv6 literal
  (`\[[0-9A-Fa-f:.]+\]`) as well as a registered name or IPv4 address.
- `_SUSPECT_AUTHORITY` (`://([^\n]*?)@`) is the detector, and it
  **validates nothing about the host**. It asks only whether something with
  a `:` in it sits between a scheme and an `@`, and whether the part after
  the last `:` is anything other than the redaction marker. It over-triggers
  by design: over-triggering costs a suppressed field, under-triggering
  costs a secret.

The two are now independent by construction, which is the property RF-01
showed was missing. `test_the_detector_does_not_share_the_replacers_host_grammar`
pins it with a host shape (`!!not-a-host!!`) the replacer cannot parse.

### 3.2 Types are constrained before serialization (RF-02)

- `to_safe_json_value` converts any value into something a JSON serializer
  renders verbatim: scalars pass through, mappings and sequences recurse,
  and **anything else becomes `<TypeName>`**. An object's `repr` may contain
  a live DSN; its class name cannot.
- `normalize_for_serialization` is the **last** processor before the
  renderer, so nothing between it and serialization can reintroduce an
  unrenderable type.
- `JSONRenderer(default=...)` is a second guard that emits a type name, never
  a `repr`, if the first is ever bypassed.
- `redact_value` gained a `bytes`/`bytearray`/`memoryview` branch and now
  returns a JSON-safe type on every path.

**Bytes are described, never rendered.** `<bytes len=N>` — the content is
not decoded at all. This was a deliberate tightening after a regression test
written for this round caught a case the review did not include: a bare
credential in bytes (`SECRET.encode()`) carries no key name, no URL and no
structure, so decoding it would place it in the log where *no* sanitizer
could recognise it. A caller who needs body content decodes it and passes a
string, making that an auditable decision at the call site.

### 3.3 The allow-list is now enforced, not just described

`app/errors.py` documents `SAFE_DIAGNOSTIC_FIELDS` — the only field names
this project logs about a failure — together with what is explicitly never
logged: raw database URLs, configuration objects, auth headers, HTTP
bodies, and `str(exc)`.

`test_every_field_the_application_logs_is_on_the_allow_list` parses `app/`
with `ast` and fails if any `logger.*` call passes a keyword outside the
list. It already earned its place: it flagged four startup fields (`app`,
`version`, `environment`, `dry_run_only`), which were reviewed and added
explicitly rather than allowed by default.
`test_the_application_never_logs_a_raw_exception_message` guards the defect
that started this whole series.

### 3.4 Documented limitation

Stated in `app/errors.py` and repeated here because it matters more than any
of the above:

> Free-text credential detection is heuristic and cannot be complete. It
> recognises credentials by key name, by URL structure, or by a serialized
> document it can parse. A bare secret with none of those is
> indistinguishable from ordinary data and will pass.

The defence is not detection. It is `app/errors.py` — not putting
credentials into messages at all — with sanitization as defence in depth.

## 4. Files modified

| File | Change |
|---|---|
| `app/redaction.py` | IPv6-aware host grammar; `_SUSPECT_AUTHORITY` as an independent detector; `to_safe_json_value`; bytes reduced to `<bytes len=N>`; `redact_value` returns JSON-safe types on every path |
| `app/observability.py` | `normalize_for_serialization` as the final processor; `JSONRenderer(default=...)` guard; non-string events normalised before scrubbing |
| `app/errors.py` | `SAFE_DIAGNOSTIC_FIELDS`, `is_safe_diagnostic_field`, and the documented limitation |
| `tests/unit/test_serialization_safety.py` | **New.** 56 tests |
| `docs/QA_HANDOFF.md` | This document |

No existing test was weakened, deleted or skipped. The reviewer's files are
byte-identical — see §5.

## 5. Regression tests

`tests/unit/test_serialization_safety.py`:

| Area | Coverage |
|---|---|
| IPv6 DSNs | 6 DSN forms (`[::1]`, `[2001:db8::1]`, `[::ffff:127.0.0.1]`, zone-bearing, `redis://:pw@`, embedded in a sentence) × 4 channels = 24 cases, each asserting the rendered line is valid JSON |
| Detector independence | the gate flags every IPv6 DSN; a host the replacer cannot parse still trips it; an already-redacted line is *not* suppressed |
| Nested bytes | `bytes`, `bytearray`, `memoryview`, invalid UTF-8, empty, oversized — all reduced to `<bytes len=N>`; bytes nested three levels deep |
| Mixed types | one payload combining str, bytes, int, bool, None, list, tuple, set and a 3-level nested dict — asserted on the final line, including that harmless context (`BTC/USDT`, `42`, `true`, `null`) survives |
| Arbitrary objects | an object whose `repr` embeds a DSN renders as `<Connection>`; a `Settings` object is never serialized verbatim; an object whose `repr` *raises* does not break logging |
| Final output | every shape, every line parsed with `json.loads`; an empty log is explicitly rejected as a non-result |
| Allow-list | `ast` scan of `app/` for log fields and for `str(exc)` |

Reviewer file integrity:

```powershell
Get-FileHash reports/qa_tests/test_independent.py -Algorithm SHA256
# 93934131A3B8F534A869ADF6B46EA980A351561A626E67DC22856944D1710122
git status --porcelain reports/qa_tests reports/evidence/final reports/evidence/release reports/evidence/release_final reports/QA_REPORT_RELEASE_FINAL.md
# (no output = unchanged)
```

Note: `test_live_http.py` writes its log files next to itself, so this round
ran a **copy** from `reports/evidence/release_final2/`, leaving the
reviewer's copies untouched — the same approach the round-3 review used.

## 6. Results — actual output

Environment: Windows-10-10.0.26200-SP0, Python 3.11.9, existing `.venv`.
Evidence: `reports/evidence/release_final2/` (`.log`, `.xml`, `.exit` each).

| Suite | Result | exit |
|---|---|---:|
| Project suite | **296 passed, 15 skipped** | 0 |
| Round-1 QA tests (unmodified) | **15 passed** | 0 |
| Round-2 edge tests (unmodified) | **7 passed** | 0 |
| Round-3 release tests (unmodified) | **8 passed** | 0 |
| **Round-4 security tests (unmodified)** | **22 passed** (was 17 passed / 5 failed) | 0 |
| Live HTTP/TCP (copy, unmodified content) | **5 passed** | 0 |
| PostgreSQL integration | **0 passed, 15 skipped — BLOCKED** | 0 |
| `ruff check .` | All checks passed! | 0 |
| `pip check` | No broken requirements found. | 0 |

**Counts: 353 PASS, 0 FAIL, 15 BLOCKED.** Line coverage of `app/`: 92%.

RF-01 and RF-02: all 5 previously failing cases pass. They pass because the
authority is parsed correctly and the detector is independent, and because
types are constrained before serialization — not because a pattern was
widened.

## 7. Infrastructure — BLOCKED

`reports/evidence/release_final2/infrastructure-availability.json`:

| Requirement | Status |
|---|---|
| `docker`, `docker-compose`, `podman` | **not on PATH** |
| WSL distributions | **none installed** |
| `psql`, `pg_ctl` | **not on PATH** |
| `gh`, `act` | **not on PATH** |
| GitHub Actions runs | **none — the workflow has never executed** |

`.github/workflows/ci.yml` (added in round 4) would run the PostgreSQL 16
integration suite, the image build, compose startup, health, dependency
match against the lock file, restart persistence and loopback binding — and
it fails the job if the integration tests only skip. **It remains an
untested artefact.** Nothing in this handoff claims otherwise. Pushing this
branch triggers it; until a run exists in the Actions tab, every gate in it
is BLOCKED.

## 8. Commit

| Field | Value |
|---|---|
| Branch | `fix/phase1-qa-remediation` (**not merged**) |
| Parent | `485ff259f0ebff3485a6fea45e55cd16b8b667d8` |
| Review SHA | `git log -1 --format=%H` on this branch; stated in the accompanying reply |

## 9. Remaining risks

1. **Free-text detection is incomplete by nature** (§3.4). A bare secret
   with no key name, URL or structure passes. Mitigated, not solved, by
   §3.3 and by reducing bytes to a description.
2. **Suppression loses diagnostics.** Text that trips the gate is replaced
   wholesale; `error_type`, `error_code` and `request_id` remain.
3. **Bytes content is never logged.** Deliberate, and a real loss of
   debugging information for upstream response bodies.
4. **Docker: never executed.** No runtime available.
5. **PostgreSQL: never connected to.** 15 tests collected, all skipped.
   JSONB, `timestamptz`, server-side CHECK, pool recovery and transaction
   isolation remain unproven on the real engine.
6. **CI: never run.** The workflow is unverified.
7. **Python 3.12 / Linux: not executed locally.**
8. **Lock file has no hashes**; the base image is not digest-pinned.
9. **`/info` is unauthenticated.** Loopback by default, no secrets in the
   payload.
10. **No CVE scan.**
11. **Readiness proves connectivity, not schema version.**
12. **The audit table is append-only by convention**, not by grants.
13. **The allow-list test is an `ast` scan**, so a log call constructed
    dynamically would not be seen by it.

## 10. Evidence layout

| Path | Contents | Modified this round? |
|---|---|---|
| `reports/QA_REPORT*.md` / `.json` | Reviews, rounds 1–4 | No |
| `reports/qa_tests/`, `evidence/final/`, `evidence/release/`, `evidence/release_final/` | Reviewer tests and evidence | No |
| `reports/evidence/remediation/`, `final2/`, `release2/` | Earlier fix rounds | No |
| `reports/evidence/release_final2/` | **This round's evidence** | New |

**Not merged.** Independent verification comes first.
