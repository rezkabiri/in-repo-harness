# Architecture & Data Decision Records (`docs/ADR.md`)

This is an append-only log of significant design decisions for this repository.

## Type Legend

- **`Architecture`** — How the system is built, structured, or operated; external outputs and data semantics do not change.
- **`Data`** — What outputs contain, how inputs map into outputs, schemas/contracts, or dataset/evaluation policies.

## Rules

1. Number ADRs sequentially (`ADR-001`, `ADR-002`, …).
2. A branch's new ADR numbers are provisional until merged to the base branch; if another branch claimed the same number first, renumber on merge rather than reusing a number.
3. Never rewrite an `Accepted` ADR. To reverse or refine a decision, append a new ADR and update the old one's `Status` to `Superseded by ADR-NNN`.
4. Unresolved questions stay in `docs/OPEN_QUESTIONS.md` until a decision is reached.

## Standard Format

```markdown
## ADR-NNN: <Title>
- **Type:** Architecture | Data
- **Date:** YYYY-MM-DD
- **Status:** Proposed | Accepted | Superseded by ADR-NNN

### Context
What problem are we solving and what constraints apply?

### Options Considered
1. **Option A** — Pros / cons.
2. **Option B** — Pros / cons.

### Decision
What we chose and why.

### Consequences
Trade-offs, follow-up obligations, and operational impact.
```

---

## ADR-001: Content-Hashed Semantic Versions per Component
- **Type:** Architecture
- **Date:** 2026-04-01
- **Status:** Accepted

### Context
Every evaluation run and output produced by the repository needs a readable identifier that maps unambiguously back to the exact code, prompts, and default parameters that produced it.

### Options Considered
1. **Git commit SHA only** — Always exact, but unreadable to stakeholders, changes on unrelated commits, and does not distinguish breaking contract changes from internal refactors.
2. **Hand-maintained version numbers** — Readable, but drifts silently when an engineer or agent edits a file and forgets to bump the version.
3. **Content-hashed semantic versions (`VERSIONS.json`)** — Each declared component and group hashes its code, shared dependencies, and default params into a 16-hex SHA-256 digest mapped to a `MAJOR.MINOR.PATCH` version judged by effect on outputs.

### Decision
Use content-hashed semantic versions managed by `devkit/semver.py` and recorded in append-only `VERSIONS.json` maps, excluding `README.md` and `VERSIONS.json` from the hash.

### Consequences
- Any unmapped change to a component or shared contract is caught automatically by hooks and CI.
- Refactoring a shared file unmaps every dependent component, requiring a quick `patch` bump for unaffected components.

---

## ADR-002: Provisional Branch Versions with Reconcile and Confirm
- **Type:** Architecture
- **Date:** 2026-04-01
- **Status:** Accepted

### Context
When two branches independently modify the same versioned component from a common base, both append new entries to `VERSIONS.json`. Merging or rebasing creates version-number collisions and a new merged content hash that neither branch mapped.

### Options Considered
1. **Central version counter / CI-only bumping** — Avoids merge conflicts, but prevents local runs from having a version and breaks offline development.
2. **Manual conflict resolution in `VERSIONS.json`** — Error-prone; easy to leave duplicate hashes, broken bump sequences, or stale carried levels.
3. **Provisional branch entries + automated `reconcile` and explicit `confirm`** — Entries on `base_ref` are final; branch entries are provisional. `semver reconcile` collapses provisional entries onto `base_ref` using the largest provisional level and marks `confirmed: false`; `semver confirm` requires re-judging the carried level against the merged diff before pushing.

### Decision
Treat entries absent from `semver.base_ref` as provisional and resolve merge/rebase collisions strictly through `semver reconcile` followed by `semver confirm`.

### Consequences
- Base-branch version history remains immutable and linear.
- Engineers must re-verify carried version levels after a merge/rebase before pushing, preventing silent under-labeling when two changes interact.

---

