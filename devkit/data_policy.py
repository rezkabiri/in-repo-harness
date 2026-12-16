"""No-data-in-git classifier, shell git-add parser, and CLI."""

from __future__ import annotations

import argparse
import fnmatch
import os
import shlex
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Any

from devkit.config import get_root, load_config, match_glob

DEFAULT_MAX_BYTES = 1_000_000
DEFAULT_EXTENSIONS: tuple[str, ...] = (
    ".csv",
    ".tsv",
    ".jsonl",
    ".ndjson",
    ".gz",
    ".zip",
    ".tar",
    ".tgz",
    ".bz2",
    ".xz",
    ".7z",
    ".parquet",
    ".feather",
    ".arrow",
    ".avro",
    ".orc",
    ".xlsx",
    ".xls",
    ".pdf",
    ".pkl",
    ".pickle",
    ".npy",
    ".npz",
    ".h5",
    ".hdf5",
    ".db",
    ".sqlite",
    ".log",
    ".bin",
)

# Git top-level options that consume the following argument.
_GIT_OPTS_WITH_ARG = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env"}
)


def _norm_ext(ext: str) -> str:
    ext = ext.strip().lower()
    return ext if ext.startswith(".") else f".{ext}"


def load_policy_config(root: Path | None = None) -> dict[str, Any]:
    """Load and normalize the ``data_policy`` section of ``devkit.json``."""
    repo_root = (root if root is not None else get_root()).resolve()
    cfg = load_config(repo_root)
    sec = cfg.get("data_policy")
    if not isinstance(sec, dict):
        sec = {}

    if "extensions" in sec and sec["extensions"] is not None:
        exts = [_norm_ext(e) for e in sec["extensions"]]
    else:
        exts = list(DEFAULT_EXTENSIONS)

    for extra in sec.get("extra_extensions") or []:
        ne = _norm_ext(extra)
        if ne not in exts:
            exts.append(ne)

    return {
        "root": repo_root,
        "max_bytes": int(sec.get("max_bytes", DEFAULT_MAX_BYTES)),
        "extensions": tuple(exts),
        "name_patterns": list(sec.get("name_patterns") or []),
        "allowed": list(sec.get("allowed") or []),
        "allowed_large": list(sec.get("allowed_large") or []),
        "grandfathered": sec.get("grandfathered", "devkit/data_grandfathered.txt"),
    }


def load_grandfathered(root: Path | None = None, cfg: dict[str, Any] | None = None) -> set[str]:
    """Load grandfathered repo-relative POSIX paths (missing file -> empty set)."""
    policy = cfg if cfg is not None else load_policy_config(root)
    repo_root: Path = policy["root"]
    gf_rel = policy.get("grandfathered")
    if not gf_rel:
        return set()
    gf_path = repo_root / gf_rel
    if not gf_path.exists():
        return set()

    paths: set[str] = set()
    for raw in gf_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        paths.add(line.replace("\\", "/").lstrip("./"))
    return paths


def classify(
    rel_posix_path: str,
    size_bytes: int,
    cfg: dict[str, Any],
    grandfathered: set[str] | None = None,
) -> str | None:
    """Return a violation reason string if ``rel_posix_path`` breaks the data policy, else ``None``."""
    norm = rel_posix_path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]

    if grandfathered and norm in grandfathered:
        return None

    max_bytes: int = cfg["max_bytes"]
    allowed: list[str] = cfg["allowed"]
    allowed_large: list[str] = cfg["allowed_large"]

    is_allowed_large = any(match_glob(norm, pat) for pat in allowed_large)
    if size_bytes > max_bytes and not is_allowed_large:
        return f"{size_bytes / 1_000_000:.1f} MB, over the {max_bytes / 1_000_000:.1f} MB limit"

    if is_allowed_large or any(match_glob(norm, pat) for pat in allowed):
        return None

    basename = PurePosixPath(norm).name
    lower_name = basename.lower()
    for ext in cfg["extensions"]:
        if lower_name.endswith(ext):
            return "a data file"

    for pat in cfg["name_patterns"]:
        if fnmatch.fnmatchcase(basename, pat):
            return "a data file by its name"

    return None


