"""No-secrets-in-git scanner and CLI.

CRITICAL: This module must never print, return, or log matched secret values.
Findings report only ``<path>:<line>: <rule_name>`` or
``<path>: blocked secret filename (<pattern>)``.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Any

from devkit.config import get_root, load_config, match_glob
from devkit.data_policy import tracked_paths, would_add_paths

DEFAULT_BLOCKED_FILENAMES: tuple[str, ...] = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*service*account*.json",
    "id_rsa",
    "id_ed25519",
)

# Always exempt standard .env template names from the .env.* filename rule.
DEFAULT_ENV_EXEMPTIONS: frozenset[str] = frozenset({".env.example", ".env.sample"})

# High-confidence stdlib regexes: (rule_name, compiled_pattern)
DEFAULT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "private_key_header",
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    ),
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z_-]{35}")),
    ("anthropic_api_key", re.compile(r"sk-ant-[A-Za-z0-9_-]+")),
    ("openai_api_key", re.compile(r"\bsk-(?!ant-)[A-Za-z0-9]{20,}\b")),
    ("aws_access_key_id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github_pat", re.compile(r"\bghp_[A-Za-z0-9]{36}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]+\b")),
)

_SERVICE_ACCOUNT_TYPE_RE = re.compile(r'"type"\s*:\s*"service_account"')
_PRIVATE_KEY_FIELD_RE = re.compile(r'"private_key"\s*:')

_BINARY_SAMPLE_BYTES = 8192


def load_secrets_config(root: Path | None = None) -> dict[str, Any]:
    """Load and normalize the ``secrets_policy`` section of ``devkit.json``."""
    repo_root = (root if root is not None else get_root()).resolve()
    cfg = load_config(repo_root)
    sec = cfg.get("secrets_policy")
    if not isinstance(sec, dict):
        sec = {}

    if "blocked_filenames" in sec and sec["blocked_filenames"] is not None:
        blocked = list(sec["blocked_filenames"])
    else:
        blocked = list(DEFAULT_BLOCKED_FILENAMES)

    allowed = list(sec.get("allowed") or [])

    extra_compiled: list[tuple[str, re.Pattern[str]]] = []
    for idx, item in enumerate(sec.get("extra_patterns") or [], start=1):
        if isinstance(item, str):
            extra_compiled.append((f"extra_pattern_{idx}", re.compile(item)))
        elif isinstance(item, dict) and item.get("pattern"):
            name = str(item.get("name") or f"extra_pattern_{idx}")
            extra_compiled.append((name, re.compile(str(item["pattern"]))))

    return {
        "root": repo_root,
        "blocked_filenames": blocked,
        "allowed": allowed,
        "patterns": list(DEFAULT_PATTERNS) + extra_compiled,
    }


def _is_allowed(rel_posix: str, cfg: dict[str, Any]) -> bool:
    return any(match_glob(rel_posix, pat) for pat in cfg["allowed"])


def _is_binary(data: bytes) -> bool:
    return b"\x00" in data[:_BINARY_SAMPLE_BYTES]


def check_filename(rel_posix: str, cfg: dict[str, Any]) -> str | None:
    """Return a finding string if ``rel_posix`` matches a blocked secret filename, else ``None``."""
    norm = rel_posix.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]

    if _is_allowed(norm, cfg):
        return None

    basename = PurePosixPath(norm).name
    if basename in DEFAULT_ENV_EXEMPTIONS:
        return None

    for pat in cfg["blocked_filenames"]:
        if match_glob(norm, pat):
            return f"{norm}: blocked secret filename ({pat})"
    return None


def scan_bytes(rel_posix: str, data: bytes, cfg: dict[str, Any]) -> list[str]:
    """Scan a single file's bytes for high-confidence secret patterns.

    Never includes the matched secret value in returned findings.
    """
    norm = rel_posix.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]

    if _is_allowed(norm, cfg):
        return []
    if _is_binary(data):
        return []

    text = data.decode("utf-8", errors="replace")
    findings: list[str] = []
    lines = text.splitlines()

    for line_no, line in enumerate(lines, start=1):
        for rule_name, regex in cfg["patterns"]:
            if regex.search(line):
                findings.append(f"{norm}:{line_no}: {rule_name}")

    # File-level service_account JSON detection
    if _SERVICE_ACCOUNT_TYPE_RE.search(text) and _PRIVATE_KEY_FIELD_RE.search(text):
        pk_line = 1
        for line_no, line in enumerate(lines, start=1):
            if _PRIVATE_KEY_FIELD_RE.search(line):
                pk_line = line_no
                break
        findings.append(f"{norm}:{pk_line}: service_account_json")

    return findings


def _scan_worktree_paths(paths: list[str], cfg: dict[str, Any]) -> list[str]:
    repo_root: Path = cfg["root"]
    findings: list[str] = []
    for rel in paths:
        fn_finding = check_filename(rel, cfg)
        if fn_finding:
            findings.append(fn_finding)
            continue
        fpath = repo_root / rel
        if not fpath.is_file():
            continue
        try:
            data = fpath.read_bytes()
        except OSError:
            continue
        findings.extend(scan_bytes(rel, data, cfg))
    return findings


def check_tracked(root: Path | None = None) -> list[str]:
    """Scan all git-tracked files in the working tree."""
    cfg = load_secrets_config(root)
    return _scan_worktree_paths(tracked_paths(cfg["root"]), cfg)


def check_staged(root: Path | None = None) -> list[str]:
    """Scan staged index blobs via ``git show :<path>``."""
    cfg = load_secrets_config(root)
    repo_root: Path = cfg["root"]

    proc = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"],
        cwd=str(repo_root),
        capture_output=True,
    )
    if proc.returncode != 0:
        return []
    paths = [p.decode("utf-8", errors="replace") for p in proc.stdout.split(b"\0") if p]

    findings: list[str] = []
    for rel in paths:
        fn_finding = check_filename(rel, cfg)
        if fn_finding:
            findings.append(fn_finding)
            continue
        blob_proc = subprocess.run(
            ["git", "show", f":{rel}"],
            cwd=str(repo_root),
            capture_output=True,
        )
        if blob_proc.returncode != 0:
            continue
        findings.extend(scan_bytes(rel, blob_proc.stdout, cfg))
    return findings


def check_would_add(paths: list[str], root: Path | None = None) -> list[str]:
    """Scan working-tree files that ``git add PATH...`` would stage."""
    cfg = load_secrets_config(root)
    return _scan_worktree_paths(would_add_paths(paths, cfg["root"]), cfg)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m devkit.secrets_policy",
        description="Scan files for credentials and blocked secret filenames.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--staged", action="store_true", help="Scan staged index blobs.")
    mode.add_argument(
        "--would-add",
        action="store_true",
        help="Scan working-tree files that `git add PATH...` would stage.",
    )
    parser.add_argument("paths", nargs="*", help="Paths for --would-add.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.staged:
            findings = check_staged()
        elif args.would_add:
            findings = check_would_add(args.paths)
        else:
            findings = check_tracked()
    except (ValueError, re.error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if not findings:
        return 0

    for item in findings:
        print(item)
    print(
        f"{len(findings)} potential secret finding(s). "
        "Remove credentials and use environment variables or a secret manager."
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
