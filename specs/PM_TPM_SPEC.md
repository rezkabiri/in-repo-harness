# In-Repo PM/TPM & Self-Evolving Skill System — Specification

A clean-room, domain-agnostic specification for the **in-repo Product Manager / Technical Product Manager (PM/TPM) skill and tooling layer** of `in-repo-harness`, built for Forward-Deployed Engineering (FDE) teams working with multiple AI coding harnesses (Claude Code, Antigravity, or both) on the same repository.

It complements the **Developer Guardrails & MDLC** layer (`AGENT_DEV_KIT_SPEC.md` / `DEV_WORKFLOW_SPEC.md`) by closing the gap between **evolving stakeholder requirements, edge cases, eval trajectories, and what is actually implemented in code**—starting lean on Day 1 and evolving progressively as the repository matures.

It describes behaviour, schemas, commands, skills, and acceptance checks, not implementation code. Where it says **must**, the implementation must do it; where it says *may*, the choice is the implementer's.

---

## 1. Design Principles

1. **Two-Layer Self-Evolution (Portable Backbone + Repo-Local Memory).**
   - The **Static Portable Backbone** (core `SKILL.md` files and stdlib Python tools) contains zero project- or industry-specific details so it can be installed and upgraded cleanly across any repository.
   - The **Repo-Local Evolving Layer** (`pm` section in `devkit.json` + optional `docs/PM_CONTEXT.md`) grows inside each adopting repository through trigger-based progressive maturity (Stages 1 → 4) and explicit retros.
   - **Propose, never silently mutate.** Evolution steps and requirement reconciliations are always proposed to the FDE for approval before writing.
2. **Structured Markdown as Source of Truth → Compiled Graph (Pattern 1A).**
   - Humans and agents read and edit clean, structured Markdown (`docs/REQUIREMENTS.md`, `docs/ADR.md`, `docs/OPEN_QUESTIONS.md`, `docs/EDGE_CASES.md`).
   - A zero-dependency compiler (`pm_graph.py`) parses the Markdown into a deterministic machine-readable graph (`pm/graph.json`) for blast-radius queries, orphan/conflict detection, and CI verification.
3. **Distil Before Design; Report Before Fix.**
   - Intake separates raw meeting distillation (`meeting-notes-todo`, with a human verification checkpoint for transcript gaps) from requirement reconciliation.
   - Drift audits are strictly read-only by default: they surface evidence-backed discrepancies and let the FDE decide which side to update.
4. **Zero External Runtime Dependencies & Dual-Harness Parity.**
   - All tools run on **Python 3.9+ standard library only** plus `git`.
   - Every skill lives byte-identically in `.claude/skills/<name>/SKILL.md` and `.agents/skills/<name>/SKILL.md`, written agent-neutrally.
5. **Respect Developer Guardrails.**
   - Heavy eval outputs and real customer edge-case documents never enter git (`data-out-of-git`); git holds only compact JSONL ledgers, manifests, and tiny synthetic fixtures.
   - Protected-file edits and `major` contract changes surface upfront during Pre-Build Framing before code is written.

---

## 2. Repository Layout & Configuration

### 2.1 Files Added to the Kit / Adopting Repo

```text
<root>/
  devkit.json                             shared root config (adds the "pm" section)
  devkit/
    pm_graph.py                           Markdown → graph.json compiler, validator & blast-radius CLI
    eval_log.py                           append-only eval ledger CLI (log, diff, summary)
  .claude/skills/<pm-skill>/SKILL.md      Claude Code skills
  .agents/skills/<pm-skill>/SKILL.md      Antigravity skills (byte-identical to .claude/skills/)
  docs/
    OPEN_QUESTIONS.md                     Stage 1+ unresolved questions (OQ-NNN)
    REQUIREMENTS.md                       Stage 2+ living requirements (REQ-NNN)
    ADR.md                                Stage 2+ architecture & data decisions (ADR-NNN)
    EDGE_CASES.md                         Stage 3+ extracted edge-case registry (EC-NNN)
    EVALS.md                              Stage 3+ optional rendered eval trajectory summary
    PM_CONTEXT.md                         Stage 4+ repo-local glossary, stakeholders & lessons learned
  pm/
    graph.json                            Stage 3+ deterministically compiled dependency graph
  evals/
    EVAL_LOG.jsonl                        Stage 3+ append-only ledger of clean milestone eval runs
  tests/
    test_pm_policies.py                   CI checks (graph freshness, valid edges, eval ledger schema)
```

