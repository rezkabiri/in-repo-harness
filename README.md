# In-Repo Harness (`in-repo-harness`)

## Why This Is Needed

Forward-Deployed Engineering (FDE) teams increasingly build production software and AI pipelines in a **multi-developer, multi-harness vibe-coding environment**:

- **Multiple builders on the same repo, using different AI coding harnesses** (e.g., some engineers use **Claude Code**, others use **Antigravity**, often on parallel branches).
- **Multiple stakeholders whose requirements evolve every week** across new edge cases, customer exceptions, and shifting definitions.
- **Fast AI-accelerated execution**, where coding agents can edit dozens of files in seconds—making it dangerously easy for two silent failures to creep in:
  1. **Requirement-to-Implementation Drift:** What stakeholders asked for in Tuesday's call diverges from what was implemented, what edge cases were preserved, what earlier ADRs decided, and what the latest eval run actually measured.
  2. **SDLC & MDLC Guardrail Breakdown:** Agents casually edit shared output contracts as a "helpful side effect," stage customer `.csv`/`.pdf` datasets or `.env` secrets with `git add -A`, or merge parallel branches with conflicting or mis-leveled component versions.

Written instructions alone get forgotten deep in a long context window, and catching mistakes in CI is often too late. Teams need an **in-repo harness** that keeps everyone aligned like a **rockstar PM/TPM** while enforcing **deterministic developer guardrails** across every coding agent.

---

## What It Is

`in-repo-harness` is a **portable, zero-dependency, dual-harness toolkit** of **agent skills, repository rules, `PreToolUse` hooks, and Python stdlib CLIs** designed to be dropped into any repository in any industry. It combines two tightly integrated layers:

1. **Developer Guardrails & MDLC Layer** — Enforces four core invariants (**Protected Paths**, **Content-Hashed Semantic Versioning**, **No Data in Git**, and **No Secrets in Git**) through a Three-Layer Defense-in-Depth Triad (`AGENTS.md` mandate + dual-harness `PreToolUse` hook + CI test).
2. **Self-Evolving In-Repo PM/TPM Layer** — Manages stakeholder asks, requirements, edge cases, ADRs, drift audits, milestone eval trajectories, and sync pre-reads directly inside the repo. It starts lean on Day 1 and evolves progressively (Stages 1 → 4) as the project matures.

Key architectural traits:
- **Zero external runtime dependencies:** All tools, hooks, and tests run on **Python 3.9+ standard library only** plus `git` (no `jq`, no `pyyaml`, no third-party packages).
- **One root configuration:** [`devkit.json`](devkit.json) drives every guardrail and PM/TPM setting (omitting a section disables that rule cleanly; keys starting with `_` are comments).
- **One unified hook entry point:** [`devkit/hooks.py`](devkit/hooks.py) serves both Claude Code and Antigravity, normalizing events and replying in each harness's native protocol.
- **Two-layer self-evolution:** A static, industry-agnostic backbone of skills and tools pairs with repo-local evolving state (`devkit.json` + `docs/PM_CONTEXT.md`) that only upgrades when real triggers fire and an engineer approves.

---

## How It Works

### End-to-End Lifecycle: From Stakeholder Meeting to Shipped App

This sequence shows how an FDE and an AI coding agent use the skills and guardrails together across a full iteration—from uploading raw meeting notes to shipping verified, versioned code and walking into the next stakeholder sync:

```mermaid
sequenceDiagram
    actor SH as Stakeholder
    actor FDE as FDE Builder
    participant Agent as AI Coding Agent (Claude Code / Antigravity)
    participant Hook as devkit/hooks.py (PreToolUse)
    participant Repo as Repo State (docs/, pm/graph.json, VERSIONS.json, EVAL_LOG.jsonl)

    SH->>FDE: Weekly sync (new asks, edge cases, feedback)
    FDE->>Agent: Upload raw meeting notes / transcript
    Agent->>Repo: Run meeting-notes-todo (distil Agreed vs Implied, no design)
    Agent-->>FDE: Present <meeting>-todo.md for review
    FDE->>Agent: Fill in transcript gaps & approve reconciliation

    Agent->>Repo: Run pm-reconcile (walk pm/graph.json for conflicts/supersedes)
    Repo-->>Agent: Updated REQUIREMENTS.md, EDGE_CASES.md, ADR.md, OPEN_QUESTIONS.md + pm/graph.json

    FDE->>Agent: "Let's implement REQ-004"
    Agent->>Repo: Run pm-frame-build (query blast radius, active ECs, protected paths)
    Agent-->>FDE: Ephemeral 5-Point Build Brief (Target, Must-Not-Regress, Semver Impact, Acceptance, Non-Goals)

    FDE->>Agent: Approve brief & vibe-code implementation
    Agent->>Hook: Edit files / run git add, commit, push
    Hook-->>FDE: Prompt on protected paths, secrets, data files, or unmapped semver
    FDE->>Agent: Approve / fix violations & run version-components (semver add)
    Agent->>Repo: Commit code + updated VERSIONS.json

    FDE->>Agent: Verify alignment & benchmark milestone
    Agent->>Repo: Run pm-audit-drift (read-only code vs REQ/EC gap table)
    Agent->>Repo: Run pm-eval-track (stamp semver + dataset manifest into EVAL_LOG.jsonl)

    FDE->>Agent: Prepare for next stakeholder sync
    Agent->>Repo: Run pm-sync-brief (minor/major versions + graph + eval deltas)
    Agent-->>FDE: Ephemeral 4-Section Sync Brief (Outcomes, Evals, Decisions Needed, Risks)
    FDE->>SH: Present grounded update & resolve open questions
```

### Multi-FDE, Multi-Harness Parallel Collaboration

When two FDEs work on the same repository concurrently using **different coding harnesses** (Claude Code and Antigravity), both harnesses share the exact same mandates, skills, hooks, and multi-branch reconciliation protocol:

```mermaid
sequenceDiagram
    actor FDE1 as FDE 1 (Claude Code)
    actor FDE2 as FDE 2 (Antigravity)
    participant Hook as devkit/hooks.py
    participant Git as Shared Repo (origin/main)

    par Branch A (Feature / Prompt Change)
        FDE1->>Hook: Edit contract or commit code
        Hook-->>FDE1: Claude Code PreToolUse ask (protected / secrets / data / versions)
        FDE1->>Git: Record provisional 1.1.0 (minor) & merge to origin/main
    and Branch B (Refactor / Bug Fix)
        FDE2->>Hook: Edit files or run git add / commit
        Hook-->>FDE2: Antigravity PreToolUse force_ask (or safe "ask" pass)
        FDE2->>Git: Record provisional 1.0.1 (patch)
    end

    FDE2->>Git: Merge or rebase onto origin/main (VERSIONS.json conflict)
    FDE2->>Git: Run devkit.semver reconcile (renumbers to 1.1.1, confirmed: false)
    FDE2->>Hook: Attempt git push
    Hook-->>FDE2: Push check fails (unconfirmed carried level)
    FDE2->>Git: Diff against origin/main & run devkit.semver confirm
    FDE2->>Git: Push succeeds & CI (test_repo_policies.py) passes
```

---

## 1. The Defense-in-Depth Triad & Dual-Harness Parity

### Four Enforced Rules × Three Defense Layers

Every guardrail is enforced across three complementary layers so that neither an agent slip nor a manual shell shortcut silently breaks repository invariants:

| Rule | Layer 1: Mandate ([`AGENTS.md`](AGENTS.md)) | Layer 2: `PreToolUse` Hook ([`devkit/hooks.py`](devkit/hooks.py)) | Layer 3: Automated CI Test (`tests/test_repo_policies.py`) |
| :--- | :--- | :--- | :--- |
| **A. Protected Paths** | **Mandate 1:** Never edit contracts/schemas as a side effect; confirm exact wording, separate commit, record ADR. | `protected` — fires on file-writing tools when a path matches `protected[].glob`. | *(None — developer-approved edits to protected files are valid.)* |
| **B. Content-Hashed Semver** | **Mandate 7:** Version every changed component & group in `VERSIONS.json` in the same commit; reconcile & confirm on merge. | `versions` — runs `semver check` on `git commit` and `semver check --against <base_ref>` on `git push`. | Verifies every declared component/group is mapped, every `VERSIONS.json` sequence is well-formed, and no `VERSIONS.json` is hashed. |
| **C. No Data in Git** | **Mandate 8:** Keep datasets, docs, outputs, and files `> max_bytes` out of git; use versioned object storage + `DATA_MANIFEST.json`. | `data` — checks `--would-add` on `git add`, `--staged` on `git commit`, and tracked files on `git push`. | Verifies no tracked file breaks `data_policy` and every grandfathered entry in `data_grandfathered.txt` is still tracked (list may only shrink). |
| **D. No Secrets in Git** | **Mandate 9:** Never commit `.env` files, private keys, API tokens, or service-account JSONs; use env vars or a secret manager. | `secrets` — scans `--would-add` on `git add`, `--staged` on `git commit`, and tracked files on `git push` (never prints matched secret values). | Verifies no tracked file matches `secrets_policy` blocked filenames or high-confidence secret regexes. |

