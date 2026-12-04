# Agent Dev Kit: specification

A specification for a small, project-agnostic kit of **repository rules, agent hooks and agent skills** for teams
that develop software with AI coding agents (Claude Code, Antigravity, or both). It is written for an AI coding
session to **build the kit from scratch** in a new repository, and for humans to review what that session builds.

It describes behaviour, file formats, commands and acceptance checks, not code. Where it says **must**, the rebuild
must do it; where it says *may*, the choice is the implementer's.

---

## 0. How to use this spec (instructions to the building agent)

1. Read the whole spec before writing anything. Then ask the developer, in one round, about anything the target
   project must decide (section 12 lists the usual questions). Do not ask about things this spec already settles.
2. Build in the order of section 13. After each part, run its acceptance checks (section 11).
3. Keep the implementation dependency-free: one interpreted language's standard library (Python 3.9+ is the reference
   choice), plus `git`. No third-party packages, no `jq`.
4. Do not invent project specifics. Anything project-specific (paths, bucket names, branch names, component names)
   lives in the one configuration file or in clearly marked `<placeholders>`.
5. Ship a tiny working example (two components and a group) so the kit's own tests run inside the kit itself, and
   document how to remove it on install.

---

## 1. Principles

- **Three layers per rule.** Every enforced rule exists as (a) a written **mandate** in `AGENTS.md`, which binds every
  agent and human that reads it; (b) a **hook** that makes the agent ask the developer before acting, in each
  supported agent; and (c) where the rule is checkable over the repository, a **test** that binds CI. A rule with no
  test (protected paths) relies on the mandate and the hook.
- **Hooks ask, never block.** A hook either lets a tool call through or makes the agent prompt the developer with a
  one-line reason. The developer always decides. A hook that crashes must **ask** (with the error as the reason),
  never silently let the call through and never wedge the session.
- **One configuration file** at the repository root (reference name `devkit.json`) drives every rule. Adopting the
  kit means editing configuration, not code. Keys starting with `_` are comments and are ignored.
- **One hook entry point** serves every agent. It detects which agent sent the event and answers in that agent's
  protocol (section 4).
- **Append-only history.** Version maps are appended to, never edited by hand; only the merge tools (section 6.7) may
  rewrite entries, and only entries that exist on the current branch alone.
- **Judge by effect, not size.** Version levels are judged by what a change does to outputs, not by how large the
  diff is.

---

## 2. Repository layout to produce

```
<root>/
  devkit.json                     the one configuration file (section 3)
  devkit/                         the tools (reference: Python modules, run as `python -m devkit.<tool>`)
    config.py                     finds the root, loads devkit.json
    semver.py                     component versions (section 6)
    data_policy.py                the data rule (section 7)
    hooks.py                      the hook entry point for every agent (section 4)
    data_grandfathered.txt        files tracked before the data rule (may only shrink)
  .claude/settings.json           Claude Code hook wiring
  .claude/skills/<name>/SKILL.md  skills, Claude Code copy
  .agents/hooks.json              Antigravity hook wiring
  .agents/skills/<name>/SKILL.md  skills, Antigravity copy (identical to the Claude Code copy)
  AGENTS.md                       mandate template (section 9.1)
  docs/ADR.md                     decision log with type legend and seed ADRs (section 9.2)
  tests/test_repo_policies.py     the rules checked over the whole checkout (kept on install)
  tests/devkit/                   the kit's own unit tests, on scratch repositories
  example/                        two tiny components and a group (deleted on install)
  README.md                       what it is, install, configuration, commands, limits
```

Rules for the layout:
- The repository root is the folder that holds `devkit/`, unless the environment variable `DEVKIT_ROOT` names
  another (the tests use this to point the tools at scratch repositories, including in subprocesses).
- No empty package marker files (no empty `__init__.py`); the tool folder is a namespace package.
- The test files put the root on the import path themselves, so they run from the root with a plain `pytest`.

---

## 3. Configuration file: `devkit.json`

Every section is optional; a missing section turns its rule off.

