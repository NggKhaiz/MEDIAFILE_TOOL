# Changelog — Cypher_Mediafire

All notable changes to this project are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versioning follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

**Raven Hub — Cypher Office** · coded by Cypher

---

## [1.0.0] — 2026-08-20

First ship of Cypher_Mediafire — a clean-room CLI for the official
MediaFire Core API v1.5, built through one full RHLZ-7 cycle.

### Added

- **Authentication** — session token v2, bootstrap `SHA1(email+password+app_id+api_key)`,
  per-call `MD5(secret_key % 256 + time + uri)` signature, and the
  `key = (key * 16807) % 2147483647` ratchet. Proactive refresh at 8 minutes
  plus one reactive re-auth and replay on session/signature errors (105/106/107/127).
- **Commands** — `login`, `whoami`, `config`, `ls`, `tree`, `search`, `mkdir`,
  `links`, `upload`, `download`, `rm`.
- **Uploads** — automatic strategy selection across `upload/instant`,
  `upload/simple`, and multi-chunk `upload/resumable`, with bitmap decoding so
  units already in the cloud are skipped, per-unit SHA-256, and
  `upload/poll_upload` completion tracking. Falls back from instant to a full
  transfer when the cloud copy carries a legacy MD5 hash.
- **Downloads** — quickkey or URL input, `Range`-based resume via `.part` files,
  size and SHA-256/MD5 verification, atomic promotion, and no-clobber naming.
- **HTTP layer** — timeouts on every call, bounded exponential backoff with full
  jitter, `Retry-After` support, and connection-pool limits.
- **Configuration** — defaults → JSON config file → `CYPHER_MF_*` environment,
  with type coercion, validation, and `0600` persistence.
- **UX** — "Raven Signal" branded banner, rich tables, live transfer progress,
  end-of-run summary, `--json` for every read command, and nine distinct
  exit codes.
- **Observability** — rotating log file with a mandatory secret-redaction filter.
- **Docs** — bilingual VI/EN README, frozen `docs/SPEC.md`, `docs/SECURITY.md`,
  and `docs/LOG.md`.
- **Tests** — 462 tests covering the API contract against the official worked
  examples, plus a dedicated security-regression module (fuzzing, malformed
  config, hostile API bodies, traversal, injection, credential leakage).

### Security

- Credentials are POSTed inside the TLS body and never appear in a URL.
- `verify_ssl` cannot be disabled and `base_url` must be HTTPS — there is no
  TLS-bypass switch to misuse.
- Remote filenames are sanitised and destination containment is asserted before
  any write.
- Non-`http(s)` download URLs are refused.
- See `docs/SECURITY.md` for the full findings table (8 findings, all fixed)
  and the STRIDE pass.

### Verification

`ruff check` clean · `pytest -q` 462 passed · coverage 96 % of `core/` +
`adapters/` · `bandit` 0 medium+ · `pip-audit` no known vulnerabilities ·
end-to-end smoke run against a local TLS lab target covering login, listing,
instant/simple/resumable upload, verified download, and interrupted-download
resume.

[1.0.0]: https://github.com/NggKhaiz/MEDIAFILE_TOOL/releases/tag/v1.0.0