*Only Stage 1 artifacts exist on Day 1. Higher-stage files are scaffolded only when their maturity trigger fires and the FDE approves.*

### 2.2 Configuration (`pm` section in `devkit.json`)

```jsonc
{
  "pm": {
    "stage": 1,
    "enabled": ["meeting_notes", "open_questions"],
    "docs_dir": "docs",
    "graph_path": "pm/graph.json",
    "eval_log": "evals/EVAL_LOG.jsonl",
    "eval_kpis": ["exact_match", "p95_latency_s", "cost_usd"],
    "context_path": "docs/PM_CONTEXT.md"
  }
}
```

A missing `"pm"` section disables PM/TPM CI checks cleanly.

---

## 3. Capability #1: Living Requirement State & Dependency Graph

### 3.1 Two-Stage Intake Flow
1. **Stage A — Distil (`meeting-notes-todo`):**
   - Faithfully distils raw meeting notes, call summaries, or transcripts into `<source-stem>-todo.md` beside the source file.
   - Enforces **"distil, do not design"** and separates *Agreed* vs. *Implied* items.
   - Stops for a brief FDE review so the engineer can fill in anything the transcript missed or garbled.
2. **Stage B — Reconcile (`reconcile-requirements`):**
   - Reads the verified `<meeting>-todo.md` (or ad-hoc Slack/email notes) and walks the existing Requirement/ADR/Edge-Case graph.
   - Classifies every item as:
     - **New `REQ-NNN`** (no overlap),
     - **Edge Case / Refinement (`EC-NNN`)** branching off an existing `REQ-NNN`,
     - **Reinforcement** (appends the new source citation to an existing `REQ-NNN`), or
     - **Conflict / Supersede** (flags `conflicts_with` against an existing `REQ` or `ADR`, opening an `OQ-NNN` if undecided or proposing a `supersedes` edge if decided).
   - Proposes the exact Markdown updates for FDE approval, then rebuilds `pm/graph.json` (when Stage 3+ is enabled).

### 3.2 Graph Schema (Nodes & Typed Edges)

**Node Types**
- **`REQ-NNN`** — Living product/stakeholder requirement (`Status: Proposed | Active | Blocked | Implemented | Superseded | Dropped`).
- **`EC-NNN`** — Scoped edge case or exception (`Status: Active | Absorbed | Retired`).
- **`ADR-NNN`** — Design decision (`Type: Architecture | Data`; `Status: Proposed | Accepted | Superseded`).
- **`OQ-NNN`** — Open question (`Status: Open | Resolved | Dropped`).
- **External references (validated against `devkit.json` when configured):** `COMP:<name>` (declared `semver` component/group).

**Typed Directed Edges**
- `depends_on` — Prerequisite or blocker (`REQ-012 → REQ-004`, `REQ-012 → OQ-003`).
- `excepts` / `refines` — Edge case specializing or overriding a general requirement (`EC-007 → REQ-004`).
- `decided_by` — Links a requirement to the ADR that governs it (`REQ-004 → ADR-002`).
- `supersedes` — Append-only replacement (`REQ-014 → REQ-003`, `ADR-009 → ADR-002`).
- `conflicts_with` — Explicit unresolved tension (`REQ-015 ↔ ADR-004`).

