#!/usr/bin/env python3
"""Unified dual-harness PreToolUse hook entry point (Claude Code & Antigravity)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

# Ensure the package root holding `devkit/` is importable when invoked as a script.
_KIT_ROOT = Path(__file__).resolve().parent.parent
if str(_KIT_ROOT) not in sys.path:
    sys.path.insert(0, str(_KIT_ROOT))

from devkit.config import get_root, load_config, match_glob  # noqa: E402

VALID_CHECKS = frozenset({"protected", "versions", "data", "secrets"})
_MAX_SUMMARY_ITEMS = 5


def _first_non_empty(mapping: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        val = mapping.get(key)
        if isinstance(val, str) and val.strip():
            return val
    return ""


def normalize_event(event: dict[str, Any]) -> tuple[str, dict[str, str]]:
    """Detect harness (``claude`` or ``antigravity``) and normalize event fields.

    Returns ``(agent, {"file_path": ..., "command": ..., "cwd": ...})``.
    """
    if "toolCall" in event:
        tool_call = event.get("toolCall")
        args = tool_call.get("args") if isinstance(tool_call, dict) else {}
        if not isinstance(args, dict):
            args = {}

        file_path = _first_non_empty(
            args, ("TargetFile", "AbsolutePath", "FilePath", "Path", "file_path", "path")
        )
        command = _first_non_empty(args, ("CommandLine", "Command", "command"))
        cwd = _first_non_empty(args, ("Cwd",))
        if not cwd and isinstance(event.get("cwd"), str):
            cwd = event["cwd"]
        if not cwd:
            ws = event.get("workspacePaths")
            if isinstance(ws, list) and ws and isinstance(ws[0], str):
                cwd = ws[0]
        return "antigravity", {"file_path": file_path, "command": command, "cwd": cwd}

    tool_input = event.get("tool_input")
    if not isinstance(tool_input, dict):
        tool_input = {}
    file_path = _first_non_empty(tool_input, ("file_path", "path", "notebook_path"))
    command = tool_input.get("command") if isinstance(tool_input.get("command"), str) else ""
    cwd = event.get("cwd") if isinstance(event.get("cwd"), str) else ""
    return "claude", {"file_path": file_path, "command": command, "cwd": cwd}


def _resolve_rel_path(file_path: str, cwd: str, root: Path) -> str | None:
    if not file_path:
        return None
    p = Path(file_path)
    if not p.is_absolute():
        base = Path(cwd) if cwd else root
        p = (base / p).resolve()
    else:
        p = p.resolve()
    try:
        return p.relative_to(root.resolve()).as_posix()
    except ValueError:
        return None


def _format_summary(items: list[str]) -> str:
    shown = "; ".join(items[:_MAX_SUMMARY_ITEMS])
    extra = len(items) - _MAX_SUMMARY_ITEMS
    if extra > 0:
        return f"{shown}; and {extra} more"
    return shown


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------


def check_protected(norm: dict[str, str], root: Path) -> str | None:
    """Check whether a file-writing tool call targets a protected path."""
    rel = _resolve_rel_path(norm["file_path"], norm["cwd"], root)
    if not rel:
        return None

    cfg = load_config(root)
    rules = cfg.get("protected")
    if not isinstance(rules, list):
        return None

    for rule in rules:
        if not isinstance(rule, dict):
            continue
        glob_pat = rule.get("glob")
        if not isinstance(glob_pat, str) or not glob_pat:
            continue
        if match_glob(rel, glob_pat):
            reason = rule.get("reason") or "see AGENTS.md"
            return f"Protected path {rel} (matches {glob_pat}): {reason}"
    return None


def check_versions(norm: dict[str, str], root: Path) -> str | None:
    """Check semantic versions on ``git commit`` and ``git push``."""
    command = norm["command"]
    if not command or ("git commit" not in command and "git push" not in command):
        return None

    cfg = load_config(root)
    semver_cfg = cfg.get("semver")
    if not isinstance(semver_cfg, dict):
        return None
    if not semver_cfg.get("components") and not semver_cfg.get("provider"):
        return None

    cmd = [sys.executable, "-m", "devkit.semver", "check"]
    if "git push" in command:
        from devkit.semver import git_ref_exists

        base_ref = semver_cfg.get("base_ref") or "origin/main"
        if git_ref_exists(base_ref, root):
            cmd.extend(["--against", base_ref])

    env = os.environ.copy()
    env["DEVKIT_ROOT"] = str(root)
    py_paths = [str(root), str(_KIT_ROOT)]
    existing_pp = env.get("PYTHONPATH", "")
    if existing_pp:
        py_paths.append(existing_pp)
    env["PYTHONPATH"] = os.pathsep.join(py_paths)

    proc = subprocess.run(cmd, cwd=str(root), env=env, capture_output=True, text=True)
    if proc.returncode == 0:
        return None

    combined = "\n".join(part for part in (proc.stdout, proc.stderr) if part)
    lines = [ln.strip() for ln in combined.splitlines() if ln.strip()]
    last_line = lines[-1] if lines else "unmapped or stale version maps."
    return f"Semantic versions: {last_line} Run the version-components skill first."


def check_data(norm: dict[str, str], root: Path) -> str | None:
    """Check no-data-in-git on ``git add``, ``git commit``, and ``git push``."""
    command = norm["command"]
    if not command:
        return None

    from devkit.data_policy import (
        check_staged as data_check_staged,
        check_tracked as data_check_tracked,
        check_would_add as data_check_would_add,
        extract_git_add_args,
        find_git_subcommands,
    )

    add_arg_lists = extract_git_add_args(command)
    subcommands = find_git_subcommands(command)
    if not add_arg_lists and "commit" not in subcommands and "push" not in subcommands:
        return None

    # Validate config early so broken devkit.json surfaces cleanly as a hook error.
    load_config(root)

    violations: list[str] = []
    seen: set[str] = set()

    def _add(items: list[tuple[str, str]]) -> None:
        for path, why in items:
            entry = f"{path}: {why}"
            if entry not in seen:
                seen.add(entry)
                violations.append(entry)

    for add_args in add_arg_lists:
        _add(data_check_would_add(add_args, root))
    if "commit" in subcommands:
        _add(data_check_staged(root))
    if "push" in subcommands:
        _add(data_check_tracked(root))

    if not violations:
        return None

    summary = _format_summary(violations)
    return (
        f"Data in git: {summary}. "
        f"{len(violations)} file(s) break the data rule; run the data-out-of-git skill."
    )


def check_secrets(norm: dict[str, str], root: Path) -> str | None:
    """Check no-secrets-in-git on ``git add``, ``git commit``, and ``git push``."""
    command = norm["command"]
    if not command:
        return None

    from devkit.data_policy import extract_git_add_args, find_git_subcommands
    from devkit.secrets_policy import (
        check_staged as secrets_check_staged,
        check_tracked as secrets_check_tracked,
        check_would_add as secrets_check_would_add,
    )

    add_arg_lists = extract_git_add_args(command)
    subcommands = find_git_subcommands(command)
    if not add_arg_lists and "commit" not in subcommands and "push" not in subcommands:
        return None

    load_config(root)

    findings: list[str] = []
    seen: set[str] = set()

    def _add(items: list[str]) -> None:
        for item in items:
            if item not in seen:
                seen.add(item)
                findings.append(item)

    for add_args in add_arg_lists:
        _add(secrets_check_would_add(add_args, root))
    if "commit" in subcommands:
        _add(secrets_check_staged(root))
    if "push" in subcommands:
        _add(secrets_check_tracked(root))

    if not findings:
        return None

    summary = _format_summary(findings)
    return (
        f"Potential secret in git: {summary}. "
        "Remove credentials or use environment variables / secret manager."
    )


_CHECK_HANDLERS = {
    "protected": check_protected,
    "versions": check_versions,
    "data": check_data,
    "secrets": check_secrets,
}


def _emit_decision(agent: str, reason: str | None) -> None:
    if agent == "antigravity":
        if reason:
            print(json.dumps({"decision": "force_ask", "reason": reason}))
        else:
            print(json.dumps({"decision": "ask"}))
        return

    # Claude Code
    if reason:
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "ask",
                        "permissionDecisionReason": reason,
                    }
                }
            )
        )


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args or any(chk not in VALID_CHECKS for chk in args):
        print(
            f"Usage: {Path(__file__).name} <check> [<check> ...]\n"
            f"Valid checks: {', '.join(sorted(VALID_CHECKS))}",
            file=sys.stderr,
        )
        return 2

    raw_stdin = sys.stdin.read()
    try:
        parsed = json.loads(raw_stdin) if raw_stdin.strip() else {}
        event = parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        event = {}

    agent, norm = normalize_event(event)
    root = get_root()

    reasons: list[str] = []
    for chk in args:
        handler = _CHECK_HANDLERS[chk]
        try:
            res = handler(norm, root)
            if res:
                reasons.append(res)
        except Exception as exc:
            reasons.append(
                f"The {chk} hook failed ({type(exc).__name__}: {exc}); check by hand before going on."
            )

    combined_reason = " | ".join(reasons) if reasons else None
    _emit_decision(agent, combined_reason)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
