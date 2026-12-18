#!/usr/bin/env python3
"""Modular, idempotent, dual-harness installer for in-repo-harness (Developer Guardrails & PM/TPM).

Zero external dependencies — Python 3.9+ standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

KIT_ROOT = Path(__file__).resolve().parent.parent

ALL_MODULES: tuple[str, ...] = (
    "governance",
    "protected",
    "semver",
    "data-policy",
    "secrets",
    "pm",
)
VALID_MODULE_ARGS: frozenset[str] = frozenset({"all", *ALL_MODULES})

ALL_HARNESSES: tuple[str, ...] = ("claude", "antigravity")
VALID_HARNESS_ARGS: frozenset[str] = frozenset({"both", *ALL_HARNESSES})

HOOK_MODULES: frozenset[str] = frozenset({"protected", "semver", "data-policy", "secrets"})
DEVKIT_TOOL_MODULES: frozenset[str] = frozenset({"semver", "data-policy", "secrets", "pm"})
CONFIG_MODULES: frozenset[str] = frozenset({"protected", "semver", "data-policy", "secrets", "pm"})

PM_SKILLS: tuple[str, ...] = (
    "meeting-notes-todo",
    "pm-reconcile",
    "pm-frame-build",
    "pm-audit-drift",
    "pm-eval-track",
    "pm-sync-brief",
    "pm-evolve",
)

CLAUDE_SETTINGS_SCHEMA = "https://json.schemastore.org/claude-code-settings.json"
CLAUDE_FILE_MATCHER = "Edit|Write|MultiEdit|NotebookEdit"
ANTIGRAVITY_FILE_MATCHER = (
    "write_file|edit_file|write_to_file|replace_file_content|multi_replace_file_content"
)

CLAUDE_HOOK_PREFIX = '"${DEVKIT_PYTHON:-python3}" "$CLAUDE_PROJECT_DIR/devkit/hooks.py"'
ANTIGRAVITY_HOOK_PREFIX = '"${DEVKIT_PYTHON:-python3}" ../devkit/hooks.py'


@dataclass
class InstallReport:
    """Tracks installed, updated, skipped, and unchanged target paths."""

    installed: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)

    def record(self, status: str, rel_path: str) -> None:
        if status == "installed":
            self.installed.append(rel_path)
        elif status == "updated":
            self.updated.append(rel_path)
        elif status == "skipped":
            self.skipped.append(rel_path)
        elif status == "unchanged":
            self.unchanged.append(rel_path)
        else:
            raise ValueError(f"Unknown install status: {status!r}")


def expand_modules(raw_modules: list[str]) -> list[str]:
    """Validate and expand module names (expanding ``all``) in canonical order."""
    unknown = [m for m in raw_modules if m not in VALID_MODULE_ARGS]
    if unknown:
        valid = ", ".join(["all", *ALL_MODULES])
        raise ValueError(f"Unknown module(s): {', '.join(unknown)}. Valid: {valid}")
    selected: set[str] = set()
    for mod in raw_modules:
        if mod == "all":
            selected.update(ALL_MODULES)
        else:
            selected.add(mod)
    return [m for m in ALL_MODULES if m in selected]


def expand_harnesses(raw_harnesses: list[str]) -> list[str]:
    """Validate and expand harness names (expanding ``both``) in canonical order."""
    unknown = [h for h in raw_harnesses if h not in VALID_HARNESS_ARGS]
    if unknown:
        valid = ", ".join([*ALL_HARNESSES, "both"])
        raise ValueError(f"Unknown harness(es): {', '.join(unknown)}. Valid: {valid}")
    selected: set[str] = set()
    for harness in raw_harnesses:
        if harness == "both":
            selected.update(ALL_HARNESSES)
        else:
            selected.add(harness)
    return [h for h in ALL_HARNESSES if h in selected]


def build_starter_devkit_config(modules: list[str]) -> dict[str, Any]:
    """Build a clean starter ``devkit.json`` containing only selected module sections."""
    mod_set = set(modules)
    cfg: dict[str, Any] = {
        "_comment": (
            "Unified Developer Guardrails & PM/TPM configuration. "
            "Customize paths and globs for this repository."
        )
    }
    if "protected" in mod_set:
        cfg["protected"] = [
            {
                "glob": "src/**/schemas/**",
                "reason": "Output contract (AGENTS.md mandate 1).",
            }
        ]
    if "data-policy" in mod_set:
        cfg["data_policy"] = {
            "max_bytes": 1000000,
            "allowed": ["tests/fixtures/**"],
            "grandfathered": "devkit/data_grandfathered.txt",
        }
    if "secrets" in mod_set:
        cfg["secrets_policy"] = {
            "allowed": ["tests/fixtures/**", ".env.example"],
        }
    if "semver" in mod_set:
        cfg["semver"] = {
            "_comment": "Declare versioned components and groups here.",
            "base_ref": "origin/main",
            "components": {},
            "groups": {},
            "shared": [],
            "unhashed": ["CHANGELOG.md"],
        }
    if "pm" in mod_set:
        cfg["pm"] = {
            "stage": 1,
            "enabled": ["meeting_notes", "open_questions"],
            "docs_dir": "docs",
            "graph_path": "pm/graph.json",
            "eval_log": "evals/EVAL_LOG.jsonl",
            "eval_kpis": [],
            "context_path": "docs/PM_CONTEXT.md",
        }
    return cfg


def _build_claude_entries(modules: list[str]) -> list[dict[str, Any]]:
    """Return the Claude Code ``PreToolUse`` hook entries needed by ``modules``."""
    mod_set = set(modules)
    entries: list[dict[str, Any]] = []

    if "protected" in mod_set:
        entries.append(
            {
                "matcher": CLAUDE_FILE_MATCHER,
                "hooks": [
                    {
                        "type": "command",
                        "command": f"{CLAUDE_HOOK_PREFIX} protected",
                        "timeout": 10,
                        "statusMessage": "Checking protected paths...",
                    }
                ],
            }
        )

    fast_checks = [
        check
        for check, mod in (("secrets", "secrets"), ("data", "data-policy"))
        if mod in mod_set
    ]
    if fast_checks:
        if fast_checks == ["secrets", "data"]:
            status_msg = "Checking for secrets and data files..."
        elif fast_checks == ["secrets"]:
            status_msg = "Checking for secrets..."
        else:
            status_msg = "Checking for data files..."
        entries.append(
            {
                "matcher": "Bash",
                "hooks": [
                    {
                        "type": "command",
                        "command": f"{CLAUDE_HOOK_PREFIX} {' '.join(fast_checks)}",
                        "timeout": 60,
                        "statusMessage": status_msg,
                    }
                ],
            }
        )

    if "semver" in mod_set:
        entries.append(
            {
                "matcher": "Bash",
                "hooks": [
                    {
                        "type": "command",
                        "command": f"{CLAUDE_HOOK_PREFIX} versions",
                        "timeout": 120,
                        "statusMessage": "Checking component semantic versions...",
                    }
                ],
            }
        )

    return entries


def _claude_entry_keys(entry: dict[str, Any]) -> set[tuple[str, str]]:
    """Extract ``(matcher, command)`` pairs from a Claude Code hook entry."""
    matcher = str(entry.get("matcher", ""))
    keys: set[tuple[str, str]] = set()
    hooks_list = entry.get("hooks")
    if isinstance(hooks_list, list):
        for hook in hooks_list:
            if isinstance(hook, dict) and isinstance(hook.get("command"), str):
                keys.add((matcher, hook["command"]))
    return keys


def _is_claude_versions_entry(entry: dict[str, Any]) -> bool:
    return ("Bash", f"{CLAUDE_HOOK_PREFIX} versions") in _claude_entry_keys(entry)


def merge_claude_settings(existing: dict[str, Any] | None, modules: list[str]) -> dict[str, Any]:
    """Merge selected module hooks into Claude Code settings idempotently.

    Preserves ``$schema`` and all existing keys/hooks, deduplicates ``PreToolUse``
    entries by ``(matcher, command)``, and ensures ``secrets``/``data`` on ``Bash``
    is ordered before ``versions`` on ``Bash``.
    """
    data: dict[str, Any] = json.loads(json.dumps(existing)) if existing is not None else {}
    if "$schema" not in data:
        # Place $schema first when creating a fresh settings object.
        data = {"$schema": CLAUDE_SETTINGS_SCHEMA, **data}

    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        hooks = {}
        data["hooks"] = hooks

    pre_tool_use = hooks.get("PreToolUse")
    if not isinstance(pre_tool_use, list):
        pre_tool_use = []
        hooks["PreToolUse"] = pre_tool_use

    existing_keys: set[tuple[str, str]] = set()
    for item in pre_tool_use:
        if isinstance(item, dict):
            existing_keys.update(_claude_entry_keys(item))

    for new_entry in _build_claude_entries(modules):
        entry_keys = _claude_entry_keys(new_entry)
        if entry_keys and entry_keys.issubset(existing_keys):
            continue

        # Keep secrets/data Bash check before versions Bash check even on incremental installs.
        is_fast_bash = (
            new_entry.get("matcher") == "Bash"
            and not _is_claude_versions_entry(new_entry)
        )
        if is_fast_bash:
            insert_idx = next(
                (
                    idx
                    for idx, item in enumerate(pre_tool_use)
                    if isinstance(item, dict) and _is_claude_versions_entry(item)
                ),
                None,
            )
            if insert_idx is not None:
                pre_tool_use.insert(insert_idx, new_entry)
            else:
                pre_tool_use.append(new_entry)
        else:
            pre_tool_use.append(new_entry)

        existing_keys.update(entry_keys)

    return data


def merge_antigravity_hooks(existing: dict[str, Any] | None, modules: list[str]) -> dict[str, Any]:
    """Merge selected module hook groups into Antigravity ``.agents/hooks.json`` idempotently.

    Preserves all existing top-level hook groups and adds/updates
    ``devkit-protected-paths`` and ``devkit-git-checks`` using ``../devkit/hooks.py``.
    """
    mod_set = set(modules)
    data: dict[str, Any] = json.loads(json.dumps(existing)) if existing is not None else {}

    if "protected" in mod_set:
        data["devkit-protected-paths"] = {
            "PreToolUse": [
                {
                    "matcher": ANTIGRAVITY_FILE_MATCHER,
                    "hooks": [
                        {
                            "type": "command",
                            "command": f"{ANTIGRAVITY_HOOK_PREFIX} protected",
                            "timeout": 10,
                        }
                    ],
                }
            ]
        }

    git_checks = [
        check
        for check, mod in (
            ("secrets", "secrets"),
            ("data", "data-policy"),
            ("versions", "semver"),
        )
        if mod in mod_set
    ]
    if git_checks:
        timeout = 120 if "versions" in git_checks else 60
        data["devkit-git-checks"] = {
            "PreToolUse": [
                {
                    "matcher": "run_command",
                    "hooks": [
                        {
                            "type": "command",
                            "command": f"{ANTIGRAVITY_HOOK_PREFIX} {' '.join(git_checks)}",
                            "timeout": timeout,
                        }
                    ],
                }
            ]
        }

    return data


def _ensure_executable(path: Path) -> bool:
    """Ensure ``path`` has execute permissions; return True if mode changed."""
    mode = path.stat().st_mode
    new_mode = mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
    if new_mode != mode:
        os.chmod(path, new_mode)
        return True
    return False


def _copy_file(
    src: Path,
    dst: Path,
    target_root: Path,
    *,
    overwrite: bool,
    executable: bool = False,
    report: InstallReport,
) -> None:
    rel = dst.relative_to(target_root).as_posix()
    if not src.is_file():
        raise FileNotFoundError(f"Kit source file missing: {src}")

    if dst.exists():
        if src.resolve() == dst.resolve():
            changed = _ensure_executable(dst) if executable else False
            report.record("updated" if changed else "unchanged", rel)
            return
        if not overwrite:
            report.record("skipped", rel)
            return
        same_bytes = src.read_bytes() == dst.read_bytes()
        if same_bytes:
            changed = _ensure_executable(dst) if executable else False
            report.record("updated" if changed else "unchanged", rel)
            return
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        if executable:
            _ensure_executable(dst)
        report.record("updated", rel)
        return

    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    if executable:
        _ensure_executable(dst)
    report.record("installed", rel)


def _write_json_file(
    dst: Path,
    payload: dict[str, Any],
    target_root: Path,
    *,
    overwrite: bool,
    report: InstallReport,
) -> None:
    rel = dst.relative_to(target_root).as_posix()
    serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"

    if dst.exists():
        if not overwrite:
            report.record("skipped", rel)
            return
        if dst.read_text(encoding="utf-8") == serialized:
            report.record("unchanged", rel)
            return
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(serialized, encoding="utf-8")
        report.record("updated", rel)
        return

    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(serialized, encoding="utf-8")
    report.record("installed", rel)


def _read_existing_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid JSON in existing file {path}: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"Expected JSON object in existing file {path}")
    return parsed


def _find_skill_source(kit_root: Path, skill_name: str) -> Path | None:
    for base in (kit_root / ".claude" / "skills", kit_root / ".agents" / "skills"):
        candidate = base / skill_name
        if candidate.is_dir():
            return candidate
    return None


def _copy_skill(
    kit_root: Path,
    target_root: Path,
    skill_name: str,
    harnesses: list[str],
    report: InstallReport,
) -> None:
    src_dir = _find_skill_source(kit_root, skill_name)
    if src_dir is None:
        return
    src_files = sorted(
        p
        for p in src_dir.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and p.name != ".DS_Store"
    )
    for harness in harnesses:
        skills_root = ".claude/skills" if harness == "claude" else ".agents/skills"
        dst_dir = target_root / skills_root / skill_name
        for src_file in src_files:
            rel_inside = src_file.relative_to(src_dir)
            _copy_file(
                src_file,
                dst_dir / rel_inside,
                target_root,
                overwrite=True,
                report=report,
            )


def install(
    target: Path,
    modules: list[str],
    harnesses: list[str],
    *,
    force: bool = False,
    kit_root: Path = KIT_ROOT,
) -> InstallReport:
    """Install selected modules for selected harnesses into ``target``."""
    target_root = target.resolve()
    if target_root.exists() and not target_root.is_dir():
        raise ValueError(f"Target path exists and is not a directory: {target_root}")
    target_root.mkdir(parents=True, exist_ok=True)

    mod_set = set(modules)
    report = InstallReport()
    handled_paths: set[str] = set()

    def copy_once(
        rel_path: str,
        *,
        overwrite: bool,
        executable: bool = False,
        optional: bool = False,
    ) -> None:
        if rel_path in handled_paths:
            return
        src = kit_root / rel_path
        if optional and not src.is_file():
            return
        handled_paths.add(rel_path)
        _copy_file(
            src,
            target_root / rel_path,
            target_root,
            overwrite=overwrite,
            executable=executable,
            report=report,
        )

    # 1. Core devkit files
    if mod_set & (HOOK_MODULES | DEVKIT_TOOL_MODULES):
        copy_once("devkit/config.py", overwrite=True)
    if mod_set & HOOK_MODULES:
        copy_once("devkit/hooks.py", overwrite=True, executable=True)

    # 2. Module-specific files & skills
    if "governance" in mod_set:
        copy_once("AGENTS.md", overwrite=force)
        copy_once("docs/ADR.md", overwrite=force)
        copy_once("docs/OPEN_QUESTIONS.md", overwrite=force)

    if "semver" in mod_set:
        copy_once("devkit/semver.py", overwrite=True)
        _copy_skill(kit_root, target_root, "version-components", harnesses, report)
        copy_once("tests/test_repo_policies.py", overwrite=force)

    if "data-policy" in mod_set:
        copy_once("devkit/data_policy.py", overwrite=True)
        copy_once("devkit/data_grandfathered.txt", overwrite=force)
        _copy_skill(kit_root, target_root, "data-out-of-git", harnesses, report)
        copy_once("tests/test_repo_policies.py", overwrite=force)

    if "secrets" in mod_set:
        copy_once("devkit/data_policy.py", overwrite=True)
        copy_once("devkit/secrets_policy.py", overwrite=True)
        copy_once(".env.example", overwrite=force)
        copy_once("tests/test_repo_policies.py", overwrite=force)

    if "pm" in mod_set:
        copy_once("devkit/pm_graph.py", overwrite=True, optional=True)
        copy_once("devkit/eval_log.py", overwrite=True, optional=True)
        for skill_name in PM_SKILLS:
            _copy_skill(kit_root, target_root, skill_name, harnesses, report)
        copy_once("tests/test_pm_policies.py", overwrite=force, optional=True)

    # 3. Starter devkit.json (only if absent or --force, never includes example/)
    if mod_set & CONFIG_MODULES:
        starter_cfg = build_starter_devkit_config(modules)
        _write_json_file(
            target_root / "devkit.json",
            starter_cfg,
            target_root,
            overwrite=force,
            report=report,
        )

    # 4. Idempotent harness hook merging
    if mod_set & HOOK_MODULES:
        if "claude" in harnesses:
            claude_path = target_root / ".claude" / "settings.json"
            existing_claude = _read_existing_json(claude_path)
            merged_claude = merge_claude_settings(existing_claude, modules)
            _write_json_file(
                claude_path,
                merged_claude,
                target_root,
                overwrite=True,
                report=report,
            )

        if "antigravity" in harnesses:
            ag_path = target_root / ".agents" / "hooks.json"
            existing_ag = _read_existing_json(ag_path)
            merged_ag = merge_antigravity_hooks(existing_ag, modules)
            _write_json_file(
                ag_path,
                merged_ag,
                target_root,
                overwrite=True,
                report=report,
            )

    return report


def _print_summary(
    target: Path,
    modules: list[str],
    harnesses: list[str],
    report: InstallReport,
) -> None:
    print(f"Installed devkit into {target.resolve()}")
    print(f"  Modules:   {', '.join(modules)}")
    print(f"  Harnesses: {', '.join(harnesses)}")
    print(
        f"  Summary:   {len(report.installed)} installed, "
        f"{len(report.updated)} updated, "
        f"{len(report.skipped)} skipped, "
        f"{len(report.unchanged)} unchanged"
    )
    for label, items in (
        ("installed", report.installed),
        ("updated", report.updated),
        ("skipped", report.skipped),
    ):
        for rel in items:
            print(f"  [{label}] {rel}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="install.py",
        description=(
            "Modular, idempotent, dual-harness installer for in-repo-harness (Developer Guardrails & PM/TPM)."
        ),
    )
    parser.add_argument(
        "--target",
        required=True,
        type=Path,
        help="Target repository directory (created if it does not exist).",
    )
    parser.add_argument(
        "--modules",
        nargs="+",
        default=["all"],
        help=(
            "Modules to install: all, governance, protected, semver, "
            "data-policy, secrets, pm (default: all)."
        ),
    )
    parser.add_argument(
        "--harnesses",
        nargs="+",
        default=["claude", "antigravity"],
        help="Target harnesses: claude, antigravity, both (default: claude antigravity).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing user-editable config and template files.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        modules = expand_modules(args.modules)
        harnesses = expand_harnesses(args.harnesses)
        report = install(
            target=args.target,
            modules=modules,
            harnesses=harnesses,
            force=args.force,
        )
    except (ValueError, FileNotFoundError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    _print_summary(args.target, modules, harnesses, report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