```jsonc
{
  "protected": [
    {"glob": "src/<pkg>/schemas/*", "reason": "The output contract (AGENTS.md mandate 1)."}
  ],
  "data_policy": {
    "max_bytes": 1000000,
    "extensions": [".csv", "..."],        // replaces the default list (section 7.1)
    "extra_extensions": [".dta"],         // or adds to it
    "name_patterns": ["*_raw.json"],      // data by file name
    "allowed": ["tests/fixtures/*"],      // fixtures kept on purpose; still under max_bytes ...
    "allowed_large": ["tests/golden/*"],  // ... unless also listed here
    "grandfathered": "devkit/data_grandfathered.txt"
  },
  "semver": {
    "base_ref": "origin/main",            // the ref whose map entries are final
    "components": {
      "parse": {"paths": ["src/<pkg>/parse"], "params": {"model": "m1"}, "map": "src/<pkg>/parse"}
    },
    "groups": {"pipeline": {"components": ["parse", "summarize"], "map": "src/<pkg>"}},
    "shared": ["src/<pkg>/common.py"],    // hashed by every component
    "unhashed": ["CHANGELOG.md"],         // file-name patterns never hashed (besides README.md, VERSIONS.json)
    "provider": "<module>:<function>",    // optional: returns more components, same shape as "components"
    "pythonpath": ["src"]                 // folders put on the import path before loading the provider
  }
}
```

- Glob patterns use shell-style matching on the **root-relative path with forward slashes**, where `*` also crosses
  folder boundaries. `name_patterns` match the file name only.
- The provider exists for projects whose components are defined in code. If it imports project dependencies, the
  hooks must run under the project's interpreter: the hook commands use `$DEVKIT_PYTHON` when set, else `python3`.

---

## 4. Agent integration (hooks)

### 4.1 The entry point

`devkit/hooks.py <check> [<check> ...]` reads one hook event (JSON) on stdin, runs the named checks, and writes one
decision. Checks: `protected`, `versions`, `data`. Several checks in one call produce **one** decision whose reason
joins the individual reasons with ` | `. Unparseable input is treated as an empty event. An unknown check name prints
usage and exits 2. Otherwise the process always exits 0; the decision is in stdout.

Each check returns a reason string (ask) or nothing (pass). An exception inside a check becomes the reason
`The <check> hook failed (<ExceptionType>: <message>); check by hand before going on.`

### 4.2 Normalising the event

Detect the agent from the event shape and reduce it to `{file_path, command, cwd}`:

| Agent | Event shape | file_path | command | cwd |
|---|---|---|---|---|
| Claude Code | `{"tool_name", "tool_input": {...}, "cwd"}` | `tool_input.file_path`, else `tool_input.notebook_path` | `tool_input.command` | `cwd` |
| Antigravity | `{"toolCall": {"name", "args": {...}}, "cwd", "workspacePaths", ...}` (camelCase) | first non-empty of `args.TargetFile`, `AbsolutePath`, `FilePath`, `Path`, `file_path`, `path` | first of `args.CommandLine`, `Command`, `command` | `args.Cwd`, else `cwd` |

Relative file paths are resolved against `cwd` (else the root). Paths outside the root are ignored by every check.

### 4.3 Replying

| Agent | Ask | Pass |
|---|---|---|
| Claude Code | `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask", "permissionDecisionReason": "<reason>"}}` | print nothing |
| Antigravity | `{"decision": "force_ask", "reason": "<reason>"}` (always prompts, ignoring cached approvals) | `{"decision": "ask"}` |

For Antigravity, the pass answer **must** be `ask`, which leaves Antigravity's own permission rules and "always
allow" cache in charge. The hook must **never** answer `allow` (that would skip the agent's own permission checks) or
`deny` (hooks never block).

### 4.4 Wiring

**Claude Code** (`.claude/settings.json`, `hooks.PreToolUse`), commands run with `$CLAUDE_PROJECT_DIR` set:

| Matcher | Command | Timeout (s) |
|---|---|---|
| `Edit\|Write\|MultiEdit\|NotebookEdit` | `"${DEVKIT_PYTHON:-python3}" "$CLAUDE_PROJECT_DIR/devkit/hooks.py" protected` | 10 |
| `Bash` | `... hooks.py versions` | 120 |
| `Bash` | `... hooks.py data` | 60 |

Give each a short `statusMessage`.

**Antigravity** (`.agents/hooks.json`): a JSON object of *named* hooks, each with a `PreToolUse` list of
`{"matcher": <regex on tool name>, "hooks": [{"type": "command", "command": ..., "timeout": <s>}]}`. Commands run
via `sh -c` with the working directory set to the folder holding `hooks.json` (`.agents/`), so refer to the tools
relatively:

| Hook name | Matcher | Command | Timeout (s) |
|---|---|---|---|
| `devkit-protected-paths` | `write_file\|edit_file\|write_to_file\|replace_file_content\|multi_replace_file_content` | `"${DEVKIT_PYTHON:-python3}" ../devkit/hooks.py protected` | 10 |
| `devkit-git-checks` | `run_command` | `"${DEVKIT_PYTHON:-python3}" ../devkit/hooks.py versions data` | 120 |