> **Hook Safety Invariant:** Hooks **ask, never block, and never silently allow**. On any internal error or broken config, `devkit/hooks.py` always returns an *ask* decision with the error message as the reason—never silently passing and never wedging the session.

### Dual-Harness Parity (Claude Code vs. Antigravity)

| Capability | Claude Code | Antigravity |
| :--- | :--- | :--- |
| **Governance Mandates** | [`AGENTS.md`](AGENTS.md) | [`AGENTS.md`](AGENTS.md) |
| **Skills Directory** | `.claude/skills/<name>/SKILL.md` | `.agents/skills/<name>/SKILL.md` *(byte-identical copy; enforced by tests)* |
| **Hook Config File** | [`.claude/settings.json`](.claude/settings.json) (`$CLAUDE_PROJECT_DIR` set) | [`.agents/hooks.json`](.agents/hooks.json) *(runs with `cwd = .agents/`)* |
| **Protected-Path Matcher** | `Edit\|Write\|MultiEdit\|NotebookEdit` → `hooks.py protected` (`10s`) | `write_file\|edit_file\|write_to_file\|replace_file_content\|multi_replace_file_content` → `../devkit/hooks.py protected` (`10s`) |
| **Git Shell Matcher** | `Bash` → `hooks.py secrets data` (`60s`) + `hooks.py versions` (`120s`) | `run_command` → `../devkit/hooks.py secrets data versions` (`120s`, combined for one decision) |
| **Ask Reply** | `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask", "permissionDecisionReason": "..."}}` | `{"decision": "force_ask", "reason": "..."}` *(always prompts, bypassing cached approvals)* |
| **Pass Reply** | *(empty stdout)* | `{"decision": "ask"}` *(never `"allow"` — preserves Antigravity's own permission rules & cache; never `"deny"`)* |

---

## 2. Skills Catalog

All skills are written agent-neutrally and stored byte-identically in both `.agents/skills/<name>/SKILL.md` and `.claude/skills/<name>/SKILL.md`.

### Guardrail & MDLC Skills (Phase 1 — Implemented)

| Skill | Status | Purpose & When to Load |
| :--- | :--- | :--- |
| [`version-components`](.agents/skills/version-components/SKILL.md) | Implemented | Record, reconcile, and confirm content-hashed semantic versions (`major`/`minor`/`patch`) in `VERSIONS.json` judged strictly by **effect on outputs**. Load before committing component changes or after a merge/rebase conflict in `VERSIONS.json`. |
| [`data-out-of-git`](.agents/skills/data-out-of-git/SKILL.md) | Implemented | Keep datasets, source documents, model outputs, and large files out of git using versioned object-storage prefixes, `DATA_MANIFEST.json`, SHA-256 fetch scripts, and tiny synthetic fixtures. Load before adding data files or when `data_policy` flags a violation. |

### Self-Evolving In-Repo PM/TPM Skills (Phase 2 — Implemented; spec in [`specs/PM_TPM_SPEC.md`](specs/PM_TPM_SPEC.md))

| Skill | Status | Stage Active | Purpose & When to Load |
| :--- | :--- | :--- | :--- |
| [`meeting-notes-todo`](.agents/skills/meeting-notes-todo/SKILL.md) | Implemented | Stage 1+ | **Stage A Intake:** Faithfully distil raw meeting notes, transcripts, or call summaries into `<source-stem>-todo.md` ("distil, do not design"), separating *Agreed* vs. *Implied* items with a human review checkpoint for transcript gaps. |
| [`pm-reconcile`](.agents/skills/pm-reconcile/SKILL.md) | Implemented | Stage 2+ | **Stage B Intake:** Walk `pm/graph.json` to reconcile verified todos or ad-hoc Slack/email feedback into `REQUIREMENTS.md`, `EDGE_CASES.md`, `ADR.md`, and `OPEN_QUESTIONS.md` (new `REQ`, branch `EC`, reinforce, or flag `conflicts_with`/`supersedes`). |
| [`pm-frame-build`](.agents/skills/pm-frame-build/SKILL.md) | Implemented | Stage 2+ | **Pre-Build Framing:** Query `pm/graph.json` blast radius, active `EC-NNN`s, and `devkit.json` `protected` paths to generate an ephemeral 5-point Build Brief before writing code. |
| [`pm-audit-drift`](.agents/skills/pm-audit-drift/SKILL.md) | Implemented | Stage 3+ | **Ask → Code → Verification Audit:** Strictly read-only two-layer audit combining deterministic `pm_graph.py audit` with semantic inspection of code, prompts, schemas, and tests (`Aligned & Verified`, `Implemented, Unverified`, `Drifted / Partial`, `Unimplemented`, `Shadow Behavior`). |
| [`pm-eval-track`](.agents/skills/pm-eval-track/SKILL.md) | Implemented | Stage 3+ | **Eval Trajectory Tracking:** Stamp clean, `semver`-mapped milestone eval runs into append-only `evals/EVAL_LOG.jsonl`, diff metric & `EC-NNN` slice deltas, and warn loudly if dataset version, manifest SHA, or evaluator version changed. |
| [`pm-sync-brief`](.agents/skills/pm-sync-brief/SKILL.md) | Implemented | Stage 4+ (or on demand) | **Stakeholder Sync Pre-Read:** Synthesize `minor`/`major` behavioral changes (filtering out internal `patch` refactors), eval deltas, blocking `OQ-NNN`s/`conflicts_with`, and unverified risks into an ephemeral 4-section brief. |
| [`pm-evolve`](.agents/skills/pm-evolve/SKILL.md) | Implemented | Stage 1+ | **Self-Evolution Retro:** Inspect recent git history, ADRs, edge cases, and eval diffs to propose a reviewable diff upgrading `devkit.json` (`pm` stage, KPIs, `protected` paths), `docs/PM_CONTEXT.md`, or `AGENTS.md`. |

---

## 3. How It Works Under the Hood

### 3.1 Repo-Based PM/TPM End-to-End Routing & Decision Flows

Depending on what just happened in the project, the in-repo PM/TPM routes work through a specific skill and deterministic tool while keeping the engineer in control of every decision:

```mermaid
flowchart TD
    Trigger(["What situation just occurred?"])

    Trigger -->|"Meeting notes / Slack / feedback"| S1["meeting-notes-todo (Distil, no design)"]
    S1 --> S1Review{"FDE verifies transcript gaps"}
    S1Review --> S2["pm-reconcile (Walks pm/graph.json)"]
    S2 --> S2Out["Classify: New REQ, Branch EC, Reinforce, or Flag conflicts_with / OQ / supersedes"]
    S2Out --> S2Build["Rebuild pm/graph.json (Markdown -> Graph)"]

    Trigger -->|"About to build a feature or fix"| B1["pm-frame-build (Query blast radius + active ECs + protected paths)"]
    B1 --> B2["Ephemeral 5-Point Build Brief (Target, Must-Not-Regress, Semver Impact, Acceptance, Non-Goals)"]
    B2 --> B3["Vibe-Coding Protected by Guardrails (protected, secrets, data, semver)"]

    Trigger -->|"Check: did we build what they asked?"| D1["pm-audit-drift (Read-Only Two-Layer Audit)"]
    D1 --> D2["Layer A: pm_graph.py audit + Layer B: Semantic Code/Prompt/Test Diff"]
    D2 --> D3{"FDE decides resolution: Fix code, Add test, or Update REQ/ADR"}

    Trigger -->|"Running a milestone benchmark"| E1["pm-eval-track (Clean, semver-mapped commit)"]
    E1 --> E2["Stamp semver.label + dataset manifest -> evals/EVAL_LOG.jsonl"]
    E2 --> E3["eval_log.py diff (Apples-to-apples guard on dataset/evaluator changes)"]

    Trigger -->|"Preparing for stakeholder sync"| Y1["pm-sync-brief (Reads minor/major versions + graph + eval deltas)"]
    Y1 --> Y2["Ephemeral 4-Section Sync Brief (Outcomes, Evals, Decisions Needed, Risks)"]
    Y2 -->|"Meeting decisions produce new notes"| S1

    Trigger -->|"Maturity trigger or sprint retro"| V1["pm-evolve (Inspects git history, ADRs, ECs, eval diffs)"]
    V1 --> V2["Propose reviewable diff to devkit.json / docs/PM_CONTEXT.md / AGENTS.md"]
```

### 3.2 Defense-in-Depth `PreToolUse` Hook Pipeline

Every supported tool call in Claude Code or Antigravity flows through [`devkit/hooks.py`](devkit/hooks.py) before execution:

```mermaid
flowchart LR
    CC["Claude Code PreToolUse Event (tool_input)"] --> Norm["devkit/hooks.py (Normalize file_path, command, cwd)"]
    AG["Antigravity PreToolUse Event (toolCall)"] --> Norm

    Norm -->|"File-Edit Tools"| Prot["Check: protected (Match protected[].glob)"]
    Norm -->|"Shell Tools (Bash / run_command)"| Cmd{"Contains git add / commit / push?"}

    Cmd -->|"No"| Pass
    Cmd -->|"Yes"| Sec["1. Check: secrets (Blocked filenames + regexes, zero value leakage)"]
    Sec --> Data["2. Check: data (Size limit, extensions, name patterns, grandfathered)"]
    Data --> Ver["3. Check: versions (commit: check; push: check --against base_ref)"]

    Prot --> Agg{"Any violation or internal exception?"}
    Ver --> Agg

    Agg -->|"Yes (join reasons with pipe)"| Ask["Safe Ask Reply: Claude Code ask OR Antigravity force_ask"]
    Agg -->|"No"| Pass["Safe Pass Reply: Claude Code empty stdout OR Antigravity ask (never allow)"]
```

### 3.3 Self-Evolution Maturity Progression (Stage 1 → Stage 4)

The PM/TPM layer avoids heavy upfront ceremony on Day 1. The **portable backbone** (`SKILL.md` files and stdlib CLIs) never mutates; instead, only the **repo-local evolving layer** (`devkit.json` + `docs/`) advances when concrete triggers fire and an FDE approves:

```mermaid
flowchart LR
    S1["Stage 1: Day 1 (meeting-notes-todo + OPEN_QUESTIONS.md)"] -->|"Trigger: >=2 todo files or conflict + FDE approves"| S2["Stage 2: Active Build (+ REQUIREMENTS.md, ADR.md, pm-frame-build)"]
    S2 -->|"Trigger: >=10 nodes, >=3 ECs, or evals/ appears + FDE approves"| S3["Stage 3: Verified MDLC (+ pm/graph.json, EDGE_CASES.md, pm-audit-drift, EVAL_LOG.jsonl)"]
    S3 -->|"Trigger: Recurring syncs or domain clarifications + FDE approves"| S4["Stage 4: Tailored TPM (+ pm-sync-brief, docs/PM_CONTEXT.md glossary & lessons)"]
    S4 -->|"Ongoing retros via pm-evolve"| S4
```

### 3.4 Multi-Branch Semver Reconciliation Flow

Feature branches record **provisional** version entries independently; entries on `semver.base_ref` (e.g., `origin/main`) are **final**. When two branches bump the same component and collide on merge:

```mermaid
flowchart TD
    Base["Base branch at 1.0.1 (Final)"] --> BrA["Branch A bumps minor -> 1.1.0 (merges to base)"]
    Base --> BrB["Branch B bumps patch -> 1.0.2 (provisional)"]
    BrA --> Merge["Branch B merges or rebases onto base"]
    BrB --> Merge
    Merge --> Conflict["Git conflict in VERSIONS.json (never resolve by hand)"]
    Conflict --> Reconcile["python3 -m devkit.semver reconcile (Unions sides, renumbers to 1.1.1, sets confirmed: false)"]
    Reconcile --> CheckFail["git push hook: semver check --against origin/main FAILS (unconfirmed carried level)"]
    CheckFail --> Confirm["FDE inspects diff & runs: python3 -m devkit.semver confirm NAME [LEVEL] --reason '...'"]
    Confirm --> PushPass["git push hook: semver check --against origin/main PASSES"]
```

---

## 4. Repository Layout

```text
<root>/
  devkit.json                             Unified configuration (protected, data_policy, secrets_policy, semver, pm)
  devkit/                                 Zero-dependency stdlib namespace package (no empty __init__.py)
    config.py                             Root discovery (DEVKIT_ROOT override) & devkit.json loader
    semver.py                             Content-hashed semantic versioning & multi-branch reconciliation
    data_policy.py                        No-data-in-git classifier & CLI
    secrets_policy.py                     No-secrets-in-git scanner & CLI (zero secret leakage)
    hooks.py                              Unified dual-harness PreToolUse hook entry point
    pm_graph.py                           Structured Markdown PM dependency graph compiler, blast-radius & audit CLI
    eval_log.py                           Append-only milestone eval ledger (`EVAL_LOG.jsonl`), diff & summary CLI
    data_grandfathered.txt                Legacy tracked data files exempt on install (may only shrink)
  scripts/
    install.py                            Modular, idempotent, dual-harness installer CLI
  .claude/
    settings.json                         Claude Code PreToolUse hook wiring
    skills/<name>/SKILL.md                Claude Code skills
  .agents/
    hooks.json                            Antigravity PreToolUse hook wiring
    skills/<name>/SKILL.md                Antigravity skills (byte-identical to .claude/skills/)
  AGENTS.md                               9 numbered repository mandates (defense-in-depth Layer 1)
  docs/
    ADR.md                                Append-only Architecture & Data decision log with 5 seed ADRs
    OPEN_QUESTIONS.md                     Living open-questions tracker (OQ-NNN)
  example/                                Working 2-component + 1-group example (deleted on install)
    VERSIONS.json                         Group map for "app"
    contract/schema.json                  Protected & shared file hashed by both components
    greeter/                              Component "greeter" (code + prompt + params + VERSIONS.json)
    farewell/                             Component "farewell" (code + VERSIONS.json)
  specs/                                  Clean-room specifications for Guardrails, PM/TPM & future work
  tests/
    test_repo_policies.py                 Repo-wide guardrail CI policy tests (kept on install)
    test_pm_policies.py                   Repo-wide PM/TPM graph & eval ledger CI tests (kept on install)
    devkit/                               Unit & integration tests on scratch git repositories
    fixtures/sample.csv                   Tiny synthetic fixture allowed by data_policy
  .env.example                            Placeholder env template allowed by secrets_policy
  README.md                               This guide
```

---

## 5. Trying It In Place

The repository ships with a working `example/` (`greeter`, `farewell`, shared/protected `contract`, and group `app` all recorded at `1.0.0`) so you can exercise every tool immediately:

```bash
# 1. Inspect component & group semantic versions
python3 -m devkit.semver status
python3 -m devkit.semver check

# 2. Check the repository against data and secrets policies
python3 -m devkit.data_policy
python3 -m devkit.secrets_policy

# 3. Run the repository policy tests and kit unit/hook tests (or simply `pytest`)
python3 -m unittest discover -s tests -v
python3 -m unittest discover -s tests/devkit -v
```

You can also test a hook event directly over `stdin` (for example, simulating an Antigravity edit on a protected path):

```bash
echo '{"toolCall":{"name":"edit_file","args":{"Path":"example/contract/schema.json"}}}' \
  | python3 devkit/hooks.py protected
```

---

## 6. Installing in a Target Repository

Use the automated, idempotent installer [`scripts/install.py`](scripts/install.py) to install all modules or pick them à la carte. It copies only the selected kit files and skills, safely merges `.claude/settings.json` and `.agents/hooks.json` without overwriting existing hooks, makes `devkit/hooks.py` executable, and preserves existing user-editable configs/templates unless `--force` is passed:

```bash
# Full install (all guardrail + PM/TPM modules for both Claude Code and Antigravity)
python3 scripts/install.py --target /path/to/repo --modules all --harnesses both

# À-la-carte install (e.g., governance, semver, secrets, and PM/TPM for Claude Code only)
python3 scripts/install.py --target /path/to/repo --modules governance semver secrets pm --harnesses claude
```

Available `--modules`: `all`, `governance`, `protected`, `semver`, `data-policy`, `secrets`, `pm`. Available `--harnesses`: `claude`, `antigravity`, `both`.

### Post-Install Configuration

1. **Configure `devkit.json`:**
   - Set your `protected` globs, `data_policy` allowed fixture patterns, `secrets_policy` allowed templates, `semver` components/groups/shared paths/`base_ref`, and `pm` settings.
2. **Fill in the `AGENTS.md` placeholders:**
   - Replace `<storage location>` (e.g., your GCS/S3 bucket) and adapt or drop any mandates your project does not adopt.
3. **Record initial semantic versions (components first, then groups):**
   ```bash
   python3 -m devkit.semver add <component> initial --reason "Initial baseline"
   python3 -m devkit.semver add <group> initial --reason "Initial baseline"
   ```
4. **Seed the grandfathered data list (if legacy data files are already tracked):**
   ```bash
   python3 -m devkit.data_policy --paths-only > devkit/data_grandfathered.txt
   ```
5. **Run the tests, restart Antigravity (if used), and commit:**
   ```bash
   python3 -m unittest discover -s tests -v
   ```
   *(Antigravity loads hooks and skills at startup, so restart it after installing.)*

---

## 7. Configuration Reference (`devkit.json`)

Every top-level section is optional; omitting a section disables that rule cleanly. Keys starting with `_` are ignored as comments. Globs match root-relative POSIX paths (supporting `*`, `?`, `**`/`**/`, trailing `/` directory prefixes, and bare basename patterns).

| Section | Key | Description |
| :--- | :--- | :--- |
| **`protected`** | `[{glob, reason}]` | Files that require explicit developer approval before any edit. |
| **`data_policy`** | `max_bytes` | Maximum allowed tracked file size in bytes (default: `1000000`). |
| | `extensions` / `extra_extensions` | Replace or extend the default list of blocked data extensions (`.csv`, `.parquet`, `.pdf`, `.zip`, etc.). |
| | `name_patterns` | Basename globs flagged as data files (e.g., `*_raw.json`). |
| | `allowed` / `allowed_large` | Synthetic fixture globs exempt from extension/name checks (`allowed_large` also exempts `max_bytes`). |
| | `grandfathered` | Path to legacy exempt file list (default: `devkit/data_grandfathered.txt`; may only shrink). |
| **`secrets_policy`** | `blocked_filenames` | Filename globs always flagged as credentials (defaults include `.env`, `.env.*`, `*.pem`, `*.key`, `*.p12`, `*service*account*.json`, `id_rsa`, `id_ed25519`). |
| | `allowed` | Safe templates or synthetic test fixtures exempt from secret scans (e.g., `.env.example`, `tests/fixtures/**`). |
| | `extra_patterns` | Optional list of additional `{"name": "...", "regex": "..."}` patterns to scan line-by-line. |
| **`semver`** | `base_ref` | Git ref whose `VERSIONS.json` entries are final (default: `origin/main`). |
| | `components` | Map of `name -> {paths, params?, map?}`. `map` defaults to the first path's folder. |
| | `groups` | Map of `name -> {components: [...], map}`. Groups hash their member hashes in order. |
| | `shared` | Paths hashed by every component (e.g., shared contracts or utilities). |
| | `unhashed` | Filename patterns excluded from hashing (in addition to `README.md`, `VERSIONS.json`, `__pycache__`, etc.). |
| | `provider` / `pythonpath` | Optional `module:function` dynamic component provider and extra import paths. Set `DEVKIT_PYTHON` if the provider needs a project virtualenv. |
| **`pm`** | `stage`, `enabled`, `docs_dir`, `graph_path`, `eval_log`, `eval_kpis`, `context_path` | Controls the Self-Evolving PM/TPM maturity stage (1–4), active modules, Markdown docs folder, compiled graph path (`pm/graph.json`), eval ledger (`evals/EVAL_LOG.jsonl`), KPIs, and repo-local context (`docs/PM_CONTEXT.md`). |

---

## 8. Everyday Commands

### Semantic Versioning (`devkit.semver`)
```bash
python3 -m devkit.semver status [--json]                        # Show current hashes, mapped versions, or UNMAPPED
python3 -m devkit.semver files <name>                           # List every repo-relative file hashed by <name>
python3 -m devkit.semver add <name> <major|minor|patch|initial> --reason "..."
python3 -m devkit.semver check [--against origin/main]          # Verify mapped hashes, freshness & confirmations
python3 -m devkit.semver reconcile [--onto origin/main] [--from ORIG_HEAD] [--dry-run]
python3 -m devkit.semver confirm <name> [major|minor|patch] --reason "..."
```

### Data & Secrets Policies (`devkit.data_policy`, `devkit.secrets_policy`)
```bash
python3 -m devkit.data_policy                                   # Check all tracked files
python3 -m devkit.data_policy --staged                          # Check staged blobs (pre-commit)
python3 -m devkit.data_policy --would-add -- <paths...>         # Check what git add would stage
python3 -m devkit.data_policy --paths-only                      # Print bare violating paths (seed grandfathered list)

python3 -m devkit.secrets_policy                                # Scan all tracked files (never prints secret values)
python3 -m devkit.secrets_policy --staged                       # Scan staged blobs
python3 -m devkit.secrets_policy --would-add -- <paths...>      # Scan files git add would stage
```

### PM/TPM Graph (`devkit.pm_graph`)
```bash
python3 -m devkit.pm_graph build                                # Compile structured Markdown docs into pm/graph.json
python3 -m devkit.pm_graph check                                # Validate Markdown metadata, graph integrity & freshness
python3 -m devkit.pm_graph blast-radius <ID>                    # Show transitive dependents & affected components for a node
python3 -m devkit.pm_graph audit                                # Run check, verify Verified-By paths & flag UNVERIFIED nodes
```

### Eval Ledger (`devkit.eval_log`)
```bash
python3 -m devkit.eval_log add --metrics <json-or-file> --dataset <name:version> --notes "..." [--slices <json-or-file>] [--related REQ-001,EC-002]
python3 -m devkit.eval_log diff [<run-a> <run-b>]               # Diff two eval runs (defaults to previous vs. latest)
python3 -m devkit.eval_log summary --write docs/EVALS.md        # Render Markdown evaluation trajectory table atomically
python3 -m devkit.eval_log check                                # Validate EVAL_LOG.jsonl schema, unique run_ids & graph links
```

### Test Suite
```bash
python3 -m unittest discover -s tests -v                        # Run repository guardrail & PM/TPM policy tests (Phase 1 + Phase 2)
python3 -m unittest discover -s tests/devkit -v                 # Run kit unit, hook & integration tests (Phase 1 + Phase 2)
# Or, if pytest is installed:
pytest                                                          # Discovers and runs the full Phase 1 + Phase 2 test suite
```

---

## 9. Documented Limits

- **Hooks run only in supported agents:** `PreToolUse` hooks fire in Claude Code and Antigravity. Other harnesses and manual terminal sessions are governed by `AGENTS.md` and caught by CI (`tests/test_repo_policies.py`).
- **Protected-path hook sees file-writing tools only:** Shell commands that write directly to a protected file (e.g., `echo ... > example/contract/schema.json`) are not intercepted by the `protected` hook; Mandate 1 in `AGENTS.md` still binds them.
- **Shell command detection inspects command text:** Git aliases, wrapper scripts, or indirect invocations may bypass `git add`/`git commit`/`git push` detection in the hook, but the repository policy tests in CI still catch the resulting commit.
- **Whole folders are hashed:** `semver` hashes every non-excluded file under each component's configured `paths` plus `shared`. A single edit to a shared file can unmap multiple components; judge each component's level independently (unaffected components typically take a `patch`).

---

## 10. How This Differs from Related FDE Resources

`in-repo-harness` is designed to complement—not replace—other FDE and Google Cloud tooling:

- **`agents-cli` (`google-agents-cli`):** A Google Cloud + Agent Development Kit (ADK) lifecycle CLI and skills suite for scaffolding ADK projects (`scaffold create`/`enhance`), writing ADK agent code, running `adk eval`, deploying to Agent Runtime / Cloud Run / GKE, publishing to Gemini Enterprise, and configuring Cloud Trace / BigQuery observability. By contrast, `in-repo-harness` is framework-, cloud-, and domain-agnostic: it does not scaffold or deploy runtime agents, and instead provides day-to-day **in-repo developer guardrails** (`PreToolUse` hooks for protected paths, secrets, data, and content-hashed `semver` across parallel branches) plus a **self-evolving PM/TPM layer** (`pm/graph.json`, drift audits, eval ledger, and stakeholder sync briefs). Use `agents-cli` to build and deploy an ADK app, and install `in-repo-harness` *into* that repo to govern multi-FDE, multi-harness vibe coding over time.
- **`cloud-ai-fde/fde-skills`:** Focuses on macro engagement-arc deliverables and standalone point skills (discovery, scoping, architecture proposals, and customer-facing artifacts across an engagement). `in-repo-harness` operates inside the active code repository every day—enforcing deterministic hooks and CI invariants while maintaining a living, graph-backed requirement, edge-case, and eval state as code and prompts evolve.
- **`cloud-ai-fde/fde-alexandria`:** Serves as a cross-engagement prior-art knowledge base and collection of field reports for learning from past customer deliveries. `in-repo-harness` is not a reference library; it is an active, installable governance and PM/TPM harness that runs directly inside a single project repository during development.
- **Customer engagement repositories (e.g., `citibank-kairos-ai-sales-companion`):** End-user enterprise AI applications built for a specific customer and domain. `in-repo-harness` is the reusable harness you install *into* those repositories via `scripts/install.py` so the FDE team keeps contracts, versions, data boundaries, eval trajectories, and stakeholder requirements aligned throughout delivery.
