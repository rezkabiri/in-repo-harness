# Developer Workflow & AI-Engineering Toolkit — Clean-Room Specification

This document is a self-contained, domain-agnostic specification for building a modular developer-workflow and AI-agent governance toolkit. It is written so an AI coding agent (such as **Antigravity** or **Claude Code**) or an engineering team can reproduce the entire system—or any individual module—from scratch for any software project in any industry.

It contains **zero implementation code** and assumes **no proprietary infrastructure, cloud vendor, or business domain**.

---

## 1. Architecture & Design Principles

### 1.1 Modularity
Every capability is packaged as an independent module under `modules/<module-name>/` with its own README, configuration example, scripts/skills, harness hook snippets, and tests. Adopting projects may install all modules or pick any subset à la carte.

### 1.2 The Defense-in-Depth Triad
Every critical engineering rule is enforced through three complementary layers:
1. **Written Mandate (`AGENTS.md`)** — Human- and agent-readable policy loaded at conversation startup. Binds every AI agent regardless of tooling, including shell commands that bypass file-edit tools.
2. **Pre-Execution Agent Hook (`PreToolUse`)** — Deterministic script that intercepts risky tool invocations (editing protected files, running `git commit` or `git push`) and prompts the developer for confirmation with an actionable reason.
3. **Automated CI Test (`pytest` or equivalent)** — Enforces the exact same invariant in continuous integration so neither human developers nor agents can merge violations.

### 1.3 Zero External Runtime Dependencies (Core Workflow)
All Part I hooks, CLIs, and the installer must run on **Python 3.9+ standard library only** (`json`, `hashlib`, `fnmatch`, `re`, `subprocess`, `argparse`, `pathlib`, `datetime`, `os`, `sys`). Do not require `jq`, `pyyaml`, or a project virtual environment to execute hooks. Use `from __future__ import annotations` for Python 3.9 compatibility.

### 1.4 Dual-Harness Parity (Claude Code + Antigravity)
Every workflow artifact must work natively in both **Claude Code** and **Antigravity**:

| Capability | Claude Code | Antigravity |
| :--- | :--- | :--- |
| **Workspace Rules** | `AGENTS.md` | `AGENTS.md` (shared file) |
| **Skills** | `.claude/skills/<name>/SKILL.md` | `.agents/skills/<name>/SKILL.md` (identical Markdown + YAML frontmatter `name`, `description`) |
| **Hook Config** | `.claude/settings.json` (`hooks.PreToolUse`) | `.agents/hooks.json` (`{"<hook-name>": {"PreToolUse": [...]}}`) |
| **File-Edit Matchers** | `Edit\|Write\|MultiEdit\|NotebookEdit` | `edit_file\|write_file\|replace_file_content\|multi_replace_file_content\|write_to_file` |
| **Shell Matchers** | `Bash` | `run_command` |
| **Hook Working Dir** | Project root (`$CLAUDE_PROJECT_DIR`) | Directory containing `hooks.json` (`.agents/`, so relative paths use `../scripts/...`) |

#### Dual-Harness `PreToolUse` Stdin/Stdout Protocol
Each hook script auto-detects which harness invoked it by inspecting the JSON object received on `stdin`:

- **Antigravity** (detected when top-level key `"toolCall"` is present):
  - **Stdin fields:** `toolCall.name`, `toolCall.args` (file path in `Path` / `TargetFile` / `file_path`; shell command in `CommandLine` / `command`), `cwd`, `workspacePaths[0]`.
  - **Allow stdout:** `{"decision": "allow"}`
  - **Prompt-user stdout:** `{"decision": "force_ask", "reason": "<human-readable explanation>"}` (use `force_ask` rather than `ask` so cached "Always Allow" grants cannot silently bypass safety gates).
- **Claude Code** (detected when `"tool_input"` is present):
  - **Stdin fields:** `tool_name`, `tool_input` (`file_path` / `path` / `notebook_path` for file tools; `command` for `Bash`), `cwd` (plus `$CLAUDE_PROJECT_DIR` env var).
  - **Allow stdout:** empty output, exit code `0`.
  - **Prompt-user stdout:**
    ```json
    {
      "hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "ask",
        "permissionDecisionReason": "<human-readable explanation>"
      }
    }
    ```

---

## Part I — Developer Workflow & Agent Governance Modules

### Module 1: Repository Governance & Decision Tracking (`governance`)

