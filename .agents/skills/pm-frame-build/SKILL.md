---
name: pm-frame-build
description: >-
  Frame a concise, ephemeral 5-point Pre-Build Brief grounded in the dependency
  graph and `devkit.json` before implementing a `REQ-NNN`, `EC-NNN`, or
  non-trivial feature or bug fix. Load before writing code for any requirement,
  edge case, or cross-component change to surface blockers, must-not-regress
  edge cases, protected paths, and expected semver impact. Do not use to edit
  application code, commit briefs to git, or mutate requirements directly.
---

# PM Frame Build

Generate an **ephemeral** 5-point Pre-Build Brief before implementing a `REQ-NNN`, `EC-NNN`, or non-trivial feature or fix. Output the brief in chat (or for copy-paste into a PR description)—do not commit Build Brief files to the repository in v1.

## Procedure

1. **Read target nodes and repository configuration.** Read the target `REQ-NNN` or `EC-NNN` (plus any directly referenced `ADR-NNN` or `OQ-NNN`), `docs/PM_CONTEXT.md` (if present), and `devkit.json` (`protected`, `semver`, and `pm` sections).

2. **Check for blockers and conflicts immediately.** Inspect the target and its dependencies for any `Open` `OQ-NNN` in `Depends-On:` or any unresolved `Conflicts-With:` edge. If any exist, warn the FDE immediately—never silently assume a resolution.

3. **Query the blast radius.**
   - If Stage 3+ is enabled (`pm/graph.json` present), run:
     ```bash
     python3 -m devkit.pm_graph blast-radius <ID>
     ```
   - Otherwise (Stage 2), scan `docs/REQUIREMENTS.md`, `docs/EDGE_CASES.md`, `docs/ADR.md`, and `docs/OPEN_QUESTIONS.md` for incoming and outgoing links.
   - Gather every affected `COMP:<name>`, governing `ADR-NNN`, matching `protected` glob in `devkit.json`, and every `Active` `EC-NNN` attached to the touched `REQ-NNN`s (flagging any marked `Verified-By: UNVERIFIED`).

4. **Output the 5-Point Build Brief.** Present all five sections concisely:
   1. **Target & Provenance:** Target `REQ-NNN`/`EC-NNN` IDs, source links, and blocker or conflict status.
   2. **Graph Blast Radius & Must-Not-Regress:** All affected `COMP:<name>` components, governing `ADR-NNN`s, any touched `protected` paths, and every `Active` `EC-NNN` child that must not regress (highlighting any `UNVERIFIED` items).
   3. **Expected Semver Impact:** Upfront prediction (`patch`, `minor`, or `major`) per affected component and group based on output effect. If `major` or touching a `protected` path, **stop** and explicitly note that prior FDE approval and a `Data` ADR in `docs/ADR.md` are required before editing.
   4. **Acceptance Criteria & Verification Plan:** Concrete unit tests, synthetic fixtures (compliant with `data-out-of-git`), prompt-capture checks, or eval metrics and slices that will prove completion.
   5. **Non-Goals:** Explicit boundaries on what this change will not refactor, redesign, or alter.

5. **Confirm with the FDE before coding starts.** Ask the developer to confirm the brief (using `AskUserQuestion` in Claude Code or `ask_question` in Antigravity)—and obtain explicit approval for any blocker override, `major` contract change, or `protected` path edit—before writing code.