## ADR-003: Keep Data Out of Git
- **Type:** Data
- **Date:** 2026-04-01
- **Status:** Accepted

### Context
Datasets, source documents, and run outputs are frequently generated or inspected during development. Committing them bloats git history permanently and risks leaking sensitive or customer data into code bundles.

### Options Considered
1. **Code review only** — Relies on human vigilance; once a large or sensitive file is pushed, purging it requires rewriting git history.
2. **Git LFS inside the repository** — Keeps large binaries out of packfiles, but still couples data lifecycle and access controls to the code repository.
3. **Strict no-data-in-git policy (`devkit/data_policy.py`) + object storage manifests** — Blocks data extensions and oversized files via hooks and CI, permits only tiny synthetic fixtures in `allowed`, and uses a shrinking grandfathered list for legacy files.

### Decision
Enforce a zero-data-in-git policy via `devkit/data_policy.py`, `AGENTS.md` mandate 8, and CI tests. Real datasets live in object storage under immutable versioned prefixes referenced by `DATA_MANIFEST.json`.

### Consequences
- Repository clones remain fast and safe to share.
- Tests that depend on real datasets must fetch them into a gitignored `data/` folder or skip with fetch instructions when absent.

---

## ADR-004: Keep Secrets and Credentials Out of Git
- **Type:** Architecture
- **Date:** 2026-04-01
- **Status:** Accepted

### Context
AI coding agents and developers routinely work with API keys, `.env` files, private keys, and cloud service-account JSONs. Accidental commits expose credentials permanently in git history.

### Options Considered
1. **`.gitignore` alone** — Easily bypassed by `git add -f`, non-standard filenames, or pasted inline keys in source files.
2. **Third-party secret scanners only (external binaries/SaaS)** — Strong detection, but adds external runtime dependencies and may not run before `git add` in agent sessions.
3. **Zero-dependency stdlib scanner (`devkit/secrets_policy.py`) + hooks + CI** — Blocks sensitive filenames and scans text files with high-confidence regexes before `git add`/`git commit`/`git push` and in CI, never printing matched secret values.

### Decision
Enforce a zero-dependency secrets policy via `devkit/secrets_policy.py` wired into the pre-commit/push hooks and CI tests, allowing only explicitly safe templates such as `.env.example` and synthetic test fixtures.

### Consequences
- Secrets are caught before staging or committing without requiring external packages.
- Violation output reports only `<path>:<line>: <rule_name>` so secrets are never echoed into agent logs or transcripts.

---

## ADR-005: Three-Layer Dual-Harness Defense-in-Depth Triad
- **Type:** Architecture
- **Date:** 2026-04-01
- **Status:** Accepted

### Context
Teams collaborate across multiple AI coding harnesses (Claude Code and Antigravity) alongside human developers. Guardrails implemented in only one layer or one agent leave blind spots.

### Options Considered
1. **Written mandates (`AGENTS.md`) only** — Zero tooling overhead, but agents and humans still make mistakes under long contexts.
2. **Agent-specific hooks only** — Catches interactive tool calls, but diverges across harnesses, misses manual shell work, and fails to protect CI.
3. **Three-layer triad (`AGENTS.md` + unified `devkit/hooks.py` + CI `pytest`)** — Every rule is documented as a mandate, enforced interactively by one shared stdlib hook entry point wired into both `.claude/settings.json` and `.agents/hooks.json`, and verified over repo state in CI. Hooks ask (never silently `allow`, never hard-block, and fail-safe to `ask` on internal errors).

### Decision
Implement every guardrail across all three layers through one root config (`devkit.json`) and one dual-harness hook entry point (`devkit/hooks.py`), keeping skills byte-identical across `.claude/skills/` and `.agents/skills/`.

### Consequences
- Consistent protection regardless of which agent or human edits the repository.
- Both skill directories must stay byte-identical (enforced by tests) and hooks must always preserve each harness's native permission model.