### 3.3 Structured Markdown Format (Source of Truth)
Each node uses a concise heading followed by a strict bold-key metadata block so `pm_graph.py` can parse it deterministically without fragile heuristics:

```markdown
## REQ-004: Split multi-rate VAT blocks
- **Status:** Active
- **Components:** COMP:parse, COMP:formatter
- **Depends-On:** ADR-002
- **Source:** docs/meetings/2026-03-10-sync-todo.md
- **Verified-By:** tests/test_vat.py::test_split_rates

Invoices containing multiple VAT rates must output one tax object per rate rather than a summed total.
```

*(Optional keys such as `Supersedes:`, `Conflicts-With:`, `Decided-By:`, `Excepts:`, `Refines:`, `Scope:` are omitted when empty.)*

### 3.4 Compiler & Validator CLI (`python -m devkit.pm_graph`)
- `build` — Parses structured Markdown files and writes `pm/graph.json` atomically (2-space indent, sorted keys, trailing newline).
- `check` — Exits `1` if:
  - any metadata block is malformed or contains duplicate IDs;
  - any edge points to a non-existent ID or undeclared `COMP:<name>` (when `semver` is configured);
  - `depends_on` contains a cycle;
  - `pm/graph.json` is missing or stale relative to the Markdown sources;
  - an `Active`/`Implemented` `REQ` or `EC` points to a `Superseded` or `Dropped` parent/ADR;
  - an `Implemented` `REQ` still has an open `OQ` in `Depends-On:` or an unresolved `Conflicts-With:`.
- `blast-radius <ID>` — Traverses incoming edges (`depends_on`, `excepts`, `refines`, `decided_by`) and prints every affected `REQ`, `EC`, `ADR`, and `COMP`.
- `audit` — Runs `check`, verifies all file-based `Verified-By:` paths exist, and prints non-blocking warnings for `UNVERIFIED` items.

---

## 4. Capability #2: Pre-Build Framing (Ephemeral)

Prevents vague vibe-coding by framing a concise **5-point Build Brief** before writing code for any non-trivial `REQ-NNN` or `EC-NNN`.

- **Storage:** Ephemeral in v1 (output in chat or pasted into a PR description; not committed to the repo).
- **Required 5 Sections (grounded in `pm/graph.json` and `devkit.json`):**
  1. **Target & Provenance:** Target `REQ-NNN`/`EC-NNN` IDs and check for blocking `OQ-NNN`s or unresolved `conflicts_with` edges.
  2. **Graph Blast Radius & Must-Not-Regress:** All affected `COMP:<name>` components, `ADR-NNN`s, `protected` paths, and every `Active` `EC-NNN` attached to the touched `REQ`s.
  3. **Expected Semver Impact:** Upfront prediction (`patch` / `minor` / `major`). If `major` or touching a `protected` path, stops to confirm explicit approval and note that a `Data` ADR is required.
  4. **Acceptance Criteria & Verification Plan:** Concrete unit test, synthetic fixture, `prompt-capture` check, or eval metric that will prove completion.
  5. **Non-Goals:** Explicit boundaries so the coding agent does not refactor or alter unrelated behavior.

---

## 5. Capability #3: Edge-Case Registry & Regression Memory

Treats FDE edge cases as first-class, traceable nodes so refactors by other engineers or coding harnesses cannot silently erase them.

### 5.1 Edge-Case Fields (`EC-NNN`)
- **Relationship & Scope:** `Excepts: REQ-NNN` or `Refines: REQ-NNN`, plus `Scope:` (e.g., `locale=de`, `format=scanned_pdf`).
- **Rule:** *When `<condition>`, do `<expected>` (instead of `<default>`).*
- **Provenance:** `Source:` meeting/ticket and date.
- **Verification Anchor (`Verified-By:`):**
  - a synthetic test/fixture path (`tests/fixtures/...` — compliant with `data-out-of-git`),
  - a named eval/golden case ID (`EVAL:<case_id>`), or
  - `UNVERIFIED` (allowed temporarily after intake; surfaced as a warning in audits and Build Briefs, never hard-blocking CI in v1).