# ---------------------------------------------------------------------------
# Git queries
# ---------------------------------------------------------------------------


def _run_git(args: list[str], root: Path, *, stdin_data: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", *args],
        cwd=str(root),
        input=stdin_data,
        capture_output=True,
    )


def tracked_paths(root: Path | None = None) -> list[str]:
    """Return all git-tracked repo-relative POSIX paths."""
    repo_root = (root if root is not None else get_root()).resolve()
    proc = _run_git(["ls-files", "-z"], repo_root)
    if proc.returncode != 0:
        return []
    return [p.decode("utf-8", errors="replace") for p in proc.stdout.split(b"\0") if p]


def check_tracked(root: Path | None = None) -> list[tuple[str, str]]:
    """Check all tracked files against the data policy using working-tree sizes."""
    policy = load_policy_config(root)
    repo_root: Path = policy["root"]
    grandfathered = load_grandfathered(cfg=policy)
    violations: list[tuple[str, str]] = []

    for rel in tracked_paths(repo_root):
        fpath = repo_root / rel
        if not fpath.is_file():
            continue
        size = fpath.stat().st_size
        why = classify(rel, size, policy, grandfathered)
        if why:
            violations.append((rel, why))
    return violations


def check_staged(root: Path | None = None) -> list[tuple[str, str]]:
    """Check staged (ACMR) files using staged blob sizes from a single ``git cat-file --batch-check``."""
    policy = load_policy_config(root)
    repo_root: Path = policy["root"]
    grandfathered = load_grandfathered(cfg=policy)

    proc = _run_git(["diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"], repo_root)
    if proc.returncode != 0:
        return []
    paths = [p.decode("utf-8", errors="replace") for p in proc.stdout.split(b"\0") if p]
    if not paths:
        return []

    batch_input = "".join(f":{p}\n" for p in paths).encode("utf-8")
    sizes_proc = _run_git(["cat-file", "--batch-check=%(objectsize)"], repo_root, stdin_data=batch_input)
    size_lines = sizes_proc.stdout.decode("utf-8", errors="replace").splitlines()

    violations: list[tuple[str, str]] = []
    for rel, size_str in zip(paths, size_lines):
        try:
            size = int(size_str.strip())
        except ValueError:
            fpath = repo_root / rel
            size = fpath.stat().st_size if fpath.is_file() else 0
        why = classify(rel, size, policy, grandfathered)
        if why:
            violations.append((rel, why))
    return violations


def would_add_paths(paths: list[str], root: Path | None = None) -> list[str]:
    """Return repo-relative POSIX paths that ``git add`` would stage (honouring ``.gitignore``)."""
    repo_root = (root if root is not None else get_root()).resolve()

    pathspecs: list[str] = []
    has_all = False
    after_ddash = False
    for tok in paths:
        if not after_ddash and tok == "--":
            after_ddash = True
            continue
        if not after_ddash and tok in ("-A", "--all"):
            has_all = True
            continue
        if not after_ddash and tok.startswith("-"):
            continue
        pathspecs.append(tok)

    if has_all or not pathspecs:
        pathspecs = ["."]

    proc = _run_git(["-c", "core.quotepath=false", "add", "--dry-run", "--", *pathspecs], repo_root)
    stdout = proc.stdout.decode("utf-8", errors="replace")

    result: list[str] = []
    seen: set[str] = set()
    for line in stdout.splitlines():
        if line.startswith("add '") and line.endswith("'"):
            rel = line[5:-1]
            if rel and rel not in seen:
                seen.add(rel)
                result.append(rel)
    return result


def check_would_add(paths: list[str], root: Path | None = None) -> list[tuple[str, str]]:
    """Check working-tree files that ``git add PATH...`` would stage."""
    policy = load_policy_config(root)
    repo_root: Path = policy["root"]
    grandfathered = load_grandfathered(cfg=policy)
    violations: list[tuple[str, str]] = []

    for rel in would_add_paths(paths, repo_root):
        fpath = repo_root / rel
        if not fpath.is_file():
            continue
        size = fpath.stat().st_size
        why = classify(rel, size, policy, grandfathered)
        if why:
            violations.append((rel, why))
    return violations