The shell checks are combined into one Antigravity hook so a tool call gets exactly one decision. Antigravity loads
hooks and skills at start-up, so it must be restarted after installing.

The tool names and argument names above are the ones each agent documents at the time of writing; if a release
renames them, only the matchers and the argument lists in section 4.2 change. Verify both against the agent's current
hooks documentation during the build.

### 4.5 Command detection

Shell checks inspect the command text: `git commit` and `git push` (substring match) for `versions`; `git add` and
`git commit` for `data`. For `git add`, extract the arguments of every `git add` in the command line: split at `&&`,
`||`, `;`, `|` and newlines; tokenise each part with shell quoting rules (falling back to whitespace on a quoting
error); after a `git` token, skip git's own `-C <x>` / `-c <x>` options; if the next token is `add`, the rest of that
part are its arguments. A quoted commit message that contains the words "git add" must not count.

---

## 5. Rule A: protected paths

- `devkit.json` `protected` is a list of `{glob, reason}`.
- The `protected` check asks when the normalised file path, made root-relative, matches any glob. Reason:
  `Protected path <rel> (matches <glob>): <reason>` (reason defaults to `see AGENTS.md`).
- It covers the agents' file-writing tools only; a shell command that writes a file is not seen (documented limit).
- No test: an approved edit to a protected file is legitimate.
- Mandate 1 (section 9.1) says when such an edit is allowed.

---

## 6. Rule B: semantic versions per component

### 6.1 Purpose

Every result the project produces must be able to name the code that produced it, readably. Each **component** gets
a content hash; each hash its code has ever had maps to exactly one **semantic version**. A **group** (for example an
end-to-end pipeline of several components) is versioned on its own.

### 6.2 Components and their hash

- Components come from `semver.components`, then the provider's (provider entries override on name clash).
- A component's **files**: every file under each of its `paths` plus every `semver.shared` path, walking folders
  recursively, skipping folders `__pycache__`, `.git`, `.pytest_cache`, `.mypy_cache`, `node_modules`, skipping
  files ending `.pyc`, `.pyo`, `.tmp`, and skipping file names matching `README.md`, `VERSIONS.json` or any
  `semver.unhashed` pattern. A configured path that does not exist is an **error** naming it (never an empty hash).
- **Component hash**: first 16 hex characters of SHA-256 over, in order: the name, a NUL, the params serialised as
  canonical JSON (sorted keys, no spaces), a NUL, then for each file sorted by root-relative path: the relative path,
  a NUL, the byte length, a NUL, the bytes. The params default to the component's `params`.
- **Group hash**: first 16 hex characters of SHA-256 over lines `<component>=<component hash>` joined by newlines,
  in the group's declared component order.
- The maps are excluded from every hash, so recording a version never changes the hash it records. Editing a README
  never changes a hash.

### 6.3 Maps

- A component's map is `VERSIONS.json` in its `map` folder; default: its first path if that is a folder, else that
  path's parent folder. A group's map is in its `map` folder. Several names may share one map file.
- Format: `{ "<name>": [entry, ...] }`, oldest first, written with 2-space indent, UTF-8, trailing newline, atomically
  (write a temp file, then rename).
- Entry: `{"version": "1.1.0", "hash": "<16 hex>", "level": "minor", "date": "YYYY-MM-DD", "reason": "<one line>"}`.
  A group entry adds `"components": {"<component>": "<its version>", ...}` naming every member.
- A rebased entry (section 6.7) adds `"rebased": {"onto": "<ref>", "was": [{"version", "hash"}, ...],
  "confirmed": false | {"by", "date", "carried", "reason"}}`.

### 6.4 Levels and validity

| Level | When | Examples |
|---|---|---|
| `major` | the output contract or its meaning changes | a schema field added, removed, renamed or reinterpreted; a different set of output files |
| `minor` | outputs are expected to change within the contract | a prompt, a model, a default param, a rubric, logic, a bug fix that changes outputs |
| `patch` | no output change is intended | a refactor, comments, imports, a shared file the component hashes but doesn't use for this behaviour |

The first entry is `1.0.0` with level `initial`. Every later entry's version is the previous version bumped by its
level (major → `X+1.0.0`, minor → `X.Y+1.0`, patch → `X.Y.Z+1`). A map is **well formed** when every entry has all
five fields, versions are `MAJOR.MINOR.PATCH`, the sequence follows the bump rule, no hash appears twice, and every
group entry's `components` names exactly the group's members. The validator returns a list of human-readable
problems (empty when valid), e.g. `<name> entry 3 (1.2.1): a patch bump should give 1.1.1`.

