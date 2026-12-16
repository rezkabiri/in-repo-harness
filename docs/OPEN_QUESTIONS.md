# Open Questions (`docs/OPEN_QUESTIONS.md`)

Living tracker for unresolved product, architecture, and data questions (`OQ-NNN`).

## Usage

1. Add a new `OQ-NNN` block whenever a meeting, PR, or requirement leaves a material question undecided.
2. Keep `Status` as `Open` until the team resolves or drops the question.
3. When resolved, record the outcome in `docs/ADR.md` (for design/data decisions) or `docs/REQUIREMENTS.md` (for product requirements), update `Status` to `Resolved`, and link the resulting `ADR-NNN` or `REQ-NNN`.
4. Do not delete resolved questions; keep them for provenance so `pm_graph.py` can trace history.

## Format

```markdown
## OQ-001: <Short question title>
- **Status:** Open | Resolved | Dropped
- **Owner:** <Name or role>
- **Components:** COMP:<name>
- **Source:** docs/meetings/YYYY-MM-DD-sync-todo.md
- **Decided-By:** ADR-NNN

Concise statement of the unresolved question, the options currently on the table, and what is blocked until it is answered.
```

*(Omit optional metadata keys such as `Components:`, `Depends-On:`, or `Decided-By:` when empty.)*

---

<!-- Add active OQ-NNN entries below this line. -->