- **Status:** `Active | Absorbed | Retired`.

### 5.2 Lifecycle & Evolution
- **Stage 2:** Edge cases may live inline under their parent `REQ-NNN` in `docs/REQUIREMENTS.md`.
- **Stage 3 (Trigger: ≥3 edge cases or first regression):** Extracted into `docs/EDGE_CASES.md`, parsed into `pm/graph.json`, auto-injected into #2's Build Brief ("Must Not Regress"), and checked by `pm_graph.py audit` for orphaned parents or deleted test/fixture paths.

---

## 6. Capability #4: Ask → Code → Verification Drift Audit

Detects discrepancies between what stakeholders asked for, what is implemented in code, and what is verified.

### 6.1 Two-Layer Audit
1. **Layer A — Deterministic (`pm_graph.py audit`):** Zero-LLM structural check over `pm/graph.json`, `COMP:<name>` links, and `Verified-By:` file paths.
2. **Layer B — Semantic Skill (`audit-drift`):** Reads code, prompts (or `prompt-surface` outputs if present), schemas, and tests for the components linked to each `REQ`/`EC` in scope.
   - **Scoped modes:** current branch/PR diff, single `COMP:<name>`, single `REQ`/`EC`, or full repo (pre-demo/release).
   - **Classification Buckets (with `file:line` citations):**
     1. `Aligned & Verified` — Code satisfies the ask and a test/eval proves it.
     2. `Implemented, Unverified` — Code satisfies the ask, but no test/eval proves it.
     3. `Drifted / Partial` — Code diverges from or partially misses the ask/edge case.
     4. `Unimplemented` — Not yet built.
     5. `Shadow Behavior` *(opt-in / high-signal surfaces only)* — Non-trivial prompt instructions, schema rules, or special-case conditionals in code with no backing `REQ`, `EC`, or `ADR`.

### 6.2 Audit Guardrail
- **Strictly read-only by default:** Never silently edits code or requirements. Reports a gap table and asks the FDE how to resolve each discrepancy (fix code, add test, or update `REQ`/`ADR`).

---

## 7. Capability #5: Eval Tracking Over Time

Tracks evaluation results across code, prompt, and dataset versions in git without committing heavy outputs or raw data.

### 7.1 Append-Only Ledger (`evals/EVAL_LOG.jsonl`)
- **Clean runs only (v1):** Only clean, `semver`-mapped milestone/PR commits are logged (no noisy exploratory/dirty runs).
- **Zero raw data in git:** Per-item predictions and datasets stay outside git (referenced via `artifacts_uri` and `DATA_MANIFEST.json`).
- **Record Schema (one JSON object per line):**
  ```json
  {
    "run_id": "2026-03-18T14-20-00Z-a1b2c3d",
    "date": "2026-03-18",
    "git_sha": "a1b2c3d",
    "branch": "main",
    "versions": {"app": "1.3.0", "parse": "1.2.0", "summarize": "1.1.0"},
    "dataset": {"name": "invoice_bench", "version": "v2.1", "manifest_sha": "9f8e7d6c"},
    "evaluator_version": "1.0.0",
    "metrics": {"exact_match": 0.86, "f1": 0.91, "p95_latency_s": 2.4, "cost_usd": 0.031},
    "slice_metrics": {"EC-007": 1.0, "locale=de": 0.78},
    "related": ["REQ-004", "EC-007", "ADR-002"],
    "artifacts_uri": "gs://bucket/evals/2026-03-18T14-20-00Z/",
    "notes": "Split multi-rate VAT blocks; improved DE slice by +0.12."
  }
  ```
  - `versions` uses `semver.label()` when `semver` is configured (preserving param overrides like `1.2.0+{"temperature":0.2}`).
  - `metrics` and `slice_metrics` are open key-value maps so the schema works across any domain.