Provides copy-and-customize templates that establish consistent multi-developer and multi-agent engineering discipline.

#### 1. `AGENTS.md.template`
A concise, numbered set of foundational mandates (kept well under 24 KB so it fits comfortably in rule context budgets):
1. **Protected Files:** Never modify files matching protected contract globs unless the developer explicitly requested it. Stop, state what must change and why, confirm exact wording, never bundle with unrelated changes, and record an ADR.
2. **Concurrency:** Always use multithreaded or asynchronous concurrency for bulk data processing, file extraction, or external API interactions.
3. **Source Control:** Enforce Conventional Commits (`<type>[optional scope]: <description>`, 1–2 sentences, no agent co-author attribution).
4. **Documentation Maintenance:** Before staging/committing, check `README.md` files (root and subdirectories) and `docs/` for staleness and update them in the same change.
5. **ADR Tracking:** Record significant Option A vs. Option B design decisions in `docs/ADR.md` with date, context, options considered, decision, rationale, and a mandatory **Type** tag (`Architecture` vs. `Data`).
6. **Contributing Hygiene:** Avoid empty `__init__.py` files unless required by packaging; keep code modular and keep research/design docs out of source code directories.
7. **Semantic Component Versioning:** Version changed components and groups before committing; treat branch entries as provisional; reconcile and confirm carried levels before pushing.

#### 2. `docs/ADR.md.template`
A single append-only Architecture Decision Record log with a two-type legend at the top:
- **`Architecture`:** How the system, pipeline, or tooling is built; external output contracts do not change.
- **`Data`:** What outputs contain, how inputs map into them, or changes to schemas, contracts, and business rules.

Each entry uses a consistent heading (`## ADR NNN: <Title>`), metadata block (`Type`, `Date`, `Status`), and sections (`Context`, `Options Considered`, `Decision`, `Rationale`).

#### 3. `docs/OPEN_QUESTIONS.md.template`
A living tracker for unresolved technical/product questions (`Raised`, `Owner`, `Status`, `Context`, `Options`). Once resolved, significant decisions graduate to `docs/ADR.md`.

---

### Module 2: Protected-Files Guard (`protected-files`)

A config-driven `PreToolUse` hook preventing accidental edits to high-impact contract files (JSON schemas, protobufs, API specs, database migrations, etc.).

#### Configuration Schema (`protected_files.json`)
```json
{
  "rules": [
    {
      "glob": "src/*/schemas/**",
      "reason": "Public output contract: validators and downstream consumers depend on it. Confirm exact wording with the developer first and record an ADR."
    }
  ]
}
```

#### Behavioral Requirements
1. **Config discovery:** Accept `--config <path>`, fallback to `$PROTECTED_FILES_CONFIG`, fallback to `<repo_root>/protected_files.json`. If no config exists, allow all edits silently.
2. **Path normalization:** Resolve the target file path against the repository root (determined from harness payload `cwd`/`workspacePaths[0]`, `$CLAUDE_PROJECT_DIR`, or `git rev-parse --show-toplevel`) into a repo-relative POSIX path. Ignore paths outside the repository root.
3. **Glob matching:** Support standard POSIX globs (`*`, `?`), recursive multi-directory globs (`**`, `**/`), trailing-slash directory prefixes (e.g., `migrations/` matches `migrations/**`), and bare basename globs (e.g., `*.schema.json`).
4. **Response:** On the first matching rule, emit the harness-appropriate confirmation request containing the rule's `reason`. On no match, emit the harness-appropriate allow response.

#### Acceptance Tests
- Claude Code payload editing a matching path returns `permissionDecision: "ask"` with the configured reason; non-matching path returns empty output.
- Antigravity payload editing a matching path returns `{"decision": "force_ask", "reason": "..."}`; non-matching path returns `{"decision": "allow"}`.
- End-to-end CLI invocation reading JSON from `stdin` and writing JSON to `stdout` exits `0`.

---

### Module 3: Content-Hashed Semantic Versioning & Multi-Branch Reconciliation (`semver-components`)

Maps deterministic content hashes of components (code, prompts, schemas, default parameters) to human-readable `MAJOR.MINOR.PATCH` versions stored in append-only `VERSIONS.json` files—solving both artifact provenance and multi-developer branch conflicts.

