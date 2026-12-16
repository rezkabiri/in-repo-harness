---
name: pm-eval-track
description: >-
  Log clean, semver-mapped milestone evaluation runs to `evals/EVAL_LOG.jsonl`,
  diff eval trajectories with apples-to-apples guards, explain metric and slice
  deltas from changed components and requirements, and summarize eval history.
  Load after a clean milestone or PR eval run to record results, when comparing
  two runs or investigating metric/slice regressions, or when updating
  `docs/EVALS.md`. Do not load to log dirty working-tree or exploratory runs,
  commit raw eval outputs/datasets to git (follow `data-out-of-git`), or edit
  application code.
---

# Eval Tracking Over Time

Track evaluation metrics and edge-case slices across code, prompt, and dataset versions in `evals/EVAL_LOG.jsonl` using `python3 -m devkit.eval_log`.

## Core Rules

1. **Clean, `semver`-mapped runs only (v1).** Never log dirty working trees or unmapped code. Keep heavy per-item predictions and raw datasets outside git (`data-out-of-git`); store only compact summary metrics, slice metrics, and an external `artifacts_uri`.
2. **Apples-to-apples discipline.** Always flag prominently when `dataset.version`, `dataset.manifest_sha`, or `evaluator_version` changed between compared runs. Never present a non-comparable delta as a clean model or code improvement.

## Procedure

### Logging a Run

1. **Verify repository cleanliness and semantic versions.**
   ```bash
   git status --porcelain
   python3 -m devkit.semver check
   ```
   - Skip `semver check` only if `semver` is not configured in `devkit.json`.
   - If the working tree is dirty or any component/group is unmapped, stop and ask the FDE to commit or run `version-components` first.

2. **Gather run metadata.**
   Read `devkit.json` (`pm.eval_kpis` if configured) and collect:
   - `metrics` (JSON object or path to a JSON file outside git; include configured `eval_kpis`),
   - `slice_metrics` (optional JSON object, especially `EC-NNN` slices),
   - `dataset` (`<name:ver>`, plus manifest SHA if tracked via `DATA_MANIFEST.json`),
   - `evaluator_version` (optional but strongly recommended),
   - `related` node IDs (`REQ-NNN`, `EC-NNN`, `ADR-NNN`),
   - `artifacts_uri` (external object-storage URI for full per-item outputs), and
   - concise `notes` summarizing what changed.
   If required inputs are missing or ambiguous, ask via `AskUserQuestion` in Claude Code or `ask_question` in Antigravity.

3. **Append the run to the ledger.**
   ```bash
   python3 -m devkit.eval_log add \
     --metrics <json_or_file> \
     --dataset <name:ver> \
     [--evaluator <ver>] \
     [--slices <json>] \
     [--related ID1,ID2] \
     [--artifacts <uri>] \
     --notes "<concise summary>"
   ```

4. **Optionally refresh the rendered summary and validate.**
   ```bash
   python3 -m devkit.eval_log summary --write docs/EVALS.md
   python3 -m devkit.eval_log check
   ```
   Only write `docs/EVALS.md` if it already exists or the FDE wants a Markdown trajectory table.

### Comparing Runs

1. **Diff the two runs.**
   ```bash
   python3 -m devkit.eval_log diff [runA] [runB]
   ```
   (Omitting `runA` and `runB` compares the previous run against the latest.)

2. **Enforce the apples-to-apples guard.**
   - Call out any warning where `dataset.version`, `dataset.manifest_sha`, or `evaluator_version` differs between `runA` and `runB` before interpreting metric deltas.

3. **Explain the delta from repo history.**
   - Map the changed `semver` components reported by `diff` (and `git log <shaA>..<shaB>`) to the `REQ-NNN`, `EC-NNN`, and `ADR-NNN` changes in `pm/graph.json` or `docs/` between the two commits.
   - **Explicitly call out any `EC-NNN` slice regression** even when overall headline averages improved.

### Summarizing History

Run `python3 -m devkit.eval_log summary` to print the trajectory table, or pass `--write docs/EVALS.md` when updating the committed summary.

## Passive Maturity Trigger

After logging or comparing runs, check `devkit.json`: if `pm.eval_kpis` is missing or empty, append a single one-line proposal suggesting the FDE record primary KPIs via `pm-evolve`. Never silently edit `devkit.json`.

## Never

- Never hand-edit or rewrite historical lines in `evals/EVAL_LOG.jsonl` (it is append-only).
- Never log runs from a dirty working tree or with unmapped `semver` code.
- Never commit per-item eval dumps, predictions, or raw datasets to git.