### 6.5 Labels

`label(name, params)` returns the version, or `version+<canonical JSON of the params that differ from the defaults>`
(e.g. `1.0.3+{"notes":false}`), so a run with overrides is still named by mapped code plus its settings.

### 6.6 Commands

`python -m devkit.semver <command>`; `REF` defaults to `semver.base_ref` (`origin/main` if unset).

| Command | Behaviour |
|---|---|
| `status [--json]` | per name (components, then groups): map path, current hash, mapped version or `UNMAPPED`, latest entry |
| `add NAME LEVEL --reason "..."` | append the current hash as the next version (first entry: `1.0.0`, level `initial`, whatever LEVEL says); a group entry records its members' current versions (a member that is unmapped is an error). **Refuses** a hash already mapped (`<name>: hash <h> is already <version>`); a non-first entry needs `major|minor|patch` |
| `check` | exit 1 if any name's current hash is unmapped, naming each as `<name> (<hash>, <map path>)` and pointing to the `version-components` skill; also exit 1 on a map with git conflict markers |
| `check --against REF` | additionally exit 1 if the maps need reconciling onto REF, or if a carried level is unconfirmed (6.7) |
| `reconcile [--onto REF] [--from REF ...] [--dry-run]` | rebuild the maps after a merge or rebase (6.7); print one line per changed name (`name action was -> version map`); then run `check` |
| `confirm NAME [LEVEL] --reason "..." [--onto REF]` | re-judge a carried level (6.7) |

Errors print to stderr with exit 1, never a stack trace.

### 6.7 Branches, merges and rebases

Branches record versions independently, so a branch's entries are **provisional** until they reach REF; REF's
entries are **final**. Two branches cut from 1.0.1 may record 1.1.0 (minor) and 1.0.2 (patch). Once the first
merges, the second's 1.0.2 trails REF's 1.1.0 and the merged code has a hash neither side mapped; git usually
reports a conflict in the map.

Definitions, per name, with `target` = REF's entries and `branch` = this branch's:
- **provisional** = branch entries whose hash `target` lacks.
- **behind** = there are provisional entries, and either the branch's first `len(target)` hashes differ from
  `target`'s, or the first provisional entry is not numbered as a correct bump of `target`'s latest.

**Reading conflicted maps.** A map whose text contains lines starting `<<<<<<<`, `|||||||`, `=======` or `>>>>>>>`
is conflicted. Normal reads refuse it with an error that says to reconcile. The reconcile reader splits it into its
two sides (common lines go to both; `ours` and `theirs` hunks to their side; a diff3 `base` hunk to neither), parses
each, and takes their **union**: entries in order of first appearance, one per hash.

**`reconcile`.** For every map file: gather the branch's entries from the working tree (both sides if conflicted)
plus the map at each `--from` ref (e.g. `ORIG_HEAD` after a rebase that took REF's side of the maps), as a union;
read `target` from REF (`git show REF:<path>`; an absent file is empty; an unknown ref is an error). Process
components first, then groups. Per name:
- **unchanged**: no provisional entries, or not behind (and no source of entries was behind on its own): keep the
  longer of branch and target.
- **dropped**: the merged code's current hash is already in `target`: the result is `target`.
- **rebased**: the result is `target` plus **one** new entry for the current hash, bumped from target's latest by
  the **largest** level among the provisional entries (`patch` if none), reason = the provisional reasons joined by
  `; ` without duplicates, `rebased = {"onto": REF, "was": [their versions and hashes], "confirmed": false}`. A
  rebased group entry's `components` names the members' reconciled versions.
- Names in a map that the configuration no longer declares are kept as they are.
Write each map only if it changed, was missing, or had conflict markers. `--dry-run` writes nothing.

**Why confirm.** A carried level was judged against the branch's old base and can be wrong once both sides meet (a
"patch" that reorders prompt assembly becomes a real change once the other side's new prompt part exists; a branch's
"minor" may duplicate a fix REF already has). Under-labelling is the harmful direction, and a final entry can never
be edited, so the level is re-judged while it is still provisional.

