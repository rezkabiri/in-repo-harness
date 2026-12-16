---
name: pm-evolve
description: >-
  Self-evolve the repository's PM/TPM maturity stage, `devkit.json` `pm`
  configuration, and `docs/PM_CONTEXT.md` from recent work, sprint retros, or
  regressions. Load when asked to evolve, upgrade, or retro the PM/TPM setup,
  when a passive maturity trigger fires, or after a sprint or regression reveals
  new domain terms, stakeholders, protected paths, or eval KPIs. Never silently
  mutate files and never edit the static portable `SKILL.md` backbone with
  repo-specific details.
---

# PM Evolve

Evolve the repository's local PM/TPM layer (`devkit.json` and `docs/PM_CONTEXT.md`) through trigger-based progressive maturity (Stages 1 → 4) and sprint retros.

## The One Rule

**Propose, never silently mutate.** All project- and domain-specific tailoring lives in `devkit.json` (`pm`, `protected`, `eval_kpis`) and `docs/PM_CONTEXT.md` (or `AGENTS.md` if a new team-wide mandate is warranted). Never edit the static portable `SKILL.md` files with repo-specific details.

## Progressive Maturity Triggers

| Stage | Active Capabilities | Trigger to Propose Next Stage |
| :--- | :--- | :--- |
| **Stage 1 (Day 1)** | `meeting-notes-todo`, `docs/OPEN_QUESTIONS.md` | ≥2 `*-todo.md` files exist, or a new ask conflicts with an earlier note. |
| **Stage 2 (Active Build)** | + `docs/REQUIREMENTS.md`, `docs/ADR.md`, ephemeral Pre-Build Briefs | ≥10 graph nodes, ≥3 edge cases, or an `evals/` folder / benchmark appears. |
| **Stage 3 (Verified MDLC)** | + `pm/graph.json` compiler & CI checks, `docs/EDGE_CASES.md`, Drift Audit, `EVAL_LOG.jsonl` | Recurring stakeholder syncs or repeated domain/edge-case clarifications. |
| **Stage 4 (Tailored TPM)** | + Stakeholder Sync Briefs, `docs/PM_CONTEXT.md` (glossary, stakeholder map, repo-specific checks) | Ongoing evolution via explicit retro. |

## Procedure

1. **Inspect current state and recent activity.**
   - Read `devkit.json` (`pm.stage`, `pm.enabled`, `pm.eval_kpis`, `protected`).
   - Scan `docs/` (`OPEN_QUESTIONS.md`, `REQUIREMENTS.md`, `ADR.md`, `EDGE_CASES.md`, `PM_CONTEXT.md`, `*-todo.md`) and `evals/`.
   - Review recent history:
     ```bash
     git log -n 30 --oneline
     ```
   - If `evals/EVAL_LOG.jsonl` exists, inspect recent eval movement (`python3 -m devkit.eval_log diff`).

2. **Evaluate Stage 1 → 4 maturity triggers.** Compare observed repo state against the trigger table above. Identify whether a stage upgrade is warranted and what repo-local knowledge (domain glossary terms, stakeholder owners, lessons learned from regressions, newly discovered `eval_kpis`, or newly discovered `protected` paths) should be captured.

3. **Draft a concrete, minimal proposal.** Present a concise, reviewable change plan covering only what is justified:
   - **Stage upgrade & files to scaffold** (if upgrading—scaffold only the files required by the new stage).
   - **`docs/PM_CONTEXT.md` updates** (glossary terms, stakeholder map, recurring lessons learned, or repo-specific checks).
   - **`devkit.json` updates** (`pm.stage`, `pm.enabled`, `pm.eval_kpis`, or newly discovered `protected` paths with reasons).
   - **`AGENTS.md` update** (only if a genuine team-wide mandate is warranted; omit otherwise).

4. **Ask for FDE approval before writing, then verify.**
   - Use `AskUserQuestion` (Claude Code) or `ask_question` (Antigravity) to ask the FDE to approve all, part, or none of the proposal.
   - Apply only the approved changes. Never modify any `SKILL.md` file.
   - Verify after applying:
     - If Stage 3+ is enabled:
       ```bash
       python3 -m devkit.pm_graph build && python3 -m devkit.pm_graph check
       ```
     - Run repository policy tests (`pytest tests/test_repo_policies.py` and `pytest tests/test_pm_policies.py` if present).
   - Report the updated files and remind the FDE that once committed, all Claude Code and Antigravity sessions inherit the updated context immediately.
