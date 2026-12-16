---
name: data-out-of-git
description: >-
  Keep data files, source documents, model outputs, and large artifacts out of
  git using versioned object-storage prefixes, DATA_MANIFEST.json, sha256 fetch
  scripts, and tiny synthetic fixtures. Load before adding, generating, or
  committing any data file or file over the size limit; when `devkit.data_policy`,
  repository tests, or the PreToolUse hook reports "Data in git:" or "break the
  data rule"; when code or tests need datasets not in the checkout; or when
  moving grandfathered data files out of git. Do not load for credential or
  secret findings (handled by secrets_policy) or to silently widen devkit.json
  allowlists without developer approval.
---

# Data Out of Git

Keep datasets, source documents, dumps, and run outputs out of version control. Store data in versioned object storage and commit only small manifests, fetch scripts, and tiny synthetic fixtures.

## Why

Git history retains every committed file forever, even after `git rm`. Every clone, worktree, CI checkout, and code bundle pays the cost of committed data, and anything that ships the code ships the data.

## The Rule and Configuration

Settings live under `data_policy` in `devkit.json` (and legacy exemptions in `data_policy.grandfathered`, default `devkit/data_grandfathered.txt`). A file breaks the rule when checked in this order:

1. **Size limit:** Larger than `max_bytes` (default `1,000,000` bytes / 1 MB) and not matching `allowed_large`.
2. **Allowlists:** Matches `allowed` or `allowed_large` -> passes.
3. **Data extensions:** Lower-cased filename ends with a blocked extension (defaults: `.csv`, `.tsv`, `.jsonl`, `.ndjson`, `.gz`, `.zip`, `.tar`, `.tgz`, `.bz2`, `.xz`, `.7z`, `.parquet`, `.feather`, `.arrow`, `.avro`, `.orc`, `.xlsx`, `.xls`, `.pdf`, `.pkl`, `.pickle`, `.npy`, `.npz`, `.h5`, `.hdf5`, `.db`, `.sqlite`, `.log`, `.bin`; overridden via `extensions` or extended via `extra_extensions`).
4. **Name patterns:** Filename matches any pattern in `name_patterns`.

Paths listed in `devkit/data_grandfathered.txt` are legacy exemptions. That list may **only shrink**; CI fails if a grandfathered path is no longer tracked.

## Procedure

1. **Route outputs and inputs separately.**
   - Write run outputs, model outputs, and analysis artifacts outside the repository or into a gitignored directory.
   - Store input datasets that code reads in object storage (GCS, S3, Azure Blob, or an artifact store). If the storage location is not yet configured, ask the developer (using `AskUserQuestion` in Claude Code or `ask_question` in Antigravity).

2. **Use immutable versioned prefixes.**
   - Store each dataset under `<dataset>/<version>/`.
   - Treat uploads as create-only so a published version never mutates; publish changes under a new version prefix.
   - Upload files concurrently.

3. **Commit a manifest and a verifying fetch script.**
   - Commit a small `DATA_MANIFEST.json` beside the code containing the storage prefix and, per file, its relative `path`, `bytes`, and `sha256`.
   - Commit a fetch script that downloads missing or changed files, verifies `sha256` checksums, and writes them into a gitignored `data/<package>/` directory outside the source tree.

4. **Structure tests for absent data and synthetic fixtures.**
   - Tests that require real datasets must skip cleanly with a message showing the exact fetch command when the data is absent.
   - Always-run unit tests must use tiny synthetic fixtures placed under an `allowed` pattern (for example, `tests/fixtures/**`).

5. **Document storage links and fetch commands.**
   - Update `README.md` and relevant `docs/` pages to point at the object-storage location (using clickable web console links where available) and the fetch command.

6. **Move grandfathered data out of git.**
   - Upload the dataset to a versioned object-storage prefix.
   - Add or update `DATA_MANIFEST.json` and repoint code and documentation to the fetched path.
   - Untrack the file without deleting the local copy:
     ```bash
     git rm --cached <path>
     ```
   - Add the local path to `.gitignore`.
   - Delete the file's line from `devkit/data_grandfathered.txt`.
   - Never purge git history on your own—rewriting history requires a coordinated team force-push.

7. **Verify before committing.** Run:
   ```bash
   python3 -m devkit.data_policy --staged
   python3 -m devkit.data_policy
   pytest tests/test_repo_policies.py
   ```

## Never

- Never commit source documents, database dumps, model outputs, or run results.
- Never raise `max_bytes`, widen `allowed` or `allowed_large`, or add entries to `devkit/data_grandfathered.txt` to pass a check. Policy exceptions are the developer's decision (ask via `AskUserQuestion` in Claude Code or `ask_question` in Antigravity) and must be recorded in `docs/ADR.md`.
- Never place data files inside the source package (`src/`).
