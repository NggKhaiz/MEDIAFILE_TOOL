# Cypher_Mediafire — SPEC v1.0.0

**Suite:** Cypher Office · **Owner:** Raven Hub · **Coder:** Cypher
**Status:** FROZEN (RHLZ-7 phase 1). Changes require a new spec revision.

---

## 1. Purpose

A single-command CLI that lets a MediaFire account holder browse, upload,
download, and organise **their own** cloud storage through the **official
MediaFire Core API v1.5**, with resumable transfers, integrity verification,
and human-readable run summaries.

One line: *drive your own MediaFire account from the terminal, safely.*

## 2. Users

| User | Need |
| --- | --- |
| Owner of a MediaFire account | Bulk upload/download without a browser |
| Automation engineer | Scriptable, deterministic exit codes, JSON output |
| Archivist | Verified hashes, resumable large-file transfers |

## 3. Inputs

- **Credentials** — `email`, `password`, `application_id`, `api_key`.
  Sourced from (lowest → highest precedence): defaults → config file →
  environment (`CYPHER_MF_*`). Never hardcoded, never logged, never committed.
- **CLI arguments** — subcommand + operands (paths, quickkeys, folderkeys,
  MediaFire URLs).
- **Config file** — JSON at `$CYPHER_MF_CONFIG`, else
  `${XDG_CONFIG_HOME:-~/.config}/cypher_mediafire/config.json`, mode `0600`.

## 4. Outputs

- Branded console UI (banner, tables, live progress, final summary).
- `--json` machine-readable output on every read command.
- Rotating log file (secrets redacted) at
  `${XDG_STATE_HOME:-~/.local/state}/cypher_mediafire/cypher_mediafire.log`.
- Downloaded files on disk; uploaded files in the account (quickkeys returned).

## 5. Commands

| Command | Behaviour |
| --- | --- |
| `login` | Authenticate, verify, persist config `0600`. Prompts if TTY. |
| `whoami` | `user/get_info` — account, space used/total. |
| `ls [KEY]` | `folder/get_content` — folders + files of `KEY` (default `myfiles`). |
| `tree [KEY]` | Recursive listing, depth-limited (`--depth`, default 3). |
| `search TEXT` | `folder/search` across the account or one folder. |
| `mkdir NAME` | `folder/create` under `--parent` (default root). |
| `links QUICKKEY` | `file/get_links` — view / normal / direct download links. |
| `upload PATH...` | instant → simple → resumable, auto-selected by size/hash. |
| `download TARGET...` | quickkey **or** MediaFire URL → disk, resumable. |
| `rm KEY...` | `file/delete` / `folder/delete`, `--yes` required non-interactively. |
| `config` | Show effective config with secrets redacted. |

## 6. Upload decision table (per official API guide)

| Condition | Method |
| --- | --- |
| `upload/check` → `hash_exists=yes` and `in_account=yes` | `upload/instant` |
| size ≤ 4 MiB, or no `resumable_upload` block returned | `upload/simple` |
| size > 4 MiB and `resumable_upload` present | `upload/resumable`, unit-by-unit |

- Unit hashes and whole-file hash are **SHA-256** (`x-filehash`, `x-unit-hash`).
- Already-uploaded units are skipped by decoding `resumable_upload.bitmap`
  (`count`, `words`, 16 bits per word, LSB = lowest unit id).
- Terminal step for simple/resumable: poll `upload/poll_upload` until
  `status == 99` and a `quickkey` is present, or `fileerror != 0`.
- `upload/instant` failure (e.g. legacy MD5 in cloud) **falls back** to the
  full-upload path rather than aborting.

## 7. Authentication model

- `user/get_session_token.php` with `token_version=2`.
- Bootstrap signature: `SHA1(email + password + application_id + api_key)`.
- Per-call signature: `MD5(str(secret_key % 256) + time + uri)` where `uri` is
  the path **including** `/api/1.5/…` plus the query string, excluding host and
  the `signature` parameter itself, byte-identical to what is transmitted.
- Secret key rotates `key = (key * 16807) % 2147483647` whenever the response
  carries `new_key=yes`.
- Session tokens expire after 10 minutes → proactive refresh at 8 minutes and
  one reactive re-auth + replay on session errors (105/106/107).

## 8. Success criteria

1. `ruff check`, `bandit -r`, `pytest -q` all green; core/ + adapters/ coverage ≥ 80 %.
2. `python run.py --help` and every subcommand `--help` work with zero config.
3. Signature chain reproduces the vectors published in the official API guide.
4. Interrupted download resumes from byte offset; interrupted resumable upload
   re-uploads only missing units.
5. No secret ever reaches stdout, log file, or the repository.
6. Ctrl+C exits `130` cleanly, leaving no corrupt destination file.

## 9. Exit codes

`0` ok · `2` usage · `3` config/credentials · `4` auth · `5` API error ·
`6` network · `7` not found · `8` local I/O · `130` interrupted.

## 10. Out of scope (v1.0.0)

- Any non-official/scraped endpoint, HTML scraping, or CAPTCHA/anti-bot evasion.
- Account creation, bonus/referral farming, credential stuffing — forbidden by
  the Cypher Office legal guardrails (G1–G3).
- Third-party accounts the operator does not own or is not authorised for.
- Patch (`xdelta`) uploads, web uploads, file drops, sharing/eCommerce APIs.
- GUI, daemon/sync mode, parallel multi-file transfer (parked for v1.1).