### 7.2 CLI (`python -m devkit.eval_log`)
- `add --metrics <json_or_file> --dataset <name:ver> [--evaluator <ver>] [--slices <json>] [--related ID,...] [--artifacts <uri>] --notes "..."` — Verifies clean working tree and `semver check` (when configured), stamps `git_sha` and `versions`, and appends atomically to `EVAL_LOG.jsonl`.
- `diff <runA> <runB>` (defaults to previous vs. latest) — Prints metric & `slice_metrics` deltas, **warns loudly** if `dataset.version`, `dataset.manifest_sha`, or `evaluator_version` changed (apples-to-apples guard), and lists which `semver` components changed between the runs.
- `summary [--write docs/EVALS.md]` — Renders a concise Markdown trajectory table.
- `check` — Validates JSONL syntax, required fields, unique `run_id`s, and valid `related` node IDs against `pm/graph.json` (when enabled).

---

## 8. Capability #6: Decision-Ready Stakeholder Syncs (Ephemeral)

Generates a concise, repo-grounded pre-read / sync brief for stakeholder meetings or demos, closing the loop back into Capability #1 after the meeting.

- **Storage:** Ephemeral by default (printed in chat for copy-paste; saved only if explicitly requested).
- **Inputs:** Git log + `VERSIONS.json` since a given date/tag/commit, `pm/graph.json`, and `evals/EVAL_LOG.jsonl` (when active).
- **4 Required Sections:**
  1. **What Changed (Outcome View):** Completed `REQ`/`EC`s and `minor`/`major` behavioral shifts translated into stakeholder language (filtering out internal `patch` refactors).
  2. **Quality & Eval Trajectory:** Metric and `EC-NNN` slice movement since the last sync (with automatic apples-to-apples check).
  3. **Decisions Needed Today:** Blocking `OQ-NNN`s, unresolved `conflicts_with` edges, and pending `major` contract changes framed neutrally as *Context → Options → Impact*.
  4. **Known Risks & Open Gaps:** `Active` `EC-NNN`s still `UNVERIFIED` or blocked `REQ`s.

---

## 9. Capability #7: Self-Evolution Mechanism

### 9.1 Progressive Maturity Stages

| Stage | Active Capabilities | Trigger to Propose Next Stage |
| :--- | :--- | :--- |
| **Stage 1 (Day 1)** | `meeting-notes-todo`, `docs/OPEN_QUESTIONS.md` | ≥2 `*-todo.md` files exist, or a new ask conflicts with an earlier note |
| **Stage 2 (Active Build)** | + `docs/REQUIREMENTS.md`, `docs/ADR.md`, ephemeral Pre-Build Briefs | ≥10 graph nodes, ≥3 edge cases, or an `evals/` folder / benchmark appears |
| **Stage 3 (Verified MDLC)** | + `pm/graph.json` compiler & CI checks, `docs/EDGE_CASES.md`, Drift Audit, `EVAL_LOG.jsonl` | Recurring stakeholder syncs or repeated domain/edge-case clarifications |
| **Stage 4 (Tailored TPM)** | + Stakeholder Sync Briefs, `docs/PM_CONTEXT.md` (glossary, stakeholder map, repo-specific checks) | Ongoing evolution via explicit retro |

### 9.2 Evolution Protocol (Two Entry Points)
1. **Passive Trigger Detection:** At the end of any PM/TPM skill run, if the repo has crossed a trigger for an unenabled capability, append a single one-line proposal (never silently scaffold or rewrite files).
2. **Explicit Retro (`evolve-pm`):** When invoked by an FDE (e.g., after a sprint or regression), inspects recent git history, ADRs, edge cases, and eval diffs and proposes a reviewable diff to:
   - `devkit.json` (`pm` stage, enabled modules, `eval_kpis`, or newly discovered `protected` paths),
   - `docs/PM_CONTEXT.md` (domain glossary terms, stakeholder ownership, recurring lessons learned), and/or
   - `AGENTS.md` (if a new team-wide mandate is warranted).
   Once approved and committed, all FDEs across Claude Code and Antigravity inherit the updated context immediately.