**`confirm NAME [LEVEL] --reason`.** Requires a reason. Refuses if the map is behind (reconcile first); if the name's
rebased entry is already in REF (`REF already has <v>, and the base's entries are final`); or if there is no
provisional rebased entry. Otherwise, on the latest provisional rebased entry: keep its level (no LEVEL) or set it;
renumber it and every later entry from their predecessors; set
`rebased.confirmed = {"by": <git user.name or $USER>, "date", "carried": <old level>, "reason"}`. For every group the
name belongs to, update the provisional group entries whose `components` named a renumbered version, and if such an
entry is itself rebased, set its `confirmed` back to `false` (its end-to-end level was judged with the old number),
so groups are confirmed last.

**Checks.**
- **stale(REF)**: lists maps with conflict markers and names that are behind:
  `<name>: this branch recorded <versions> before REF's <version> (<map>)`.
- **unconfirmed(REF)**: lists provisional entries with `rebased.confirmed` falsy: `<name> <version> (<level>)`.
  An unconfirmed entry that already reached REF is final and never reported.
- `check --against REF` fails on either, before the unmapped check.

### 6.8 Hook

The `versions` check runs only if `semver` declares components or a provider:
- on `git commit`: `semver check`, so provisional entries are fine;
- on `git push`: `semver check --against <base_ref>` when that ref exists locally, else plain `check`.

It runs the check in a subprocess with the kit on the import path. On failure it asks with
`Semantic versions: <last line of output> Run the version-components skill first.`

### 6.9 Repository tests (kept on install)

- Every declared name has a version for its current code.
- Every map is well formed (one test case per name).

---

## 7. Rule C: no data in git

### 7.1 Classification

A tracked path breaks the rule when, in this order:
1. its size exceeds `max_bytes` (default 1,000,000) and it matches no `allowed_large` pattern →
   `<x.x> MB, over the <limit> MB limit`;
2. it matches an `allowed` or `allowed_large` pattern → fine;
3. its lower-cased name ends with a data extension → `a data file`;
4. its name matches a `name_patterns` pattern → `a data file by its name`.

Default extensions: `.csv .tsv .jsonl .ndjson .gz .zip .tar .tgz .bz2 .xz .7z .parquet .feather .arrow .avro .orc
.xlsx .xls .pdf .pkl .pickle .npy .npz .h5 .hdf5 .db .sqlite .log .bin`.

Paths listed in the **grandfathered** file (one per line, `#` comments, blank lines ignored; a missing file means
empty) are exempt. The list may only shrink.

### 7.2 Modes

`python -m devkit.data_policy [mode]`, exit 1 with one `<path>: <why>` line per violation plus a summary line that
points to the `data-out-of-git` skill; exit 0 when clean.

| Mode | Paths checked | Sizes from |
|---|---|---|
| (none) | every tracked file (`git ls-files -z`) | working tree |
| `--staged` | added, copied, modified or renamed in the index (`git diff --cached --name-only --diff-filter=ACMR -z`) | the staged blobs, all in one `git cat-file --batch-check` call |
| `--would-add -- PATH...` | what `git add PATH...` would stage, from `git add --dry-run` (honours `.gitignore`); no paths, `-A` or `--all` mean `.` | working tree |
| `--paths-only` | as above, printing bare paths only, exit 0 (to seed the grandfathered file on install) | |

### 7.3 Hook

The `data` check asks on:
- `git add`: the would-add violations of the extracted arguments (4.5);
- `git commit`: the staged violations.

A command doing both checks both, with duplicates removed. Reason: `Data in git: <first 5 violations>[; and N more].
<N> file(s) break the data rule ...`.

### 7.4 Repository tests (kept on install)

- No tracked file breaks the rule.
- Every grandfathered path is still tracked, so moving a file out must also remove its line and the list shrinks.

---

## 8. Skills

Each skill is a folder with a `SKILL.md`, which starts with YAML front matter holding `name` (lower-case, hyphenated)
and `description` (what it does and **when to use it**, with the trigger phrases and error messages that should
activate it). The body is a numbered procedure. Keep the main file focused; move bulky reference material to a
`references/` subfolder if needed.

Skills are written agent-neutrally: name both agents' equivalents where a tool matters (e.g. the question tool is
`AskUserQuestion` in Claude Code and `ask_question` in Antigravity). They exist twice, in `.claude/skills/` and
`.agents/skills/`, **byte-identical**; edit one and copy it over the other, and a test fails while they differ.

### 8.1 `version-components`

**Triggers:** before committing a change to a versioned component's code, prompts, schema, rubric or default params;
when `semver check`, the repository tests or the commit hook report unmapped code; when asked to version, bump or
release; after a merge or rebase that conflicts in a `VERSIONS.json`; when `check --against` or the push hook says
the maps need reconciling or confirming. It records versions; it never changes code.

