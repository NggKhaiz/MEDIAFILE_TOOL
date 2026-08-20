# Security — Cypher_Mediafire

**Raven Hub — Cypher Office** · coded by Cypher · applies to v1.0.0

This document records the Security Loop (SPEC §6) executed for the 1.0.0 ship:
SAST, dependency audit, secret scan, self-directed abuse testing, and a STRIDE
pass over the trust boundaries.

---

## 1. Authorization gate

All security testing for this release ran against **a local lab target that the
project itself spins up** (`tests/` fixtures plus a throwaway TLS server bound
to `127.0.0.1`). No third-party system, and no MediaFire production endpoint,
was probed, fuzzed, or load-tested. Live API calls were limited to normal,
documented client usage.

---

## 2. Trust boundaries

| # | Boundary | Untrusted input crossing it |
| --- | --- | --- |
| B1 | Operator → CLI | argv operands, quickkeys, URLs, local paths |
| B2 | Config/env → process | config JSON, `CYPHER_MF_*` variables |
| B3 | MediaFire API → process | JSON envelopes, filenames, sizes, hashes, links |
| B4 | CDN/download host → disk | response bodies, status codes, byte ranges |
| B5 | Process → disk | config file, log file, downloaded files |
| B6 | Process → network | credentials, session token, call signatures |

---

## 3. Findings and fixes

| ID | Step | Severity | Finding | Resolution |
| --- | --- | --- | --- | --- |
| F-01 | S4 | **High** | An unrecognised remote hash format was treated as *corruption*: a correctly downloaded file was deleted and the run failed. | Verification is now tri-state (`True`/`False`/`None`). Unknown formats keep the file and report `verified: false`. Regression: `test_download_skips_verification_for_unknown_hash_format`. |
| F-02 | S4 | Medium | Remote filenames flowed toward the filesystem, enabling `../../etc/passwd`-style writes. | All remote names pass `core.paths.safe_filename` + `resolve_destination`, which strips POSIX/Windows separators, control bytes and device names, then asserts containment. 36 parametrised traversal regressions. |
| F-03 | S4 | Medium | CRLF in a filename could have injected HTTP headers via `x-filename`. | `_header_safe()` drops non-printable/non-ASCII bytes; regression asserts no `X-Evil` header materialises. |
| F-04 | S4 | Medium | A malicious `direct_download` link (`file://`, `gopher://`) would be fetched. | `open_stream` refuses any non-`http(s)` scheme; 7 parametrised regressions. |
| F-05 | S1 | Medium | The redaction filter stringified every log argument, breaking `%d` formatting and risking `TypeError` crashes mid-transfer. | Only `str` arguments are scrubbed; numeric args pass through. |
| F-06 | S4 | Low | `--config` containing a NUL byte was silently treated as "file absent". | `_checked_path()` raises a typed `ConfigError` (exit `3`). |
| F-07 | S4 | Low | JSON output leaked the Python attribute name `hash_`. | `vars_of()` strips trailing underscores from the public JSON contract. |
| F-08 | S2 | Info | Dependencies pinned but unaudited. | `pip-audit -r requirements.txt` → **no known vulnerabilities** (httpx 0.28.1, rich 15.0.0). |

### Accepted, non-actioned static-analysis results

| Tool | ID | Location | Why accepted |
| --- | --- | --- | --- |
| bandit | B311 (Low) | `adapters/http.py` retry jitter | `random` is used to spread retry timing, never for secrets or tokens. Nothing security-relevant depends on it. |
| bandit | B105 (Low) | `adapters/mediafire.py` `"token_version": "2"` | False positive: the literal `"2"` is an API protocol version, not a password. |
| ruff | S324 | 3 test vectors | SHA-1/MD5 are **mandated by the MediaFire protocol** (bootstrap signature, call signature). They are reproduced in tests to prove conformance, not used as security controls. Annotated inline. |

Bandit result for the shipped package: **0 High, 0 Medium**.

---

## 4. STRIDE pass

| Threat | Vector | Control |
| --- | --- | --- |
| **S**poofing | Fake MediaFire endpoint / MITM | HTTPS enforced at config level; `verify_ssl` cannot be disabled (validation error) and there is no `--insecure` flag; TLS verification always on. |
| **T**ampering | Corrupted or truncated download | Size check plus SHA-256/MD5 verification before the `.part` file is promoted; mismatch discards the partial file. |
| **T**ampering | Corrupted upload unit | Per-unit SHA-256 (`x-unit-hash`) and whole-file SHA-256 (`x-filehash`) on every request. |
| **R**epudiation | No record of destructive actions | Structured rotating log (`command=…`, per-file results); `rm` requires an interactive confirmation or explicit `--yes`. |
| **I**nformation disclosure | Credentials in URLs, logs, shell history | Credentials POSTed in a TLS body, never in a query string; a redaction filter scrubs passwords, API keys, signatures and session tokens from every handler; `config` output masks secrets; config file is `0600` and git-ignored. |
| **I**nformation disclosure | Secrets committed to Git | `.gitignore` covers `config.json`, `.env`, `*.part`, logs, downloads. History scanned — clean. |
| **D**enial of service | Hostile/huge API replies | Bounded retries with jittered backoff and a hard cap; API error text truncated to 120 chars; streaming I/O keeps memory flat regardless of file size; upload polling has a wall-clock timeout. |
| **D**oS | Retry storms against MediaFire | Max 4 retries by default, exponential backoff capped at 30 s, `Retry-After` honoured, connection pool limited to 8. |
| **E**levation of privilege | Path traversal writing outside the destination | Filename sanitisation + resolved-path containment assertion; existing files are never clobbered without `--overwrite`. |
| **E**levation of privilege | Header/argument injection | Header values stripped to printable ASCII; no `shell=True`, no `eval`, no dynamic imports anywhere in the codebase. |

---

## 5. Residual risk

1. **Credentials at rest.** With `login`, the password and API key sit in a
   `0600` JSON file. This is a deliberate usability trade-off; the file is
   git-ignored and permission-checked on every run, but it is not encrypted.
   Operators wanting zero at-rest secrets should use the `CYPHER_MF_*`
   environment variables and never run `login`.
2. **MediaFire session tokens are bearer credentials.** A local attacker able
   to read process memory for the ~10-minute token lifetime could reuse it.
   Out of scope for a single-user CLI.
3. **Server-trusted metadata.** File sizes and hashes come from the API. If the
   API reported a wrong-but-consistent hash, verification would pass. There is
   no independent source of truth available to the client.
4. **No TOFU/pinning.** Certificate validation relies on the system trust
   store. Certificate pinning was considered and rejected: it breaks corporate
   TLS-inspecting proxies and MediaFire rotates certificates independently.
5. **Trash, not shred.** `rm` moves objects to the MediaFire trash, matching the
   API's behaviour. It is not a secure deletion.

---

## 6. Reproducing the audit

```bash
pip install -r requirements-dev.txt
ruff check .
pytest -q
pytest --cov                       # core/ + adapters/ coverage
bandit -r . -c pyproject.toml
pip-audit -r requirements.txt
git log --all -p | grep -iE "(api[_-]?key|password)\s*[:=]\s*['\"][A-Za-z0-9]{16,}"
```

## 7. Reporting

Report suspected vulnerabilities privately to the maintainer rather than via a
public issue. Include the version, the command run, and a redacted log excerpt —
never attach real credentials.
