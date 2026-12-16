# Repository Mandates (`AGENTS.md`)

> **Precedence:** The numbered mandates below take precedence over general workflows, tool defaults, and ad-hoc instructions. Every human contributor and AI coding agent (Claude Code, Antigravity, or any other harness) working in this repository **must** follow them.

<!--
Three-Layer Defense-in-Depth Pattern:
  1. Mandate (this file)  — binds every human and agent, including shell commands.
  2. PreToolUse Hook      — prompts the developer with a one-line reason before risky tool calls
                            (wired in .claude/settings.json and .agents/hooks.json via devkit/hooks.py).
  3. Automated CI Test    — enforces repository-wide invariants on every checkout (tests/test_repo_policies.py).

How to adapt this template for a new project:
  - Replace all <placeholders> (such as <storage location>) with your project's values.
  - Configure paths, policies, and components in devkit.json (missing section = rule off).
  - Remove any mandate your project does not adopt, and update mandate numbers referenced in skills if renumbered.
-->

---

## 1. Protected Files

- **Mandate:** Never modify any file matching a `protected` glob in `devkit.json` unless the developer directly asked for that specific change—never as a side effect of another task, however reasonable it seems.
- **Why:** Output contracts, schemas, and shared specifications are what downstream consumers and tests depend on; even small wording changes silently alter behavior.
- **Action:** If a task appears to require editing a protected file, stop immediately, state what must change and why, and confirm the exact wording with the developer before editing. Keep the protected-file edit in its own commit (never bundled with unrelated work) and record an ADR in `docs/ADR.md`.
- **Enforcement:** The `protected` `PreToolUse` hook in Claude Code and Antigravity covers file-writing tools; this mandate binds shell commands and manual edits too.

## 2. Concurrency

- **Mandate:** Write scripts that perform bulk data processing, file extraction, or repeated API/network calls using multithreaded or asynchronous concurrency rather than sequential loops.
- **Why:** Sequential I/O and batch processing waste developer and CI time and stall evaluation pipelines.
- **Action:** Bound concurrency sensibly (for example, `concurrent.futures.ThreadPoolExecutor` or `asyncio.Semaphore`) and handle per-item errors without losing completed work.

## 3. Source Control

- **Mandate:** Use [Conventional Commits](https://www.conventionalcommits.org/) (`<type>[optional scope]: <description>`) with concise messages—ideally one sentence, at most two. AI agents must never add themselves as co-authors (`Co-Authored-By:` trailers).
- **Why:** Short, structured commit messages keep `git log` scannable and make release notes and bisecting straightforward.

## 4. Documentation Maintenance

- **Mandate:** Before committing, check every relevant `README.md` and `docs/` file for staleness and update them in the same change.
- **Why:** Stale documentation misleads both engineers and coding agents on future tasks.

## 5. ADR Tracking

- **Mandate:** Record significant design choices between competing options in `docs/ADR.md`, tagged as either `Architecture` or `Data`, with the date, options considered, pros/cons, decision, and consequences.
- **Why:** Future contributors need to know *why* a choice was made before reversing or extending it.
- **Action:** `docs/ADR.md` is append-only. Never rewrite an accepted ADR; add a new ADR that supersedes it. Unresolved questions live in `docs/OPEN_QUESTIONS.md` until they graduate to an ADR.

## 6. Contributing Hygiene

- **Mandate:** Keep the repository modular and clean:
  - Do not create empty package marker files (no empty `__init__.py` files; use namespace packages where no init logic is needed).
  - Organize code into focused, testable modules rather than monolithic files.
  - Keep documents (design notes, analyses, meeting notes, todo lists) out of `src/` and under `docs/`. A package's own `README.md` stays beside its code.

## 7. Semantic Versions

- **Mandate:** Version every changed component and every affected group in `VERSIONS.json` using the `version-components` skill or `python3 -m devkit.semver add` in the **same commit** as the code change. Judge the bump level (`major`, `minor`, `patch`) strictly by **effect on outputs**, never by diff size.
- **Why:** Every output or evaluation run must be traceable to a readable semantic version backed by a content hash.
- **Action:** Never hand-edit `VERSIONS.json` and never edit or delete an entry that already exists on `semver.base_ref`. Branch entries are provisional; after a merge or rebase, run `python3 -m devkit.semver reconcile` to renumber provisional entries and `python3 -m devkit.semver confirm` to re-judge carried levels before pushing.
- **Enforcement:** `tests/test_repo_policies.py` in CI plus the `versions` `PreToolUse` hook on `git commit` and `git push`.

## 8. No Data in Git

- **Mandate:** Never commit datasets, source documents, model outputs, run results, or any file exceeding `data_policy.max_bytes` to git. Never store data inside `src/`.
- **Why:** Git history retains deleted files forever, bloating every clone, worktree, and deployment bundle, and risks shipping customer or sensitive data alongside code.
- **Action:** Store datasets in `<storage location>` (for example, GCS, S3, or Azure Blob) under immutable versioned prefixes (`<dataset>/<version>/`). Commit only a small `DATA_MANIFEST.json` (storage prefix, file paths, byte sizes, `sha256` digests) and a fetch script that downloads verified files into a gitignored `data/` folder. Use tiny synthetic fixtures under `data_policy.allowed` for unit tests. Follow the `data-out-of-git` skill.
- **Exceptions:** The grandfathered list (`devkit/data_grandfathered.txt`) may only shrink. Raising `max_bytes`, widening `allowed`, or adding grandfathered entries is a developer decision that requires an ADR.
- **Enforcement:** `tests/test_repo_policies.py` in CI plus the `data` `PreToolUse` hook on `git add`, `git commit`, and `git push`.

## 9. No Secrets in Git

- **Mandate:** Never commit credentials, API keys, `.env` files, private keys (`*.pem`, `*.key`, `*.p12`, SSH keys), or service-account JSON files to git.
- **Why:** Committed secrets leak permanently into git history and any mirror, clone, or artifact built from the repository.
- **Action:** Supply secrets via environment variables or a secret manager. Commit only placeholder templates such as `.env.example` (listed in `secrets_policy.allowed`) with dummy values. If a secret is accidentally staged, unstage and remove it before committing; if already pushed, rotate the credential immediately.
- **Enforcement:** `tests/test_repo_policies.py` in CI plus the `secrets` `PreToolUse` hook on `git add`, `git commit`, and `git push`.