**Must contain:**
- **The one rule:** judge by effect on outputs, not diff size; when evidence doesn't settle a level, ask the developer
  and say what you would pick and why.
- The level table (6.4). A group's level is judged on its own, by end-to-end effect.
- **Procedure:**
  1. `status --json`; stop if nothing is unmapped.
  2. Per unmapped name, find the commit that recorded its latest hash (`git log -S'<hash>' -- <map>`), list the
     files its hash covers, and diff them from that commit to the working tree; default params live in the config.
  3. Expect one edit to unmap several components (whole folders and shared files are hashed): judge each separately,
     most get `patch`.
  4. Judge from the diff, not the commit message. A change to a protected file needs the developer's prior explicit
     approval: stop and ask if absent.
  5. Judge each affected group after its members.
  6. Record with `add`, components before groups, one-line reasons drawn from the diff. Never hand-edit a map; one
     version per hash (record again if code changes again); don't cite a branch's provisional ADR number in a reason.
  7. Verify with `check --against <base>` and the tests; report a table of name, old → new, level, reason, flagging
     uncertain levels.
- **Merge procedure (6.7):**
  1. Resolve code conflicts first.
  2. `reconcile --dry-run`, then `reconcile`, with `--from ORIG_HEAD` when a rebase took the base's side of the maps.
     Never keep both sides of a map conflict by hand.
  3. Confirm every rebased name, components before groups: diff the base's latest code against the merged tree,
     then `confirm` with or without a new level.
  4. Gather evidence for a carried `patch` from whatever compares outputs before and after (golden files, request
     capture); ask the developer when it doesn't settle.
  5. Verify. In a multi-commit rebase, reconcile once at the end.
- **Conventions:** record versions in the same commit as the change; a `major` change needs an ADR; `minor`/`major`
  usually need doc updates.

### 8.2 `data-out-of-git`

**Triggers:** before adding, generating or committing any data file or any file over the size limit; when the data
check or hook reports "data in git"; when code needs data that isn't in the checkout; when moving grandfathered data
out.

**Must contain:**
- **Why:** every clone, worktree and code bundle carries committed data forever (history keeps removed files), and
  anything that ships the code ships the data.
- The rule (7.1) and where its settings live.
- **Procedure:**
  1. Run and analysis outputs go outside the repo or to a gitignored folder; inputs the code reads go to object
     storage (S3, GCS, Azure Blob, or any artifact store).
  2. Use one prefix per dataset and version (`<dataset>/<version>/`). Uploads are create-only, so a published
     version never changes; upload concurrently.
  3. Commit a small manifest beside the code (`DATA_MANIFEST.json`: storage prefix, and per file its path, `bytes`
     and `sha256`) and a fetch script that downloads missing or changed files, verifying sha256, into a gitignored
     `data/<package>/` outside the source tree.
  4. Tests that need the data skip with the fetch command when it is absent; always-run tests use tiny synthetic
     fixtures under an `allowed` pattern.
  5. Docs point at the storage location (as clickable links where the store has a web console) and the fetch
     command.
  6. Moving existing data out: upload, repoint, `git rm --cached`, gitignore, remove its grandfathered line. Purging
     history needs a coordinated force-push, never done alone.
  7. Run the data check before committing.
