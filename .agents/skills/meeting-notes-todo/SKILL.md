---
name: meeting-notes-todo
description: >-
  Distil raw meeting notes, call summaries, or transcripts (including
  auto-generated notes with a "Next steps" section) into a verified
  `<source-stem>-todo.md` action checklist grounded in the repository. Load when
  asked to make a todo list, action list, or checklist from meeting notes,
  transcripts, or recordings (Stage A intake before `pm-reconcile`). Do not use
  to design solutions, propose implementations, modify code, or update living
  requirements directly—this skill only distils and reconciles what the notes say.
---

# Meeting Notes to Todo

Distil raw meeting notes, call summaries, or transcripts into a clean, repository-grounded `<source-stem>-todo.md` checklist (Stage A intake). Stop for FDE verification before running `pm-reconcile`.

## The One Rule

**Distil, do not design.** Never propose an approach, recommend an option, or sketch an implementation. When the notes record an open choice, state that it is open and list the options exactly as the notes gave them. If you find yourself writing "Recommended", "we should", or a code diff, stop—you have left the task.

## Procedure

1. **Read the entire source file first.** Stop immediately if the file is empty (the write may not have landed). Auto-generated notes repeat themselves across a summary, a details section, and "Next steps", with each section dropping details the others keep; never just reformat "Next steps".

2. **Merge scattered mentions.** Combine all mentions of the same topic across the notes into a single item carrying what is wrong (or requested), why it matters, and what needs to happen.

3. **Reconcile contradictions explicitly.** When two parts of the notes disagree, state the reconciled reading and add a parenthetical note explaining that the sources differed (for example, `(notes differed: summary said X, details said Y)`). If the differing readings imply materially different work, flag the item for the clarifying round.

4. **Ground every item in the repository.** Check `docs/OPEN_QUESTIONS.md`, `docs/ADR.md`, `docs/REQUIREMENTS.md` (if present), existing todo docs, analyses that measured the issue, and the code files that hold the relevant behaviour. Cite concrete repository paths for each item, noting any ADR that already decides it (or the opposite).

5. **Separate Agreed vs. Implied items strictly.** Organize the checklist into two sections and never blend them:
   - **Agreed items:** Grouped by theme, honouring any ordering or priority stated in the notes.
   - **Implied by the notes, not stated in the meeting:** Inferred gaps or follow-ups, each explicitly flagged for a decision.
   - Add sub-tasks the notes skipped—prerequisites, follow-through, and especially a way to verify or measure that a behaviour change worked—as child checkboxes stating *what* must happen, never *how* to build it. Mark blocked items clearly.

6. **Ask one focused clarifying round before writing.** Ask the developer once before writing the file (using `AskUserQuestion` in Claude Code or `ask_question` in Antigravity). Ask **only** about the notes and scope: ambiguous wording, whose items to include, whether to drop stale items, or uncertain reconciliations. Never ask about technical solutions or generic "is this okay?" confirmations. Keep stale items by default unless told otherwise.

7. **Write `<source-stem>-todo.md` beside the source and stop for review.**
   - **Header metadata:** Link to the source file, attendees and date, an AI-generated note disclaimer if applicable, the scope line, and any stated ordering.
   - **Checklist format:** Every item uses `- [ ]`, nested at most one level for child sub-tasks, with a **bold leading imperative** (for example, `- [ ] **Confirm ...**`).
   - **Closing table:** End with a compact table of related repository files (`Path`, `Relevance` — covering ADRs, open questions, requirements, and code files).
   - **Human checkpoint:** Stop here so the FDE can review the checklist and fill in anything the transcript missed or garbled before running `pm-reconcile`.

## Conventions

- Check relevant `docs/` for staleness; flag (never draft) a superseding ADR when an item reverses an accepted ADR.
- Follow Conventional Commits when committing the todo file.
- **Passive maturity check:** At the end of the run, inspect `devkit.json` (`pm.stage`). If Stage 2 is not yet enabled and at least two `*-todo.md` files exist (or a new ask conflicts with an earlier note), append a single one-line suggestion to run `pm-evolve` to enable Stage 2 (`docs/REQUIREMENTS.md`, `docs/ADR.md`, and Pre-Build Briefs). Never scaffold files or edit `devkit.json` unprompted.
