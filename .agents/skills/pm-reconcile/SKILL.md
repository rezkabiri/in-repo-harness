---
name: pm-reconcile
description: >-
  Reconcile verified `*-todo.md` checklists or stakeholder notes (Slack, email,
  tickets) into the living requirement graph (`docs/REQUIREMENTS.md`,
  `docs/EDGE_CASES.md`, `docs/ADR.md`, `docs/OPEN_QUESTIONS.md`) and rebuild
  `pm/graph.json`. Load during Stage B intake after FDE review of a
  `<meeting>-todo.md` file or when folding new stakeholder asks, edge cases, or
  decisions into repository docs. Do not use on raw unverified meeting
  transcripts (run `meeting-notes-todo` first) or to implement application code.
---

# PM Reconcile

Reconcile verified `<meeting>-todo.md` files or stakeholder notes into the repository's structured Markdown requirement graph (Stage B intake). Never silently mutate `docs/`—always propose changes for FDE approval first.

## Procedure

1. **Load configuration and current graph state.** Read `devkit.json` (`pm` and `semver` sections), `docs/PM_CONTEXT.md` (if present), and existing `docs/REQUIREMENTS.md`, `docs/EDGE_CASES.md`, `docs/ADR.md`, and `docs/OPEN_QUESTIONS.md`.

2. **Read the verified input.** Read the FDE-reviewed `<meeting>-todo.md` or pasted Slack/email/ticket notes. If given raw unverified meeting notes or a transcript, stop and recommend running `meeting-notes-todo` first.

3. **Classify every item against existing graph nodes.** Map each item to one of four classifications:
   - **New `REQ-NNN`:** No overlap with existing requirements (`Status: Proposed | Active | Blocked | Implemented | Superseded | Dropped`).
   - **Branch `EC-NNN`:** Specializes or overrides an existing `REQ-NNN` (`Status: Active | Absorbed | Retired`). Include `Excepts: REQ-NNN` or `Refines: REQ-NNN`, `Scope:` (for example, `locale=de`), and `Verified-By:` (synthetic test/fixture path, `EVAL:<case_id>`, or `UNVERIFIED` if no fixture exists yet). In Stage 2, edge cases may live inline under their parent `REQ-NNN`; in Stage 3+, record them in `docs/EDGE_CASES.md`.
   - **Reinforcement:** Confirms an existing `REQ-NNN` or `EC-NNN` without changing its meaning—append the new `Source:` citation.
   - **Conflict / Supersede:** Contradicts an existing `REQ-NNN` or `ADR-NNN`. Add `Conflicts-With:` and open a blocking `OQ-NNN` if undecided, or propose a `Supersedes:` edge (plus a superseding `ADR-NNN` if reversing an accepted ADR) if already decided.

4. **Check blast radius for modified or superseded nodes.** For any existing node that will be modified, superseded, or flagged with a conflict, run:
   ```bash
   python3 -m devkit.pm_graph blast-radius <ID>
   ```
   (If Stage 3+ is not yet enabled, scan Markdown references manually.) Surface all cascading `REQ`, `EC`, `ADR`, and `COMP:<name>` impacts.

5. **Present the proposal and ask for FDE approval.** Show a concise table with columns `Action`, `Target ID`, `Summary`, `Edges / Components`, and `Blast Radius / Notes`. Ask for explicit approval (using `AskUserQuestion` in Claude Code or `ask_question` in Antigravity) before editing any file.

6. **Apply approved Markdown updates and rebuild the graph.** Write only the approved changes using the strict bold-key metadata format so `pm_graph.py` parses them deterministically:
   ```markdown
   ## REQ-004: Split multi-rate VAT blocks
   - **Status:** Active
   - **Components:** COMP:parse, COMP:formatter
   - **Depends-On:** ADR-002
   - **Source:** docs/meetings/2026-03-10-sync-todo.md
   - **Verified-By:** tests/test_vat.py::test_split_rates

   Invoices containing multiple VAT rates must output one tax object per rate rather than a summed total.
   ```
   - Link components at the `COMP:<name>` level matching `semver` names in `devkit.json`.
   - Omit optional metadata keys (`Supersedes:`, `Conflicts-With:`, `Decided-By:`, `Excepts:`, `Refines:`, `Scope:`) when empty.
   - Keep `docs/ADR.md` append-only; never rewrite an accepted ADR.
   - When Stage 3+ is enabled, rebuild and validate the compiled graph:
     ```bash
     python3 -m devkit.pm_graph build && python3 -m devkit.pm_graph check
     ```

7. **Passive maturity trigger check.** Inspect `devkit.json` (`pm.stage`). If Stage 3 is not yet enabled and the repo now has at least 10 graph nodes, at least 3 edge cases, or an `evals/` folder/benchmark, append a single one-line suggestion to run `pm-evolve` to enable Stage 3 (`pm/graph.json`, `docs/EDGE_CASES.md`, Drift Audit, and `EVAL_LOG.jsonl`). Never scaffold files or edit `devkit.json` unprompted.
