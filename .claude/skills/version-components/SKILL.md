---
name: version-components
description: >-
  Record, reconcile, and confirm content-hashed semantic versions in VERSIONS.json
  maps for repository components and groups. Load before committing changes to a
  versioned component's code, prompts, schema, rubric, or default params; when
  asked to version, bump, or release; when `semver check`, repository tests, or
  the commit hook reports unmapped code ("Semantic versions: ... Run the
  version-components skill first."); after a merge or rebase with VERSIONS.json
  conflicts; or when `check --against` or the push hook reports stale maps or
  unconfirmed carried levels. Do not load to edit application code or resolve
  non-version code conflicts—this skill only records, reconciles, and confirms
  versions.
---

# Version Components

Record content-hashed semantic versions in `VERSIONS.json` maps using `python3 -m devkit.semver`. Never edit application code as part of this skill, and never hand-edit `VERSIONS.json`.

## The One Rule

**Judge by effect on outputs, not diff size.** A one-word prompt tweak can be `minor` or `major`; a 500-line refactor that preserves outputs is `patch`. When available evidence does not settle the level, stop and ask the developer (using `AskUserQuestion` in Claude Code or `ask_question` in Antigravity), stating the level you would pick and why.

## Version Levels

| Level | When to use | Examples |
| :--- | :--- | :--- |
| `major` | The output contract or its meaning changes. | Schema field added, removed, renamed, or reinterpreted; different set of output files. |
| `minor` | Outputs are expected to change within the existing contract. | Prompt, model, default param, rubric, logic change, or bug fix that alters outputs. |
| `patch` | No output change is intended. | Refactor, comments, imports, formatting, or a shared file the component hashes without affecting its behaviour. |

- The first entry for any name is always `1.0.0` with level `initial`.
- Judge each **group** independently by its end-to-end output effect after judging all its member components.

## Normal Procedure

1. **Check current status.** Run:
   ```bash
   python3 -m devkit.semver status --json
   ```
   Stop if every declared component and group is already mapped.

2. **Inspect the diff for each unmapped name.**
   - Find the commit that recorded the name's latest hash:
     ```bash
     git log -S'<latest_hash>' -- <map_path>
     ```
   - List every file covered by the component's hash:
     ```bash
     python3 -m devkit.semver files <name>
     ```
   - Diff those files from that commit to the working tree:
     ```bash
     git diff <commit> -- <files...>
     ```
   - Also inspect default `params` in `devkit.json` (or the configured `semver.provider`) for parameter changes.

3. **Expect shared-file fan-out.** Whole folders and `semver.shared` files are hashed, so one edit often unmaps multiple components. Judge each unmapped component separately; components whose behaviour is unaffected by the change get `patch`.

4. **Judge from the diff, not the commit message.** Never rely on a commit title or summary to pick a level. If the diff modifies any path matching `protected` in `devkit.json`, confirm the developer explicitly approved that change beforehand; if not, stop and ask before proceeding.

5. **Judge groups after their members.** Evaluate each affected group on its own end-to-end output impact once all of its member components have levels.

6. **Record versions in order (components before groups).** Run:
   ```bash
   python3 -m devkit.semver add <name> <level> --reason "<one-line reason from the diff>"
   ```
   - Never hand-edit `VERSIONS.json`.
   - Record one version per hash. If code changes again before commit, run `add` again for the new hash.
   - Do not cite a branch's provisional ADR number in a reason.

7. **Verify and report.** Run:
   ```bash
   python3 -m devkit.semver check --against <base_ref>
   pytest tests/test_repo_policies.py
   ```
   (Use plain `python3 -m devkit.semver check` if `<base_ref>` does not exist locally.) Report a table with columns `Name`, `Old -> New`, `Level`, and `Reason`, flagging any uncertain levels.

## Merge and Rebase Procedure

Branch entries are provisional until merged to `base_ref`; entries on `base_ref` are final.

1. **Resolve code conflicts first.** Never resolve a `VERSIONS.json` conflict by hand and never keep both sides of a conflicted map.

2. **Reconcile maps.** Preview first, then apply:
   ```bash
   python3 -m devkit.semver reconcile --dry-run
   python3 -m devkit.semver reconcile
   ```
   - Pass `--onto <base_ref>` if reconciling against a non-default base ref.
   - If a rebase took the base branch's side of `VERSIONS.json`, pass `--from ORIG_HEAD` (or the pre-rebase ref) so provisional branch entries are recovered.
   - In a multi-commit rebase, reconcile once at the end rather than at each intermediate commit.

3. **Confirm every rebased name (components before groups).** For each entry with `rebased.confirmed: false`:
   - List its hashed files with `python3 -m devkit.semver files <name>` and diff `base_ref`'s code against the merged working tree.
   - Re-judge the carried level against the merged result and run:
     ```bash
     python3 -m devkit.semver confirm <name> [level] --reason "<why>"
     ```
     Omit `[level]` to keep the carried level, or pass `major`, `minor`, or `patch` to change it. Changing a member's level renumbers later provisional entries and resets affected groups' `confirmed` to `false`.

4. **Verify carried `patch` levels with evidence.** Gather evidence from whatever compares outputs before and after (golden files, eval logs, request capture, or tests). If evidence does not settle whether outputs changed, ask the developer (using `AskUserQuestion` in Claude Code or `ask_question` in Antigravity) with your recommendation and reasoning.

5. **Verify before pushing.** Run `python3 -m devkit.semver check --against <base_ref>` and `pytest tests/test_repo_policies.py`, then report the confirmed versions table.

## Conventions

- Record versions in the **same commit** as the code change.
- A `major` change requires an ADR in `docs/ADR.md`.
- `minor` and `major` changes usually require documentation updates (`README.md`, `docs/`).
- Never edit or delete a version entry that already exists on `base_ref`.