#### 3.1 Configuration Schema (`semver.config.json`)
```json
{
  "base_ref": "origin/main",
  "shared": ["src/my_pkg/schemas"],
  "unhashed": ["README.md", "VERSIONS.json"],
  "components": {
    "ingester": {
      "paths": ["src/my_pkg/ingester"],
      "params": {"mode": "strict", "batch_size": 100},
      "map": "src/my_pkg/ingester/VERSIONS.json"
    },
    "formatter": {
      "paths": ["src/my_pkg/formatter"],
      "params": {"encoding": "utf-8"}
    }
  },
  "groups": {
    "app": {
      "components": ["ingester", "formatter"],
      "map": "src/my_pkg/VERSIONS.json"
    }
  }
}
```
- If `map` is omitted on a component, default to `<first_path_dir>/VERSIONS.json`. If `map` names a directory (no `.json` suffix), append `/VERSIONS.json`.
- Component names and group names must be disjoint; every group must reference at least one declared component.

#### 3.2 Hashing Specification
- **Component hash:** 16 lowercase hex characters of `SHA-256` over:
  1. `"<component_name>\0<canonical_json_default_params>\0"` (JSON with `sort_keys=True` and compact separators `(",", ":")`).
  2. For every file under `component.paths + config.shared`, sorted by repo-relative POSIX path, excluding `__pycache__`, `.git`, `.pytest_cache`, `*.pyc`, `*.pyo`, `*.tmp`, and any filename/path matching `config.unhashed` (which always includes `README.md` and `VERSIONS.json`):
     `"<rel_posix_path>\0<byte_length>\0"` followed by raw file bytes.
- **Group hash:** 16 lowercase hex characters of `SHA-256` over `"<member>=<member_hash>"` lines joined by `"\n"` in the group's declared component order.
- **Invariant:** Recording a version in `VERSIONS.json` or editing `README.md` must never alter any component's hash.

#### 3.3 `VERSIONS.json` Entry Schema
Each `VERSIONS.json` maps `<name>` to an append-only list of entries (oldest first):
```json
{
  "ingester": [
    {
      "version": "1.0.0",
      "hash": "a1b2c3d4e5f60718",
      "level": "initial",
      "date": "2025-01-10",
      "reason": "Initial tracked version."
    },
    {
      "version": "1.1.0",
      "hash": "9f8e7d6c5b4a3210",
      "level": "minor",
      "date": "2025-01-15",
      "reason": "Strict mode now rejects malformed timestamps."
    }
  ]
}
```
- Group entries additionally include `"components": {"ingester": "1.1.0", "formatter": "1.0.0"}`.
- Entries produced by `reconcile` additionally include:
  ```json
  "rebased": {
    "onto": "origin/main",
    "was": [{"version": "1.0.1", "hash": "deadbeef01234567"}],
    "confirmed": false
  }
  ```
  After `confirm` runs, `"confirmed"` becomes `{"by": "<git user>", "date": "YYYY-MM-DD", "carried": "<previous level>", "reason": "<diff verdict>"}`.