- **Never:** commit source documents, dumps, model outputs or run results; raise the limit, widen `allowed` or grow
  the grandfathered list to pass a check (that is the developer's decision, recorded in an ADR); put data inside the
  source package.

### 8.3 `meeting-notes-todo`

**Triggers:** asked to make a todo list, action list or checklist from meeting notes, a call summary or a recording's
notes, including auto-generated ones with a "Next steps" section. It distils and reconciles; it does not design.

**Must contain:**
- **The one rule:** distil, do not design. Never propose an approach, recommend an option or sketch an
  implementation. When notes record an open choice, say it is open and name the options as the notes gave them. If
  you are writing "Recommended", "we should" or a diff, you have left the task.
- **Procedure:**
  1. Read the whole file first; stop if it is empty (the write may not have landed). Auto-generated notes repeat
     themselves in a summary, a details section and next steps, each with something the others drop; never just
     reformat "Next steps".
  2. Merge scattered mentions of one topic into one item carrying what is wrong, why, and what to do.
  3. Reconcile contradictory wordings, state the resolution, and add a parenthetical that the sources differed; ask
     if the readings imply materially different work.
  4. Ground every item in the repository: existing open-questions or todo docs, ADRs that decide it (or the
     opposite), analyses that measured it, the files that hold the behaviour, each named with a path.
  5. Two sections, never blended: the agreed items grouped by theme, and "Implied by the notes, not stated in the
     meeting" (each flagged for a decision). Honour any ordering the notes state. Add the sub-tasks the notes skip
     (prerequisites, follow-through, and especially a way to measure that a behaviour change worked) as children,
     stating what must happen, never how to build it; keep adding them as the list is worked, and mark blocked items.
  6. Ask the user once, before writing, about the notes only (ambiguity, scope such as whose items and stale items,
     uncertain reconciliations), never about solutions or "is this okay?". Keep stale items by default.
  7. Write `<source-stem>-todo.md` beside the source. Header: link to the source with attendees and date, an
     AI-generated note if applicable, the scope line, any stated ordering. Every item is `- [ ]`, nested one level
     where it has parts, with a bolded leading imperative; close with a small table of related repository material.
- **Conventions:** check docs for staleness; flag (not draft) a superseding ADR when an item reverses one;
  Conventional Commits.

---

## 9. Governance templates

### 9.1 `AGENTS.md` mandate template

A header saying the mandates take precedence over general workflows, a comment explaining the three-layer pattern
and how to adapt the template (fill `<placeholders>`, drop unwanted mandates, renumber references in the skills),
then these numbered mandates. Each has **Mandate**, and where useful **Why**, **Action** and **Enforcement** lines.

1. **Protected files.** Never modify a file matching a `protected` glob unless the developer directly asked for that
   change. Not as a side effect of another task, however reasonable. If a task seems to need it: stop, state what
   must change and why, confirm the exact wording, then edit; never bundle it into an unrelated commit; record an
   ADR. *Why:* contracts and schemas are what downstream code and consumers depend on, and small wording changes in
   them silently change behaviour. *Enforcement:* the protected hook in both agents (file tools only); the mandate
   binds everything else.
2. **Concurrency.** Scripts for data processing, file extraction or API calls use multithreaded or asynchronous
   concurrency.
3. **Source control.** Conventional Commits (`<type>[scope]: <description>`, at most two sentences, ideally one);
   agents do not add themselves as co-authors.
4. **Documentation maintenance.** Before committing, check every `README.md` and `docs/` for staleness and update them
   in the same change.
5. **ADR tracking.** Record significant design choices between options in `docs/ADR.md` with options, pros and cons,
   date and reason, concisely, typed `Architecture` or `Data`.
6. **Contributing.** No empty package marker files; organise modularly; keep documents (design notes, analyses,
   meeting notes, todos) out of `src/`, under `docs/`; a package's own README stays beside its code.
7. **Semantic versions.** Version every changed component and its groups with the skill or `semver add`, in the same
   commit as the change; never edit or delete an entry the base has; after a merge or rebase, only `reconcile`
   renumbers; before pushing, `confirm` each carried level. *Enforcement:* repository tests plus the commit/push hook.
8. **No data in git.** Never commit data files, source documents, model outputs, run results, or any file over the
   limit; data goes to `<storage location>` under versioned prefixes with a manifest and fetch script; never under
   `src/`. Exceptions only via the configured fixture patterns; the grandfathered list only shrinks; widening either
   needs an ADR. *Enforcement:* repository tests plus the add/commit hook.

### 9.2 `docs/ADR.md`

- **Legend:** `Architecture` = how the system is built (the output doesn't change); `Data` = what the output contains
  or how input maps into it.
- **Format block:** `## ADR NNN: <title>`, then `**Type:**`, `**Date:**`, `**Status:** Proposed | Accepted |
  Superseded by ADR NNN`, then `### Context` (the problem and the options), `### Decision`, `### Consequences`.
- **Rules:** number in order; a branch's numbers are provisional, so renumber on merge rather than reuse; supersede
  rather than rewrite an accepted ADR.
- **Seed ADRs**, each with the options considered:
  1. Semantic versions per component keyed by a content hash (vs hash only, vs hand-kept numbers).
  2. Branch versions are provisional and are reconciled and confirmed on merge (vs a central counter, vs hand
     renumbering).
  3. No data in git (vs review only, vs large-file storage in the repo).
  4. Rules live as a mandate, a hook and a test (vs mandates only, vs hooks only), wired for both agents through one
     entry point that never answers `allow`.

---

## 10. Example and README

- **Example:** `example/greeter/` (code plus a prompt file, params `{"model": "small-1", "temperature": 0}`),
  `example/farewell/` (code), a group `app` of both with its map in `example/`, and `example/contract/` as a protected
  and shared path. Each is recorded at `1.0.0`, and `tests/fixtures/` holds one small allowed fixture.
- **README sections:**
  - what it is, with the three-rules × three-layers table;
  - which agents it works with: mandates, skills and hooks per agent;
  - layout;
  - trying it in place;
  - installing in a project;
  - the configuration reference;
  - everyday commands;
  - limits: hooks only in the two agents; the protected hook sees file tools only; command detection reads command
    text (aliases and scripts are missed, but the tests still catch the result); whole folders are hashed.

**Install steps the README must give:**
1. Copy the files in, merging the hook files into existing ones rather than overwriting.
2. Delete the example and its config entries.
3. Configure `devkit.json`.
4. Fill in the `AGENTS.md` placeholders.
5. Record first versions with `add NAME initial` (components, then groups).
6. Seed the grandfathered list with `data_policy --paths-only`.
7. Run the tests and commit. If a team uses only one agent, its other folder and that agent's hook tests may be
   dropped.

---

## 11. Acceptance checks

The kit's own tests use scratch git repositories (set `DEVKIT_ROOT`; configure a git user in each) and must cover at
least:

**Versions**
- Map location rules; README edits and map writes don't move a hash; a shared file is in every component's hash.
- An edit unmaps the component and its group until recorded; `add` gives `1.0.0`, `1.1.0`, `2.0.0` for initial,
  minor, major; `add` refuses a mapped hash.
- Labels with and without overrides; a missing configured path is an error; a provider adds components.
- The CLI's exit codes for `check`, `add` and `status --json`.
- The validator catches a wrong bump and a duplicate hash, including both sides of a conflict kept by hand.
- `reconcile`: a patch merged after a minor becomes `1.1.1` with `rebased.was`; several branch entries collapse into
  one at the largest level; an already-following branch is unchanged; the same change on both sides is dropped; a
  conflicted map is read as the union of its sides and refused elsewhere; `--from` recovers entries from another
  ref; a dry run writes nothing; a group is renumbered with its members' new versions.
- `check --against` fails until each carried level is confirmed, and plain `check` passes meanwhile.
- `confirm` records who and why; raising a level renumbers and un-confirms the group; lowering renumbers later
  entries; it refuses an entry the base has, one not carried, a behind map and an empty reason; an unconfirmed entry
  that reached the base is not reported.
- End to end on a real history: two branches bump the same component, the merge conflicts in the map, then
  `reconcile` → `check --against` fails → `confirm` → passes.

**Data**
- Classification of data files, names, sizes, allowed and allowed-large paths, and code.
- Settings replace or extend the defaults.
- The staged check uses staged sizes and honours the grandfathered list.
- Would-add honours `.gitignore` and `-A`.
- `git add` argument extraction, including quoted messages and `git -C`.

**Hooks**, run as subprocesses with JSON on stdin, for both event shapes:
- protected ask and pass, with absolute and relative paths and notebook paths;
- data ask on add and on commit;
- versions ask on an unmapped commit and pass once recorded;
- combined `versions data` gives one Antigravity decision with both reasons;
- Antigravity gets `force_ask` and `ask`, and never `allow`;
- a broken config makes the hook ask;
- the two skill trees are identical;
- both agents' hook files call the same set of checks.

**Repository policies:** the four tests of 6.9 and 7.4 pass on the kit itself.

**Live checks after install** (manual, per agent):
- ask the agent to edit a protected file;
- run a `git add` of a `.csv`;
- commit after editing a component;
- each must prompt with its reason.

---

## 12. Questions to ask the developer before building

- Which agents the team uses (Claude Code, Antigravity, both), which decides which wiring and skill folders to keep.
- The protected paths and the reason for each.
- The components and groups to version: their paths, default params, map folders and shared files; whether a provider
  is needed.
- The base branch ref.
- The storage location for data and the fixture patterns to allow.
- Which mandates to keep, and the project's language and interpreter, if not Python.

---

## 13. Build order and definition of done

1. Configuration loader and root resolution.
2. The version tool: hashing, maps, `status`/`add`/`check`, then reconcile, confirm and `check --against`.
3. The data tool.
4. The hook entry point and both agents' wiring.
5. The three skills, in both skill folders.
6. The `AGENTS.md` and ADR templates.
7. The example, the tests and the README.

**Done when:**
- every acceptance check in section 11 passes;
- the tools run on the minimum interpreter version with the standard library only;
- the example is recorded and the repository policies pass on the kit itself;
- the README's install steps work on a fresh empty repository;
- nothing project-specific remains outside the configuration file and the marked placeholders.