# ---------------------------------------------------------------------------
# Shell command parsing
# ---------------------------------------------------------------------------


def _split_shell_segments(command: str) -> list[str]:
    """Split a shell command string on ``&&``, ``||``, ``;``, ``|``, and newlines outside quotes."""
    segments: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    i = 0
    n = len(command)

    while i < n:
        ch = command[i]
        if quote is not None:
            buf.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < n:
                i += 1
                buf.append(command[i])
            elif ch == quote:
                quote = None
            i += 1
            continue

        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
        elif ch == "\\" and i + 1 < n:
            buf.append(ch)
            buf.append(command[i + 1])
            i += 2
        elif command.startswith("&&", i) or command.startswith("||", i):
            segments.append("".join(buf))
            buf = []
            i += 2
        elif ch in (";", "|", "\n"):
            segments.append("".join(buf))
            buf = []
            i += 1
        else:
            buf.append(ch)
            i += 1

    if buf:
        segments.append("".join(buf))
    return segments


def _tokenize_segment(segment: str) -> list[str]:
    try:
        return shlex.split(segment)
    except ValueError:
        return segment.split()


def _parse_git_invocation(tokens: list[str]) -> tuple[str, list[str]] | None:
    """If ``tokens`` invokes ``git``, return ``(subcommand, rest_args)``, else ``None``."""
    idx = 0
    n = len(tokens)

    # Skip leading environment assignments (KEY=VAL) and simple wrappers
    while idx < n:
        tok = tokens[idx]
        if tok in ("env", "command", "sudo"):
            idx += 1
            continue
        if "=" in tok and not tok.startswith("-") and tok.split("=", 1)[0].isidentifier():
            idx += 1
            continue
        break

    if idx >= n:
        return None

    cmd_name = PurePosixPath(tokens[idx].replace("\\", "/")).name
    if cmd_name != "git":
        return None
    idx += 1

    # Skip git global options before the subcommand
    while idx < n:
        tok = tokens[idx]
        if tok in _GIT_OPTS_WITH_ARG:
            idx += 2
            continue
        if tok.startswith("-"):
            idx += 1
            continue
        return tok, tokens[idx + 1 :]

    return None


def extract_git_add_args(command: str) -> list[list[str]]:
    """Extract argument lists for every ``git add`` invocation in a shell command."""
    results: list[list[str]] = []
    for seg in _split_shell_segments(command):
        tokens = _tokenize_segment(seg)
        parsed = _parse_git_invocation(tokens)
        if parsed is not None and parsed[0] == "add":
            results.append(parsed[1])
    return results


def find_git_subcommands(command: str) -> set[str]:
    """Return the set of git subcommands invoked in ``command`` (ignoring quoted strings)."""
    found: set[str] = set()
    for seg in _split_shell_segments(command):
        tokens = _tokenize_segment(seg)
        parsed = _parse_git_invocation(tokens)
        if parsed is not None:
            found.add(parsed[0])
    return found


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m devkit.data_policy",
        description="Check repository files against the no-data-in-git policy.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--staged", action="store_true", help="Check staged index entries.")
    mode.add_argument(
        "--would-add",
        action="store_true",
        help="Check working-tree files that `git add PATH...` would stage.",
    )
    parser.add_argument(
        "--paths-only",
        action="store_true",
        help="Print bare violating paths only and exit 0 (for seeding grandfathered list).",
    )
    parser.add_argument("paths", nargs="*", help="Paths for --would-add.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.staged:
            violations = check_staged()
        elif args.would_add:
            violations = check_would_add(args.paths)
        else:
            violations = check_tracked()
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.paths_only:
        for rel, _ in violations:
            print(rel)
        return 0

    if not violations:
        return 0

    for rel, why in violations:
        print(f"{rel}: {why}")
    print(
        f"{len(violations)} file(s) break the no-data-in-git rule. "
        "Run the data-out-of-git skill to move data to object storage."
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
