# Developer Guardrails & MDLC Toolkit — Specification

A clean-room, domain-agnostic specification for the **Developer Guardrails & MDLC** foundation of the FDE vibe-coding harness. It reconciles and unifies `AGENT_DEV_KIT_SPEC.md` and `DEV_WORKFLOW_SPEC.md` (Part I), adds **Rule D (No Secrets in Git)**, and pairs directly with `PM_TPM_SPEC.md` under one shared configuration file (`devkit.json`) and one unified dual-harness hook entry point (`devkit/hooks.py`).

It describes behaviour, file formats, commands, skills, and acceptance checks, not implementation code. Where it says **must**, the implementation must do it; where it says *may*, the choice is the implementer's.

---

## 1. Core Principles

- **Three-Layer Defense-in-Depth Triad.** Every enforced rule exists as:
  1. a written **mandate** in `AGENTS.md` (binds every human and agent, including shell commands);
  2. a **`PreToolUse` hook** in both Claude Code and Antigravity that prompts the developer with a one-line reason before risky actions; and
  3. an **automated CI test** (`pytest`) over the repository checkout (for every rule checkable over repo state).
- **Hooks ask, never block, never silently allow.** A hook either passes (deferring to the harness's own permission rules) or forces a user prompt with a clear reason. On any internal exception, a hook **must ask** (with the error as the reason), never silently pass and never wedge the session.
- **Zero external runtime dependencies.** All tools, hooks, and the installer run on **Python 3.9+ standard library only** (`from __future__ import annotations`) plus `git`. No `jq`, no `pyyaml`, no third-party packages.
- **One root config, one hook entry point, à-la-carte installer.** `devkit.json` drives every guardrail and PM/TPM rule (missing section = rule off; keys starting with `_` are comments). `devkit/hooks.py` serves both harnesses. `scripts/install.py` installs any subset of modules idempotently for `claude`, `antigravity`, or both.
- **Append-only history & effect-based versioning.** `VERSIONS.json` maps are append-only (only `reconcile`/`confirm` rewrite provisional branch entries). Version levels (`major`/`minor`/`patch`) are judged by **effect on outputs**, never diff size.

---

## 2. Repository Layout

```text
<root>/
  devkit.json                             unified configuration file (guardrails + pm)
  devkit/                                 stdlib-only namespace package (no empty __init__.py)
    config.py                             root discovery (DEVKIT_ROOT override) & devkit.json loader
    semver.py                             content-hashed semantic versioning & multi-branch reconciliation
    data_policy.py                        no-data-in-git classifier & CLI
    secrets_policy.py                     no-secrets-in-git scanner & CLI
    hooks.py                              unified dual-harness PreToolUse hook entry point
    data_grandfathered.txt                tracked data files grandfathered on install (may only shrink)
  scripts/
    install.py                            idempotent dual-harness à-la-carte installer
  .claude/settings.json                   Claude Code PreToolUse hook wiring
  .claude/skills/<name>/SKILL.md          Claude Code skills
  .agents/hooks.json                      Antigravity PreToolUse hook wiring
  .agents/skills/<name>/SKILL.md          Antigravity skills (byte-identical to .claude/skills/)
  AGENTS.md                               governance mandates template
  docs/ADR.md                             append-only Architecture & Data decision log with seed ADRs
  docs/OPEN_QUESTIONS.md                  living open-questions tracker
  tests/
    test_repo_policies.py                 repo-wide policy tests (kept on install)
    devkit/                               unit & integration tests on scratch git repositories
  example/                                tiny 2-component + 1-group example (skipped on install)
  README.md                               overview, install, config reference, commands, limits
```

---

## 3. Unified Configuration (`devkit.json`)

Every top-level section is optional; omitting a section disables that rule cleanly.

```jsonc
{
  "protected": [
    {"glob": "src/<pkg>/schemas/**", "reason": "Output contract (AGENTS.md mandate 1)."}
  ],
  "data_policy": {
    "max_bytes": 1000000,
    "extensions": [".csv", "..."],          // replaces defaults, or use extra_extensions to extend
    "extra_extensions": [".dta"],
    "name_patterns": ["*_raw.json"],
    "allowed": ["tests/fixtures/**"],
    "allowed_large": ["tests/golden/**"],
    "grandfathered": "devkit/data_grandfathered.txt"
  },
  "secrets_policy": {
    "blocked_filenames": [".env", ".env.*", "*.pem", "*.key", "*.p12", "*service*account*.json"],
    "allowed": ["tests/fixtures/**", ".env.example"],
    "extra_patterns": []                    // optional additional regex patterns
  },
  "semver": {
    "base_ref": "origin/main",
    "components": {
      "parse": {"paths": ["src/<pkg>/parse"], "params": {"model": "m1"}, "map": "src/<pkg>/parse"}
    },
    "groups": {"pipeline": {"components": ["parse", "summarize"], "map": "src/<pkg>"}},
    "shared": ["src/<pkg>/common.py"],
    "unhashed": ["CHANGELOG.md"],
    "provider": "<module>:<function>",
    "pythonpath": ["src"]
  },
  "pm": { /* see PM_TPM_SPEC.md */ }
}
```

---

## 4. Dual-Harness Hook Protocol (`devkit/hooks.py`)

### 4.1 Entry Point
`devkit/hooks.py <check> [<check> ...]` reads one JSON event on `stdin`, runs the named checks (`protected`, `versions`, `data`, `secrets`), and prints one decision on `stdout`.
- Multiple reasons in one call are joined with ` | `.
- Unparseable `stdin` is treated as an empty event. Unknown check names print usage and exit `2`; otherwise always exit `0`.
- An exception inside any check becomes the ask reason:
  `The <check> hook failed (<ExceptionType>: <message>); check by hand before going on.`

### 4.2 Event Normalization & Replies

| Agent | Detection | `file_path` | `command` | `cwd` | Ask Reply | Pass Reply |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Claude Code** | `tool_input` present | `tool_input.file_path`, `path`, `notebook_path` | `tool_input.command` | `cwd` | `{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"ask","permissionDecisionReason":"<reason>"}}` | *(empty stdout)* |
| **Antigravity** | `toolCall` present | first non-empty of `args.TargetFile`, `AbsolutePath`, `FilePath`, `Path`, `file_path`, `path` | first of `args.CommandLine`, `Command`, `command` | `args.Cwd`, else `cwd`, else `workspacePaths[0]` | `{"decision":"force_ask","reason":"<reason>"}` | `{"decision":"ask"}` |

For Antigravity, pass **must** be `{"decision": "ask"}` (never `"allow"`, preserving Antigravity's own permission rules and cache, and never `"deny"`). Relative paths resolve against `cwd` (else root); paths outside the repo root are ignored.

### 4.3 Harness Wiring
Hook commands use `"${DEVKIT_PYTHON:-python3}"` so projects with a custom interpreter or `semver.provider` can override it.

- **Claude Code (`.claude/settings.json` → `hooks.PreToolUse`):**
  - `Edit|Write|MultiEdit|NotebookEdit` → `... "$CLAUDE_PROJECT_DIR/devkit/hooks.py" protected` (timeout `10s`)
  - `Bash` → `... "$CLAUDE_PROJECT_DIR/devkit/hooks.py" secrets data` (timeout `60s`, runs **before** `versions` and before any commit/push proceeds)
  - `Bash` → `... "$CLAUDE_PROJECT_DIR/devkit/hooks.py" versions` (timeout `120s`)
- **Antigravity (`.agents/hooks.json`, runs with `cwd = .agents/`):**
  - `devkit-protected-paths` (`write_file|edit_file|write_to_file|replace_file_content|multi_replace_file_content`) → `... ../devkit/hooks.py protected` (timeout `10s`)
  - `devkit-git-checks` (`run_command`) → `... ../devkit/hooks.py secrets data versions` (timeout `120s`, runs `secrets` and `data` first before `versions`)

### 4.4 Shell Command Detection
- `secrets` and `data`: detect `git add`, `git commit`, and `git push` (so they fire before committing or pushing, even if a commit happened outside the agent). For `git add`, split shell chains (`&&`, `||`, `;`, `|`, newlines), tokenise with shell quoting rules (fallback to whitespace on quoting error), skip git options (`-C <x>`, `-c <x>`), and extract arguments after `add`. Quoted commit messages containing `"git add"` must not trigger `git add` detection.
- `versions`: substring match for `git commit` or `git push`.

---

## 5. The Four Enforced Guardrail Rules

### Rule A: Protected Paths (`protected`)
- Matches repo-relative POSIX paths against `protected[].glob`, supporting `*`, `?`, recursive `**`/`**/`, trailing-slash directory prefixes (`migrations/` → `migrations/**`), and bare basename globs (`*.schema.json`).
- On first match, asks with: `Protected path <rel> (matches <glob>): <reason>` (default reason: `see AGENTS.md`).
- Scope: file-writing tools (hook) + `AGENTS.md` Mandate 1 (binds shell commands too). No CI test (approved edits are valid).

### Rule B: Content-Hashed Semantic Versioning (`devkit/semver.py` + `version-components` skill)
- **Components & Hashes:** Declared in `semver.components` plus optional `semver.provider` (`module:function`, overrides on clash).
  - **Component hash:** First 16 hex chars of SHA-256 over `name\0canonical_json(params)\0` + sorted repo-relative files under `paths + shared`, excluding `__pycache__`, `.git`, `.pytest_cache`, `.mypy_cache`, `node_modules`, `*.pyc`, `*.pyo`, `*.tmp`, `README.md`, `VERSIONS.json`, and `semver.unhashed`. Missing configured paths are an error.
  - **Group hash:** First 16 hex chars of SHA-256 over `<member>=<member_hash>` lines in declared order.
- **Maps (`VERSIONS.json`):** Atomic writes, 2-space indent, UTF-8, trailing newline. Oldest first. First entry is `1.0.0` (`initial`); subsequent entries bump by `major` / `minor` / `patch`. Group entries record `"components": {member: version}`.
- **Labels:** `label(name, params=None)` returns `"1.2.0"` or `'1.2.0+{"k":"v"}'` for overridden params (used by `eval_log.py`).
- **CLI (`python -m devkit.semver`):**
  - `status [--json]` — Per component/group: map path, current hash, mapped version or `UNMAPPED`, latest entry.
  - `files NAME` — Print repo-relative hashed file paths for `NAME` (one per line).
  - `add NAME LEVEL --reason "..."` — Append current hash; refuse duplicate hashes or unmapped group members.
  - `check [--against REF]` — Exit `1` on conflict markers or unmapped code; with `--against REF` also fail on stale/behind maps or unconfirmed carried levels.
  - `reconcile [--onto REF] [--from REF ...] [--dry-run]` — Multi-branch reconciliation: parses conflicted maps as the union of both sides (`ours` + `theirs`, ignoring diff3 base) plus `--from` refs (e.g. `ORIG_HEAD`); drops provisional entries if merged hash is already in `REF`, otherwise collapses provisional entries into one entry bumped from `REF`'s latest by the largest provisional level, setting `rebased: {onto, was, confirmed: false}`.
  - `confirm NAME [LEVEL] --reason "..." [--onto REF]` — Re-judges a carried level on a provisional rebased entry, renumbers subsequent provisional entries, updates member versions in provisional group entries, and resets affected groups' `confirmed` to `false`.
- **Hook (`versions`):** Runs `check` on `git commit`, and `check --against <base_ref>` on `git push` (falling back to `check` if `<base_ref>` doesn't exist locally).
- **CI Tests:** Every declared name is mapped; every `VERSIONS.json` sequence is well-formed; no `VERSIONS.json` is hashed.

### Rule C: No Data in Git (`devkit/data_policy.py` + `data-out-of-git` skill)
- **Classification (in order):**
  1. Size > `max_bytes` (default `1,000,000`) and not matching `allowed_large` → over size limit;
  2. Matches `allowed` or `allowed_large` → pass;
  3. Lower-cased name ends with a data extension (default: `.csv .tsv .jsonl .ndjson .gz .zip .tar .tgz .bz2 .xz .7z .parquet .feather .arrow .avro .orc .xlsx .xls .pdf .pkl .pickle .npy .npz .h5 .hdf5 .db .sqlite .log .bin`) → data file;
  4. Matches `name_patterns` → data file by name.
- **Grandfathered list:** `data_grandfathered.txt` exempts legacy tracked files; may only shrink.
- **CLI (`python -m devkit.data_policy`):** default (tracked files), `--staged` (staged blob sizes via single `git cat-file --batch-check`), `--would-add -- PATH...` (honours `.gitignore`, `-A`/`--all`), `--paths-only` (seeds grandfathered list).
- **Hook (`data`):** Checks `--would-add` on `git add`, `--staged` on `git commit`, and tracked files on `git push` (deduplicated), running before `versions` / commit / push.
- **CI Tests:** No tracked file breaks the rule; every grandfathered path is still tracked.

### Rule D: No Secrets / Credentials in Git (`devkit/secrets_policy.py`)
- **Classification (on text/small files, skipping `allowed` patterns like `.env.example` and synthetic test fixtures):**
  1. **Blocked filenames:** `.env`, `.env.*` (except `.env.example` / `.env.sample`), `*.pem`, `*.key`, `*.p12`, `*service*account*.json`, `id_rsa`, `id_ed25519`.
  2. **High-confidence stdlib regexes (line scan):**
     - Private key headers (`-----BEGIN (RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----`),
     - Cloud & AI provider keys (`AIza[0-9A-Za-z_-]{35}`, `sk-[A-Za-z0-9]{20,}`, `sk-ant-[A-Za-z0-9_-]+`, `AKIA[0-9A-Z]{16}`, `ghp_[A-Za-z0-9]{36}`, `xox[baprs]-[A-Za-z0-9-]+`),
     - Service-account JSON markers (`"type"\s*:\s*"service_account"` with `"private_key"`),
     - Plus any user-configured `secrets_policy.extra_patterns`.
  - **Zero secret leakage:** Violation messages report **only** `<path>:<line>: <rule_name>` — **never** print the matched secret value.
- **CLI (`python -m devkit.secrets_policy`):** default (tracked files), `--staged` (reads staged blobs via `git show :<path>`), `--would-add -- PATH...` (working tree files `git add` would stage). Exits `1` on findings, `0` when clean.
- **Hook (`secrets`):** Checks `--would-add` on `git add`, `--staged` on `git commit`, and tracked files on `git push`, running first before `versions` / commit / push. Reason: `Potential secret in git: <first 5 findings>[; and N more]. Remove credentials or use environment variables / secret manager.`
- **CI Test:** No tracked file matches `secrets_policy`.

---

## 6. Governance Templates & Skills

### 6.1 `AGENTS.md` Mandates (9 Numbered Mandates)
1. **Protected files** (no side-effect edits; confirm wording + ADR + separate commit).
2. **Concurrency** (multithreaded/async for bulk data processing, extraction, or API calls).
3. **Source control** (Conventional Commits, 1–2 sentences, no agent co-author trailers).
4. **Documentation maintenance** (check `README.md` and `docs/` for staleness before committing).
5. **ADR tracking** (`docs/ADR.md`, typed `Architecture` vs. `Data`, append-only, supersede rather than rewrite).
6. **Contributing hygiene** (no empty `__init__.py`; modular layout; docs out of `src/`).
7. **Semantic versions** (version changed components/groups in same commit; provisional branch entries; reconcile & confirm before push).
8. **No data in git** (use versioned object-storage prefixes + `DATA_MANIFEST.json` + sha256 fetch script; grandfathered list only shrinks).
9. **No secrets in git** (never commit credentials, `.env` files, private keys, or service-account JSONs; use env vars or a secret manager).

### 6.2 `docs/ADR.md` & `docs/OPEN_QUESTIONS.md`
- `docs/ADR.md` includes the `Architecture` vs. `Data` legend, standard format (`## ADR NNN: <Title>`, `Type`, `Date`, `Status`, `Context`, `Options Considered`, `Decision`, `Consequences`), and 5 seed ADRs (content-hashed semver, provisional branch reconciliation, no data in git, no secrets in git, three-layer dual-harness triad).
- `docs/OPEN_QUESTIONS.md` tracks unresolved questions (`OQ-NNN`) until they graduate to `docs/ADR.md`.

### 6.3 Guardrail Skills (Byte-Identical in `.claude/skills/` and `.agents/skills/`)
- `version-components` — Effect-based level judgement (`major`/`minor`/`patch`), diff-against-last-hash procedure, and merge/rebase `reconcile` + `confirm` workflow.
- `data-out-of-git` — Object-storage versioned-prefix layout, `DATA_MANIFEST.json` + sha256 fetch script pattern, synthetic fixtures, and shrinking grandfathered data.

**Skill Authoring Standards (upstream-compatible with `cloud-ai-fde/fde-skills`):**
- YAML frontmatter `name` matches the folder name; `description` is ≤1,024 characters and states what the skill does, when to load it, and when **not** to load it.
- Concise, active-voice imperative prose (ASD-STE100 style); no change history inside `SKILL.md`.
- Self-contained skill directories: never reference another skill's `references/` path; delegate to sibling skills by backticked skill name only.

---

## 7. Modular Dual-Harness Installer (`scripts/install.py`)

```text
python3 scripts/install.py --target <repo_dir> \
  --modules [all | governance | protected | semver | data-policy | secrets | pm ...] \
  --harnesses [claude | antigravity ...] [--force]
```

- **Non-destructive:** Always updates `devkit/` scripts and selected skills; never overwrites user-edited configs (`devkit.json`, `AGENTS.md`, `docs/ADR.md`, `docs/OPEN_QUESTIONS.md`, `tests/test_repo_policies.py`) unless `--force` is passed.
- **Skips `example/`** when installing into a target repo.
- **Idempotent hook merging:**
  - `.claude/settings.json`: preserves `$schema` and existing hooks; deduplicates `PreToolUse` entries by `(matcher, command)`.
  - `.agents/hooks.json`: preserves existing top-level named hook groups; adds/updates kit hook groups without duplicating.
- **Executable permissions:** Ensures `devkit/hooks.py` has `+x`.

---

## 8. Example, Acceptance Checks & Build Order

- **Example (`example/`):** `example/greeter/` (code + prompt + params), `example/farewell/` (code), group `app` with map in `example/`, `example/contract/` (protected + shared), all recorded at `1.0.0`, plus one tiny synthetic fixture in `tests/fixtures/` and `.env.example` in `allowed`.
- **Acceptance Checks (in scratch git repos via `DEVKIT_ROOT`):**
  1. **Semver:** hashing, exclusions (`README.md`, `VERSIONS.json`), `provider`, `files`, `status --json`, `add`, `label`, validator, full multi-branch conflict → `reconcile` → `check --against` fail → `confirm` → pass.
  2. **Data Policy:** size/extension/name/allowed/allowed_large/grandfathered classification, `--staged` blob sizes, `--would-add` with `.gitignore` and `-A`, `git add` arg extraction (including quoted messages and `git -C`).
  3. **Secrets Policy:** blocked filenames (`.env`, `*.pem`, service account JSON), regex detections, `.env.example` exemption, `--staged` & `--would-add`, and **verification that matched secret strings never appear in stdout/stderr**.
  4. **Hooks (subprocess, both harnesses):** `protected` (incl. `**`, trailing slash, basename, relative, notebook), `data`, `secrets`, `versions`, combined `versions data secrets` in Antigravity, Antigravity `"ask"` / `"force_ask"` (never `"allow"`), broken-config fail-safe ask, byte-identical skill trees, hook parity across harnesses.
  5. **Installer:** installs cleanly into an empty repo, running twice is idempotent with zero duplicate hooks, installed Antigravity hooks run cleanly with `cwd = <target>/.agents/`, and `example/` is not copied.
  6. **Repo Policies:** `tests/test_repo_policies.py` passes on the kit itself.

- **Build Order:**
  1. `devkit/config.py`
  2. `devkit/semver.py`
  3. `devkit/data_policy.py` & `devkit/secrets_policy.py`
  4. `devkit/hooks.py` + `.claude/settings.json` + `.agents/hooks.json`
  5. Guardrail skills (`version-components`, `data-out-of-git`) in both skill folders
  6. `AGENTS.md`, `docs/ADR.md`, `docs/OPEN_QUESTIONS.md` templates
  7. `scripts/install.py`
  8. `example/`, `tests/`, and `README.md`
