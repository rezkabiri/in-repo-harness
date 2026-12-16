---
name: pm-sync-brief
description: >-
  Generate an ephemeral, decision-ready 4-section Stakeholder Sync Brief or
  demo pre-read grounded strictly in repository artifacts (`VERSIONS.json`, git
  history, `pm/graph.json`, `docs/`, and `evals/EVAL_LOG.jsonl`). Load before a
  stakeholder sync, customer demo, or executive check-in to summarize shipped
  behavioral changes, eval trajectories, open decisions, and unverified risks.
  Do not load to distil post-meeting notes (use `meeting-notes-todo`), reconcile
  requirements (`pm-reconcile`), or modify repository files unless the developer
  explicitly asks to save the brief.
---

# Stakeholder Sync Brief

Produce a concise, repo-grounded pre-read for stakeholder syncs and demos that translates technical progress into business outcomes and frames open decisions cleanly.

## Core Rules

1. **Ephemeral by default.** Print the brief directly in chat for easy copy-paste. Save it to a file only if the FDE explicitly asks.
2. **100% grounded in repo artifacts.** Zero hand-waving or unverified claims—every shipped item, metric delta, decision, and risk must trace to `VERSIONS.json`, git history, `pm/graph.json` (or `docs/` Markdown), or `evals/EVAL_LOG.jsonl`.
3. **Neutral decision framing.** Present blocking questions and contract trade-offs objectively; never silently decide on behalf of the stakeholder.

## Procedure

1. **Determine the window and load repo context.**
   - Identify the time or commit window (since the last sync date, git tag, or commit SHA). If not specified, ask via `AskUserQuestion` in Claude Code or `ask_question` in Antigravity.
   - Read `docs/PM_CONTEXT.md` if present (to apply the repo's domain glossary and stakeholder terminology) and `devkit.json` (`pm` section).

2. **Gather grounded evidence across the window.**
   - **Behavioral shifts:** Inspect `VERSIONS.json` and `git log` over the window. Focus on `minor` and `major` entries and filter out internal `patch` refactors.
   - **Requirements, edge cases & open items:** Read `pm/graph.json` (or `docs/REQUIREMENTS.md`, `docs/EDGE_CASES.md`, `docs/ADR.md`, and `docs/OPEN_QUESTIONS.md` directly in earlier stages).
   - **Eval trajectory:** If `evals/EVAL_LOG.jsonl` exists, inspect runs across the window and run `python3 -m devkit.eval_log diff <start_run> <end_run>` (or default latest diff) to capture metric deltas, `EC-NNN` slice deltas, and any apples-to-apples caveats.

3. **Draft the 4-section Stakeholder Sync Brief.**
   Keep every section crisp, scannable, and written in plain business language while citing concrete IDs (`REQ-NNN`, `EC-NNN`, `ADR-NNN`, `OQ-NNN`) in parentheses:

   ### 1. What Changed (Outcome View)
   - Shipped `REQ-NNN`s, resolved `EC-NNN`s, and `minor`/`major` behavioral changes translated into stakeholder outcomes.
   - Omit internal `patch` refactors, formatting changes, and infrastructure noise.

   ### 2. Quality & Eval Trajectory
   - Key metric and `EC-NNN` slice deltas since the last sync (citing `run_id` / date).
   - Prominent apples-to-apples caveat whenever `dataset.version`, `dataset.manifest_sha`, or `evaluator_version` changed between runs.
   - If no eval runs exist in the window (or `evals/EVAL_LOG.jsonl` is not enabled), state that explicitly rather than guessing.

   ### 3. Decisions Needed Today
   - Blocking `OQ-NNN`s, unresolved `Conflicts-With:` edges, and pending `major` contract changes.
   - Frame each decision neutrally as **Context -> Options -> Impact** (including affected `REQ`/`EC`/components).

   ### 4. Known Risks & Open Gaps
   - `Active` `EC-NNN`s still marked `UNVERIFIED`, blocked `REQ-NNN`s, or known slice regressions.

4. **Close the feedback loop.**
   - End with a brief reminder that after the meeting, raw notes or transcripts feed straight back into `meeting-notes-todo` -> `pm-reconcile`.

5. **Check passive maturity triggers.**
   - If this skill was invoked on demand before Stage 4 (`docs/PM_CONTEXT.md` is absent), append a single one-line proposal suggesting `pm-evolve` to enable Stage 4 and capture the repo's glossary and stakeholder map. Never silently create or edit files.

## Never

- Never invent metrics, claim unverified fixes, or extrapolate beyond repo artifacts.
- Never bury internal `patch` refactors in the stakeholder outcome summary.
- Never silently resolve an open question or `Conflicts-With:` edge inside the brief.
- Never commit or save the brief to disk unless explicitly asked.