#### 3.4 Multi-Branch Provisional Versioning Protocol
1. **Immutability:** Entries already present on `base_ref` (e.g., `origin/main`) are **final** and must never be edited or deleted. Entries existing only on the current branch are **provisional**.
2. **Conflict Detection:** `read_map()` must refuse any `VERSIONS.json` containing git conflict markers (`<<<<<<<`, `|||||||`, `=======`, `>>>>>>>`). `parse_sides()` parses a conflicted file into its two sides (`ours` and `theirs`), and `union()` combines entries by first appearance keyed on `hash`.
3. **Staleness Detection (`behind` / `stale`):** A branch's map for `<name>` is stale relative to `onto` if it has provisional entries AND either the branch's prefix does not match `onto`'s hashes in order, or the first provisional entry's version does not equal `bump(onto[-1].version, first.level)`.
4. **Reconciliation (`reconcile --onto REF [--from REF ...] [--dry-run]`):**
   - Collects `onto`'s map and the union of the working tree's sides plus any extra `--from` refs (e.g., `ORIG_HEAD` after a rebase that took `onto`'s side).
   - Processes components first, then groups (so group entries pick up renumbered member versions).
   - For each stale name:
     - If the current working tree's `code_hash(name)` already exists in `onto`, **drop** the branch's provisional entries (`action: "dropped"`).
     - Otherwise, collapse all provisional entries into **one** new entry appended after `onto`'s entries, bumped from `onto`'s latest version by the **highest severity level** (`major > minor > patch`) recorded on the branch, joining deduplicated reasons with `"; "`, and setting `"rebased": {"onto": ..., "was": [...], "confirmed": false}` (`action: "rebased"`).
   - Writes atomically via temp file + rename.
5. **Post-Merge Level Confirmation (`confirm NAME [LEVEL] --reason "..." [--onto REF]`):**
   - Required because a level judged against an old base may be wrong once both branches' changes meet (e.g., a `patch` reorder interacts with a merged feature to alter outputs, becoming `minor`).
   - Refuses if the map still needs reconciling, if `NAME` has no provisional `rebased` entry, if `onto` already contains that entry, or if `--reason` is empty.
   - Keeps the carried level if `LEVEL` is omitted, or overrides it with `LEVEL`, renumbering that entry and any subsequent provisional entries for `NAME`.
   - If `NAME`'s version number changed, updates `components[NAME]` on every provisional entry of every group containing `NAME`, and resets that group's `rebased.confirmed = false` so the group must be re-confirmed last.
   - An unconfirmed entry that has already reached `onto` is final and not reported by `unconfirmed(onto)`.

#### 3.5 CLI Specification (`semver.py`)
Global flag: `--config PATH` (or `$SEMVER_CONFIG`, or upward search for `semver.config.json`).
- `status [--json]` — Show each component/group's hash, mapped version (or `UNMAPPED`), latest version, and map path.
- `files NAME` — Print every repo-relative file hashed for `NAME` (one per line, for easy piping to `git diff`).
- `check [--against REF]` — Exit `1` if any map has conflict markers or any component/group is unmapped. With `--against REF`, also exit `1` if any map is `stale(REF)` or has `unconfirmed(REF)` provisional entries.
- `add NAME LEVEL --reason "..."` — Append current hash as next version (`initial` → `1.0.0` for first entry; `major`/`minor`/`patch` thereafter). Refuse duplicate hashes or unmapped group members.
- `reconcile [--onto REF] [--from REF ...] [--dry-run]` — Reconcile provisional entries onto `REF`.
- `confirm NAME [LEVEL] --reason "..." [--onto REF]` — Confirm or adjust a carried level on a provisional rebased entry.
- Library helper `label(name, params=None)` — Returns `"1.2.0"` if `params` match defaults, or `'1.2.0+{"k":"v"}'` listing only overridden params.

#### 3.6 Commit/Push `PreToolUse` Hook (`check_versions.py`)
- Intercepts shell commands (`Bash` in Claude Code, `run_command` in Antigravity).
- Ignores any command not containing `git commit` or `git push`.
- For `git commit`: runs `semver.py check`.
- For `git push`: runs `semver.py check --against <base_ref>` (falling back to plain `check` if `<base_ref>` does not exist locally).
- On non-zero exit, returns `ask` / `force_ask` with the last line of stderr/stdout and a prompt to run the `version-components` skill.

#### 3.7 `version-components` Skill Specification (`SKILL.md`)
- **Frontmatter:** `name: version-components`, `description` covering unmapped code, version bumping, commit/push hook failures, and `VERSIONS.json` merge/rebase conflicts.
- **Core Rule:** *Judge the change by what it does to the component's output, never by how big the diff is.* A one-word config/prompt edit can be `minor`; a 300-line behavior-preserving refactor is `patch`. When evidence is ambiguous, ask the developer rather than guess.
- **Level Table:**
  - `major`: Output contract or its meaning changes (schema field added/removed/renamed/reinterpreted, changed output file set, changed status semantics).
  - `minor`: Outputs are expected to change within the existing contract (logic, prompts, model/params, rubrics, behavior-changing bug fixes).
  - `patch`: No output change is intended (refactors, comments, imports, or untouched component sharing a hashed directory).
- **Normal Procedure:** (1) `status --json` → (2) locate latest version's commit via `git log -S'<hash>'`, list files via `semver.py files <name>`, diff against working tree → (3) judge each unmapped component independently (shared edits may unmap many components where only one is `minor` and the rest are `patch`) → (4) verify protected-file `major` changes had explicit developer approval → (5) judge groups last by end-to-end impact → (6) record via `semver.py add` (never hand-edit `VERSIONS.json`) → (7) verify with `check --against` and tests, then report a summary table.
- **Merge/Rebase Procedure:** (1) Resolve code conflicts first → (2) `git fetch origin`, preview with `reconcile --onto <base_ref> --dry-run`, then run `reconcile` (using `--from ORIG_HEAD` if a rebase discarded branch map entries) → (3) diff each rebased component against `<base_ref>`'s latest code and run `confirm` (components before groups) → (4) verify and stage maps.

#### 3.8 CI Test Template (`test_repo_versions.py.template`)
Three tests to copy into any adopting repo's test suite:
1. Every declared component and group has a semantic version for its current working-tree hash.
2. Every `VERSIONS.json` sequence is well-formed (starts at `1.0.0`/`initial`, every bump matches its declared level, no duplicate hashes, group entries name all members).
3. No `VERSIONS.json` file is included in any component's hashed file list.

---

### Module 4: Meeting Notes → Action Checklist Skill (`meeting-notes-todo`)

A standalone agent skill (identical `SKILL.md` for Claude Code and Antigravity) that turns raw or AI-generated meeting notes, call summaries, or transcripts into a concise, repo-grounded Markdown checklist.

#### Core Rule
**Distil, do not design.** State clearly what was agreed—never propose an architecture, recommend an option, or sketch an implementation. If the notes leave a choice open ("Alex suggested option A or option B"), record the choice as open with the options as stated in the notes, then stop.

#### 7-Step Procedure
1. **Read the entire file first:** Auto-generated notes repeat topics across multiple registers (Summary, Detailed Notes, Next Steps); each drops details the others keep. Never just reformat "Next Steps." Verify the file is non-empty before proceeding.
2. **Merge scattered mentions:** Combine *what is wrong* (summary), *why and what was considered* (details), and *what to do* (next steps) into a single checklist item.
3. **Reconcile contradictions explicitly:** If the notes state a requirement in two conflicting ways, state the resolution plainly with a brief parenthetical noting the discrepancy—never silently pick one. If the two readings imply materially different work, ask in step 6.
4. **Ground every item in the repository:** Cite concrete paths—existing entries in `docs/OPEN_QUESTIONS.md`, relevant ADRs in `docs/ADR.md`, existing benchmarks/analyses, and the source files holding the behavior.
5. **Separate Agreed vs. Implied items (never blend them):**
   - Section 1: Agreed items, grouped by theme, honoring any ordering explicitly stated in the notes.
   - Section 2: **"Implied by the notes, not stated in the meeting"** — downstream consequences nobody raised (e.g., an owed superseding ADR), explicitly marked as needing a decision.
   - Add obvious prerequisite/verification sub-tasks as nested children (stating *what* must happen, e.g., "Measure latency impact on the benchmark suite", never *how* to build it, e.g., "Replace the cache with Redis").
6. **Ask one focused clarifying round before writing:** Ask only about ambiguities, scope (owners, stale past-date items, derived items), or uncertain reconciliations—never ask design questions. Keep stale items visible by default so they can be consciously dropped or closed.
7. **Write `<source-stem>-todo.md` beside the source file:** Include non-YAML header metadata (link to source, attendees, date, AI-generated disclaimer if applicable, scope, stated ordering), `- [ ]` checkboxes nested at most one level with bolded imperatives, and a closing table of related repository files.

---

### Module 5: Modular Dual-Harness Installer (`scripts/install.py`)

A zero-dependency CLI to install any subset of modules into a target repository for `claude`, `antigravity`, or both.

#### CLI Signature
```text
python3 scripts/install.py --target <repo_dir> --modules [all | governance | protected-files | semver-components | meeting-notes-todo ...] --harnesses [claude | antigravity ...] [--force]
```

#### Behavioral Requirements
1. **Non-destructive config installation:** Always update executable hook/CLI scripts and skills; never overwrite existing user-edited configs (`AGENTS.md`, `docs/ADR.md`, `protected_files.json`, `semver.config.json`, `tests/test_repo_versions.py`) unless `--force` is passed.
2. **Idempotent JSON hook merging:**
   - For `.claude/settings.json`: preserve `$schema` and all existing hooks; deduplicate by `(matcher, command)` before appending new `PreToolUse` handlers.
   - For `.agents/hooks.json`: preserve all existing top-level hook groups; add each new named hook group only if its key is absent.
3. **Executable bits:** Ensure installed Python scripts have `+x` permissions.
4. **Verification test:** Confirm installing twice produces identical output without duplicates, and confirm installed Antigravity hooks execute cleanly when invoked with `cwd = <target>/.agents/`.

---

## Part II — Reusable AI / LLM Pipeline Engineering Specifications

These modules are optional and intended for projects that build LLM agents, automated evaluators, or multi-step AI pipelines. They are completely vendor- and domain-agnostic.

### Module 6: Single-Source Rules Engine & Bidirectional Traceability (`rules-engine`)

Prevents drift between what an AI agent is instructed to do, what automated evaluators/judges grade it against, and what project documentation claims.

#### 6.1 Rule Definition Schema (`rules/<category>/<topic>.yaml`)
Each business/behavior rule is authored once under a dotted ID (`<topic>.<rule_name>`):
- `adrs`: list of ADR numbers that established the rule.
- `fields`: list of output-schema dotted paths governed by this rule (using `*` for array items or map values).
- `checked_by`: list of verifier identifiers (e.g., `judge:<criterion>`, `scorer:<check>`, or `[unchecked]`).
- `scope`: optional context filter map (e.g., `{"locale": ["ja", "ko"]}` or `{"input_type": "v2"}`); omitted means universal.
- `extends` / `replaces`: optional ID of a general rule that this scoped rule appends to or overrides when in scope.
- `one_sided`: optional `"agent"` or `"evaluator"` when a rule is intentionally present on only one side.
- `conflict`: optional reference to a conflict-tracking doc when sides temporarily disagree.
- `texts`: map of audience slot → string (or list of strings for split placement), e.g., `agent`, `pass_1`, `pass_2`, `schema_description`, `evaluator`, `rubric: {criterion: text}`.

#### 6.2 Template Rendering Contract
- Prompts and rubrics contain placeholders `{{rule:<id>}}` (or `{{rule:<id>#n}}` for the `n`-th part of a multi-part rule).
- `render(template, audience_slot, context)`:
  1. Resolves active rules for `context` (applying `scope`, `extends`, and `replaces`).
  2. Substitutes each placeholder while preserving the leading indentation of the placeholder line across all continuation lines of the rule text.
  3. Fails loudly on unknown rule IDs, missing parts, or unrendered placeholders.

#### 6.3 Bidirectional Traceability & Auto-Generated Docs
- **CI Invariants:**
  1. Every rule's `fields` must exist in the canonical output schema.
  2. Every rule's `checked_by` entry must reference a real deterministic scorer or rubric criterion.
  3. Every rubric criterion must be referenced by at least one rule (no orphan eval criteria).
  4. Any rule lacking either the `agent` or `evaluator` side must explicitly declare `one_sided` or `conflict`.
- **Generated Documentation Table:** A CLI (`traceability --write`) renders a Markdown summary table (`Rule | Fields | Audiences | Checked by | ADRs | Scope | Conflict`) between markers `<!-- rules:begin -->` and `<!-- rules:end -->` in a project design/goals doc. A CI test compares the doc's section against the freshly generated table and fails if stale.

---

### Module 7: Deterministic Request-Capture Regression Harness (`prompt-capture`)

Proves that refactors, dependency upgrades, or template restructures leave outbound LLM requests byte-identical and step outputs unchanged—without making live network calls or incurring API cost.

#### Architecture & Artifacts
1. **Transport-Layer Recorder/Replayer:** Wraps the project's actual LLM SDK client by replacing only its HTTP transport layer. Records the exact serialized request payload (model, system instruction, user prompt, response schema, tool definitions, generation config) and returns a deterministic canned response keyed by `(fixture_id, request_index_or_hash)`.
2. **Fixture Set (`fixtures/<case_id>/`):** Small, curated set of representative inputs covering key code paths and edge cases.
3. **Two-Tier Pinning:**
   - `baseline_requests.json`: per fixture, the ordered list of SHA-256 hashes of every outbound request. Pins exact request bytes across refactors.
   - `golden/`: per fixture, full serialized requests and final step outputs. Catches unintended changes in post-processing, deterministic validators, or formatting.
4. **CLI & CI Gate:**
   - `--write <dir>`: regenerate golden files when an output change is intentional.
   - `--write-baseline <file>`: re-pin baseline request hashes after an intentional prompt/model change.
   - `test_prompt_capture`: runs all fixtures offline and fails on any request hash mismatch or golden diff.
5. **Synergy with `semver-components`:** Passing `prompt-capture` provides objective evidence that a refactor warrants a `patch` bump rather than `minor`.

---

### Module 8: Static Prompt Surface Extraction & Diffing (`prompt-surface`)

File-level hashes change whenever code is refactored or moved, and cannot show what a model was actually told for a given runtime context. The prompt surface extracts every static prompt/schema fragment per context.

#### Specification
1. **Placeholder Convention:** Render every step's system instruction, user prompt template, and response schema using the exact same assembly functions the production code calls, substituting per-item runtime inputs with visible named placeholders (e.g., `⟪document⟫`, `⟪metadata⟫`).
2. **Context Matrix:** Generate a map `{part_name: rendered_text_or_json}` for each discrete runtime context (e.g., per locale or per mode), and compute a SHA-256 digest per part.
3. **CLI Interface:**
   - `prompt_surface <step> --context <ctx>`: print every rendered part for inspection.
   - `prompt_surface <step> --hashes`: print per-context SHA-256 digests (suitable for stamping onto run provenance metadata).
   - `prompt_surface <step> --diff <ctx_a> <ctx_b>`: unified diff between two contexts.
4. **CI Consistency Check:** Verify that every recorded request in `prompt-capture`'s golden files matches the step's extracted prompt surface (preventing drift between the surface extractor and live code).

---

### Module 9: Adaptive Concurrency Limiting & Per-Call HTTP Telemetry (`api-resilience`)

Standardizes rate-limit handling and cost/latency observability across concurrent LLM or external API workloads.

#### 9.1 AIMD Adaptive Concurrency Limiter
A thread-safe, in-process congestion controller modeled on TCP AIMD (Additive Increase / Multiplicative Decrease):
- **Slot lifecycle:** Wrap every outbound API call with `acquire()` before the call (and across any SDK retries/backoff sleeps) and `release()` in a `finally` block, recording wait time (`limiter_wait_sec`).
- **Feedback hook (attached to HTTP client response events, covering retried attempts):**
  - On HTTP `429` (rate limit): halve the concurrency cap (`cap = max(min_cap, min(cap, in_flight) * factor)`), rate-limited by a cooldown window (e.g., `5.0s`) so a single simultaneous burst of 429s counts as one congestion signal rather than collapsing the cap to `min_cap`.
  - On HTTP `200`: increase cap additively by `increase / cap` (roughly `+1` per full round of successful requests), clamped to `max_cap`.
- **Configuration via environment variables:** `API_LIMITER` (`0`/`1`), `API_LIMITER_MAX` (default high, e.g., `256`, so it stays idle until throttling occurs), `API_LIMITER_MIN` (e.g., `4`).

#### 9.2 Per-Call & Process-Wide HTTP Telemetry (`Tally`)
- Attach request/response hooks to the underlying HTTP client so even SDK-internal retries (`408`, `429`, `5xx`) are counted accurately.
- Track per `Tally` instance:
  - `calls`, `status` (counts by HTTP status code), `throttled` (`429` count), `latency_sec`, `max_latency_sec`.
  - `tokens` (input, output, cached, reasoning), broken down by `tokens_by_model` and `tokens_by_call` (caller label → model → token counts).
  - `backoff_sec` (time spent sleeping between retryable status and next attempt on the same thread) and `limiter_wait_sec`.
- Support both a global process-wide total and scoped context managers (`with tally() as t:`) using thread-local / `contextvars` stacks, plus a `carry(fn)` wrapper so work submitted to thread pools attributes metrics back to the spawning scope.

---

## Implementation Roadmap for a Receiving Agent

If you are an AI agent asked to implement this specification in a new repository:

1. **Start with Part I (Modules 1–5):**
   - Implement `modules/governance/`, `modules/protected-files/`, `modules/semver-components/`, `modules/meeting-notes-todo/`, and `scripts/install.py` using Python 3.9+ standard library only.
   - Ensure every hook script auto-detects both Claude Code (`tool_input`) and Antigravity (`toolCall`) JSON payloads.
   - Write unit and integration tests covering glob matching, semver hashing/bumping/conflict-parsing/reconcile/confirm, both harness hook protocols, and idempotent installation (including running Antigravity hooks with `cwd = .agents/`).
2. **Add Part II modules as needed (Modules 6–9):**
   - Implement only the AI/LLM engineering modules relevant to the target project, wiring `prompt-capture` into CI and linking it to `version-components` as `PATCH` evidence.
3. **Verify the Triad end-to-end:**
   - Run all module tests, run `scripts/install.py` into a temporary git repository, exercise `semver.py` through a simulated multi-branch conflict + `reconcile` + `confirm`, and verify both Claude Code and Antigravity hooks trigger on protected edits and unmapped commits.