---

## 10. Skills Roster (Portable Backbone)

Every skill is installed identically in `.claude/skills/<name>/SKILL.md` and `.agents/skills/<name>/SKILL.md`, following the skill authoring standards in `DEV_GUARDRAILS_SPEC.md` section 6.3 (frontmatter `description` ≤1,024 chars with load/non-load triggers, concise imperative prose, self-contained directories):

| Skill Name | Purpose | Stage Active |
| :--- | :--- | :--- |
| `meeting-notes-todo` | Stage A intake: distil raw meeting notes/transcripts without designing | Stage 1+ |
| `pm-reconcile` | Stage B intake: reconcile verified todos/notes into `REQUIREMENTS.md` / `ADR.md` / `EDGE_CASES.md` / `OPEN_QUESTIONS.md` and rebuild `pm/graph.json` | Stage 2+ |
| `pm-frame-build` | Generate ephemeral 5-point Pre-Build Brief grounded in the dependency graph | Stage 2+ |
| `pm-audit-drift` | Read-only Ask → Code → Verification drift audit (scoped or full repo) | Stage 3+ |
| `pm-eval-track` | Log clean milestone eval runs, diff trajectories with apples-to-apples guards, and explain deltas | Stage 3+ |
| `pm-sync-brief` | Generate ephemeral 4-section Stakeholder Sync Brief | Stage 4+ (or on demand) |
| `pm-evolve` | Propose repo-local maturity upgrades and `PM_CONTEXT.md` / `devkit.json` updates from recent work | Stage 1+ |

---

## 11. Acceptance Checks

Tests run in scratch git repositories (`DEVKIT_ROOT`) using Python 3.9+ stdlib only:

**Graph Compiler & Validator (`pm_graph.py`)**
- Parses valid `REQ-NNN`, `EC-NNN`, `ADR-NNN`, `OQ-NNN` blocks from Markdown into deterministic `pm/graph.json`.
- `check` fails on malformed metadata, duplicate IDs, dangling IDs, undeclared `COMP:<name>`, `depends_on` cycles, stale `graph.json`, active nodes pointing to `Superseded`/`Dropped` parents or ADRs, and `Implemented` nodes with open `OQ` or `conflicts_with`.
- `blast-radius` accurately returns all transitive dependents and `excepts`/`refines` children.
- `audit` fails on broken `Verified-By:` file paths and warns (without failing) on `UNVERIFIED` edge cases.

**Eval Ledger (`eval_log.py`)**
- `add` refuses dirty working trees and unmapped `semver` code (when configured); stamps `git_sha` and `semver.label()` accurately.
- `diff` computes metric and `slice_metrics` deltas, lists changed components, and warns loudly when `dataset.version`, `dataset.manifest_sha`, or `evaluator_version` differs.
- `check` catches malformed JSONL, duplicate `run_id`s, and dangling `related` node IDs.

**Skills & Parity**
- All PM/TPM skills exist byte-identically in `.claude/skills/` and `.agents/skills/` with valid YAML frontmatter (`name`, `description`).
- No skill modifies `devkit.json`, `docs/`, or code without explicit FDE approval; `pm-audit-drift` is strictly read-only.

---

## 12. Deferred / Post-v1 Scope

Intentionally excluded from v1 for simplicity and tracked in `specs/FUTURE_IMPROVEMENTS.md`:
- JSON-first requirement source of truth with automated multi-branch reconciliation;
- Persistent Build Briefs committed to the repo;
- Hard CI gates on `UNVERIFIED` edge cases and client-specific/expiring workaround namespaces;
- File/symbol-level `Implemented-In:` anchors;
- Exploratory/`dirty` eval run logging and configurable metric regression threshold gates.
