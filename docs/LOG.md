# Forge Log — Cypher_Mediafire

Long-term memory of the forge. One entry per RHLZ-7 cycle, newest first.

**Raven Hub — Cypher Office** · coded by Cypher

---

## v1.0.0 — 2026-08-20 — Cycle 1 (SPEC → SHIP)

### Delta

Repository went from empty (LICENSE only) to a complete, verified CLI:
26 files, 3 layers (`cli/` → `core/` → `adapters/`), 462 tests.

### Inputs

The requested `Mediafire.xml` was not present in the repository, workspace, or
Git history and was never attached. Per brand rule **B4** (clean-room from a
*written* specification), the spec was authored from MediaFire's **public
official API documentation** and frozen in `docs/SPEC.md` before any code was
written. No upstream source was read, ported, or paraphrased.

### Defects found and fixed

| # | Phase | Severity | Defect | Fix |
| --- | --- | --- | --- | --- |
| 1 | VERIFY | **High** | Unknown remote hash format was treated as corruption — a good file was deleted and the run failed. | Tri-state verification (`True`/`False`/`None`); unknown formats keep the file, reported as unverified. |
| 2 | VERIFY | **High** | Log redaction stringified every `%`-arg, so `%d` formatting raised `TypeError` mid-transfer. Caught by 12 failing tests. | Scrub only `str` arguments. |
| 3 | HARDEN | Medium | Remote filenames could traverse out of the destination directory. | `safe_filename` + `resolve_destination` containment assertion. |
| 4 | HARDEN | Medium | CRLF in a filename could inject HTTP headers. | `_header_safe()` printable-ASCII filter. |
| 5 | HARDEN | Medium | Hostile `direct_download` links (`file://`) would be fetched. | Scheme allowlist in `open_stream`. |
| 6 | HARDEN | Low | `--config` with a NUL byte silently read as "absent". | Typed `ConfigError`. |
| 7 | POLISH | Low | JSON output exposed the Python attribute name `hash_`. | Strip trailing underscores in `vars_of`. |
| 8 | POLISH | Cosmetic | ASCII banner box was misaligned (ragged right border). | Redesigned wordmark with equal-width rows. |

### Documentation defects found upstream

MediaFire's own bitmap worked example is internally inconsistent: for
`words=[1258, 495]`, `number_of_units=28`, its "uploaded" list includes unit 24
while its "not uploaded" list also names unit 28, which cannot exist. Our
decoder follows the bit arithmetic (and therefore the "uploaded" list); the
discrepancy is documented in `tests/test_hashing.py`.

### Verification snapshot

```
ruff check .                → All checks passed!
pytest -q                   → 462 passed
pytest --cov                → 96 % (core/ + adapters/), target was 80 %
bandit -r . -c pyproject    → 0 high, 0 medium, 2 low (both accepted false positives)
pip-audit -r requirements   → No known vulnerabilities found
smoke (local TLS lab)       → login, whoami, ls, tree, json, instant/simple/
                              resumable upload (9 units), verified download,
                              interrupted-download resume (byte-identical)
```

### Ideas parked

- Parallel multi-file transfers with a shared rate limiter.
- `sync` command (one-way mirror, local → cloud) with a state database.
- `--dry-run` for `upload` / `rm`.
- Keyring/OS-credential-store backend to remove at-rest secrets entirely.
- Folder-level recursive upload and download.
- `folder/move`, `file/move`, and rename support.

### Next Cycle — top 3 by impact

1. **Recursive folder upload/download** — the most common real workflow the CLI
   currently cannot express in one command.
2. **Parallel transfers with bounded concurrency** — largest wall-clock win for
   bulk operations; needs a shared progress model and rate limiting.
3. **Keyring credential backend** — closes residual risk #1 in `docs/SECURITY.md`.
