"""Root discovery, devkit.json loading, and POSIX glob matching."""

from __future__ import annotations

import fnmatch
import json
import os
import re
from pathlib import Path, PurePosixPath
from typing import Any


def get_root() -> Path:
    """Return the repository root directory.

    Uses ``DEVKIT_ROOT`` when set and non-empty; otherwise returns the parent
    directory of the ``devkit/`` package directory.
    """
    env_root = os.environ.get("DEVKIT_ROOT", "").strip()
    if env_root:
        return Path(env_root).resolve()
    return Path(__file__).resolve().parent.parent


def _strip_comments(obj: Any) -> Any:
    """Recursively strip keys starting with ``_`` from dictionaries."""
    if isinstance(obj, dict):
        return {
            key: _strip_comments(value)
            for key, value in obj.items()
            if not (isinstance(key, str) and key.startswith("_"))
        }
    if isinstance(obj, list):
        return [_strip_comments(item) for item in obj]
    return obj


def load_config(root: Path | None = None) -> dict[str, Any]:
    """Load and return ``devkit.json`` from ``root``.

    Returns an empty dict if ``devkit.json`` does not exist. Raises
    ``ValueError`` if the file contains invalid JSON or is not a JSON object.
    Keys beginning with ``_`` are treated as comments and stripped.
    """
    repo_root = (root if root is not None else get_root()).resolve()
    cfg_path = repo_root / "devkit.json"
    if not cfg_path.exists():
        return {}
    try:
        raw_text = cfg_path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid devkit.json at {cfg_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Invalid devkit.json at {cfg_path}: top-level value must be a JSON object")
    return _strip_comments(data)


def to_posix_rel(path: Path | str, root: Path | None = None) -> str | None:
    """Convert ``path`` to a repo-relative POSIX path, or ``None`` if outside root."""
    repo_root = (root if root is not None else get_root()).resolve()
    p = Path(path)
    resolved = p.resolve() if p.is_absolute() else (repo_root / p).resolve()
    try:
        return resolved.relative_to(repo_root).as_posix()
    except ValueError:
        return None


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Compile a POSIX path glob pattern into a regular expression.

    Supports ``*`` (crossing directory boundaries per spec), ``?``, ``[...]``,
    recursive ``**`` and ``**/`` (matching zero or more directory levels), and
    trailing-slash directory prefixes.
    """
    i = 0
    n = len(pattern)
    parts: list[str] = ["^"]

    while i < n:
        if pattern.startswith("/**/", i):
            parts.append("(?:/|/.+/)")
            i += 4
        elif pattern.startswith("**/", i):
            parts.append("(?:.+/)?")
            i += 3
        elif pattern.startswith("/**", i):
            parts.append("(?:/.*)")
            i += 3
        elif pattern.startswith("**", i):
            parts.append(".*")
            i += 2
        elif pattern[i] == "*":
            parts.append(".*")
            i += 1
        elif pattern[i] == "?":
            parts.append(".")
            i += 1
        elif pattern[i] == "[":
            j = i + 1
            if j < n and pattern[j] in ("!", "^"):
                j += 1
            if j < n and pattern[j] == "]":
                j += 1
            while j < n and pattern[j] != "]":
                j += 1
            if j >= n:
                parts.append(re.escape("["))
                i += 1
            else:
                stuff = pattern[i + 1 : j].replace("\\", "\\\\")
                if stuff.startswith("!"):
                    stuff = "^" + stuff[1:]
                elif stuff.startswith("^"):
                    stuff = "\\" + stuff
                parts.append(f"[{stuff}]")
                i = j + 1
        else:
            parts.append(re.escape(pattern[i]))
            i += 1

    parts.append("$")
    return re.compile("".join(parts))


def match_glob(rel_posix_path: str, pattern: str) -> bool:
    """Match a repo-relative POSIX path against a devkit glob pattern.

    Supports:
    - ``*`` and ``?`` wildcards (``*`` may cross folder boundaries)
    - recursive ``**`` and ``**/`` segments (matching zero or more folders)
    - trailing-slash directory prefixes (e.g. ``migrations/`` -> ``migrations/**``)
    - bare basename globs with no ``/`` (e.g. ``*.schema.json``, ``.env``)
    """
    if not pattern:
        return False

    norm_path = rel_posix_path.replace("\\", "/")
    while norm_path.startswith("./"):
        norm_path = norm_path[2:]
    norm_path = norm_path.lstrip("/")

    norm_pat = pattern.replace("\\", "/")
    while norm_pat.startswith("./"):
        norm_pat = norm_pat[2:]
    norm_pat = norm_pat.lstrip("/")

    if not norm_pat:
        return False

    if norm_pat.endswith("/"):
        norm_pat = norm_pat + "**"

    if "/" not in norm_pat:
        basename = PurePosixPath(norm_path).name
        return fnmatch.fnmatchcase(basename, norm_pat)

    return _glob_to_regex(norm_pat).match(norm_path) is not None
