---
name: pm-audit-drift
description: >-
  Run a read-only Ask -> Code -> Verification drift audit comparing living
  requirements (REQ-NNN), edge cases (EC-NNN), and ADRs against implementation
  and tests. Load before a demo or release, during PR review, when checking a
  component (COMP:<name>) or specific REQ/EC for regressions or unverified
  behavior, or when `pm_graph audit` reports broken `Verified-By:` paths or
  UNVERIFIED items. Do not load to edit code, fix tests, or reconcile new
  meeting notes (use `pm-reconcile` for intake or apply fixes only after the
  developer chooses how to resolve each gap).
---

# Audit Drift (Ask -> Code -> Verification)

Detect discrepancies between stakeholder requirements (`REQ-NNN`), edge cases (`EC-NNN`), design decisions (`ADR-NNN`), implemented code, and verification anchors.

## The Core Rule

**Strictly read-only by default — report, never silently fix.** Never edit application code, prompts, schemas, tests, or requirements during an audit. Surface evidence-backed gaps with exact `file:line` citations and let the FDE decide which side to update.

## Procedure

1. **Confirm scope and load repo context.**
   - Determine the audit scope: current branch/PR diff, a single `COMP:<name>`, a specific `REQ-NNN` or `EC-NNN`, or the full repository (pre-demo/release). If the user did not specify a scope, ask using `AskUserQuestion` in Claude Code or `ask_question` in Antigravity.
   - Read `devkit.json` (`pm` and `semver` sections) and `docs/PM_CONTEXT.md` if present.

2. **Run Layer A (Deterministic Structural Audit).**
   ```bash
   python3 -m devkit.pm_graph audit
   ```
   - Capture every structural failure and warning: stale or missing `pm/graph.json`, malformed or duplicate metadata blocks, broken `Verified-By:` file paths, dangling or cyclic IDs, undeclared `COMP:<name>` references, `Active`/`Implemented` nodes pointing to `Superseded`/`Dropped` parents or ADRs, and `UNVERIFIED` warnings.
   - Do not rebuild `pm/graph.json` or edit Markdown during the audit; record these findings for the report.

3. **Run Layer B (Semantic Code & Verification Inspection).**
   - For each `REQ-NNN` and `EC-NNN` in scope, identify linked components (`COMP:<name>`) from `pm/graph.json` (or `docs/` Markdown if `pm/graph.json` is unavailable).
   - Resolve component files when `semver` is configured:
     ```bash
     python3 -m devkit.semver files <comp>
     ```
   - Inspect the relevant implementation files, schemas, prompts (or `prompt-surface` outputs if present), and linked `Verified-By:` tests/fixtures/evals.
   - Check whether the code actually satisfies the stated requirement or edge-case rule (*When `<condition>`, do `<expected>`*) and whether the verification anchor genuinely exercises that behavior.

4. **Classify every item into the 5 buckets.**
   Cite exact `file:line` references for every classification:

   | Bucket | Meaning |
   | :--- | :--- |
   | `Aligned & Verified` | Code satisfies the ask and a test, fixture, or eval proves it. |
   | `Implemented, Unverified` | Code satisfies the ask, but `Verified-By:` is `UNVERIFIED`, missing, or does not actually assert the behavior. |
   | `Drifted / Partial` | Code diverges from, partially misses, or regresses the ask or edge case. |
   | `Unimplemented` | Requirement or edge case is not yet built in code. |
   | `Shadow Behavior` | *(Opt-in / high-signal surfaces only)* Non-trivial prompt instructions, schema rules, or hardcoded client/locale conditionals with no backing `REQ`, `EC`, or `ADR`. |

   Only scan for `Shadow Behavior` on high-signal surfaces (prompts, schemas, special-case client/locale conditionals) or when explicitly requested—never flood the report with routine implementation details.

5. **Present the gap table and ask for resolution decisions.**
   - Output a crisp summary table with columns: `ID / Surface`, `Bucket`, `Evidence (file:line)`, and `Summary`.
   - Include a separate short block for any Layer A structural errors from `pm_graph audit`.
   - Ask the FDE (`AskUserQuestion` in Claude Code or `ask_question` in Antigravity) how to resolve each discrepancy:
     - **Fix code** to match the `REQ`/`EC`,
     - **Add test/fixture** (or `EVAL:<case_id>`) to close an `Implemented, Unverified` gap, or
     - **Update `REQ`/`EC`/`ADR`** (via `pm-reconcile`) if the code reflects a deliberate product change.

6. **Check passive maturity triggers.**
   - If the audit reveals repeated domain/edge-case clarifications and Stage 4 (`docs/PM_CONTEXT.md`) is not yet enabled, append a single one-line proposal at the end of the reply suggesting `pm-evolve`. Never scaffold or modify files unprompted.

## Never

- Never edit code, prompts, schemas, tests, `docs/`, `pm/graph.json`, or `devkit.json` during an audit.
- Never classify an item as `Aligned & Verified` without inspecting both the implementation and the verification anchor.
- Never report `Shadow Behavior` for mundane boilerplate or internal helpers.
