"""Content-hashed semantic versioning and multi-branch map reconciliation."""

from __future__ import annotations

import argparse
import datetime
import fnmatch
import hashlib
import importlib
import inspect
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any

from devkit.config import get_root, load_config, match_glob

SKIP_DIRS = frozenset({"__pycache__", ".git", ".pytest_cache", ".mypy_cache", "node_modules"})
SKIP_EXTS = frozenset({".pyc", ".pyo", ".tmp"})
DEFAULT_UNHASHED = ("README.md", "VERSIONS.json")
LEVEL_ORDER: dict[str, int] = {"patch": 0, "minor": 1, "major": 2}
VALID_LEVELS = ("patch", "minor", "major")
CONFLICT_PREFIXES = ("<<<<<<<", "|||||||", "=======", ">>>>>>>")
SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
REQUIRED_ENTRY_FIELDS = ("version", "hash", "level", "date", "reason")


class SemverError(Exception):
    """Domain error for semver operations (printed cleanly without traceback)."""


# ---------------------------------------------------------------------------
# Version helpers
# ---------------------------------------------------------------------------


def parse_version(version: str) -> tuple[int, int, int]:
    """Parse ``MAJOR.MINOR.PATCH`` into a 3-tuple of ints."""
    m = SEMVER_RE.match(version)
    if not m:
        raise SemverError(f"Invalid semantic version: {version!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def bump_version(version: str, level: str) -> str:
    """Return ``version`` bumped by ``major``, ``minor``, or ``patch``."""
    major, minor, patch = parse_version(version)
    if level == "major":
        return f"{major + 1}.0.0"
    if level == "minor":
        return f"{major}.{minor + 1}.0"
    if level == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise SemverError(f"Invalid bump level: {level!r} (expected major, minor, or patch)")


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


# ---------------------------------------------------------------------------
# Configuration & registry loading
# ---------------------------------------------------------------------------


def load_semver_config(root: Path | None = None) -> dict[str, Any]:
    """Load and resolve the ``semver`` section of ``devkit.json``, including provider."""
    repo_root = (root if root is not None else get_root()).resolve()
    cfg = load_config(repo_root)
    sec = cfg.get("semver")
    if not isinstance(sec, dict):
        return {
            "root": repo_root,
            "base_ref": "origin/main",
            "components": {},
            "groups": {},
            "shared": [],
            "unhashed": list(DEFAULT_UNHASHED),
            "provider": None,
            "pythonpath": [],
        }

    components: dict[str, dict[str, Any]] = {}
    for name, spec in (sec.get("components") or {}).items():
        if isinstance(spec, dict):
            components[name] = dict(spec)

    pythonpath = list(sec.get("pythonpath") or [])
    provider = sec.get("provider")
    if provider:
        provided = _load_provider(provider, pythonpath, repo_root)
        for name, spec in provided.items():
            if not isinstance(spec, dict):
                raise SemverError(f"Provider '{provider}' returned non-dict spec for component '{name}'")
            components[name] = dict(spec)

    groups: dict[str, dict[str, Any]] = {}
    for name, spec in (sec.get("groups") or {}).items():
        if isinstance(spec, dict):
            groups[name] = dict(spec)

    unhashed = list(DEFAULT_UNHASHED) + list(sec.get("unhashed") or [])

    return {
        "root": repo_root,
        "base_ref": sec.get("base_ref") or "origin/main",
        "components": components,
        "groups": groups,
        "shared": list(sec.get("shared") or []),
        "unhashed": unhashed,
        "provider": provider,
        "pythonpath": pythonpath,
    }


def _load_provider(provider: str, pythonpath: list[str], repo_root: Path) -> dict[str, Any]:
    """Import and call a ``module:function`` component provider."""
    if ":" not in provider:
        raise SemverError(f"Invalid semver.provider '{provider}'; expected '<module>:<function>'")
    mod_name, fn_name = provider.split(":", 1)

    added_paths: list[str] = []
    for rel in pythonpath:
        p = str((repo_root / rel).resolve())
        if p not in sys.path:
            sys.path.insert(0, p)
            added_paths.append(p)
    root_str = str(repo_root)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)
        added_paths.append(root_str)

    try:
        mod = importlib.import_module(mod_name)
        fn = getattr(mod, fn_name)
    except Exception as exc:
        raise SemverError(f"Failed to load semver.provider '{provider}': {exc}") from exc

    try:
        sig = inspect.signature(fn)
        required_params = [
            p
            for p in sig.parameters.values()
            if p.default is inspect.Parameter.empty
            and p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ]
        result = fn(repo_root) if len(required_params) == 1 else fn()
    except Exception as exc:
        raise SemverError(f"Error calling semver.provider '{provider}': {exc}") from exc

    if not isinstance(result, dict):
        raise SemverError(f"semver.provider '{provider}' must return a dict of components")
    return result


# ---------------------------------------------------------------------------
# File collection & hashing
# ---------------------------------------------------------------------------


def _is_unhashed(rel_posix: str, unhashed_patterns: list[str]) -> bool:
    basename = PurePosixPath(rel_posix).name
    for pat in unhashed_patterns:
        if "/" not in pat:
            if fnmatch.fnmatchcase(basename, pat):
                return True
        elif match_glob(rel_posix, pat):
            return True
    return False


def component_files(name: str, root: Path | None = None, *, _cfg: dict[str, Any] | None = None) -> list[str]:
    """Return sorted repo-relative POSIX paths hashed for component ``name``."""
    cfg = _cfg if _cfg is not None else load_semver_config(root)
    repo_root: Path = cfg["root"]
    components: dict[str, dict[str, Any]] = cfg["components"]
    if name not in components:
        raise SemverError(f"Unknown component: {name!r}")

    comp = components[name]
    raw_paths = list(comp.get("paths") or []) + list(cfg["shared"])
    unhashed: list[str] = cfg["unhashed"]
    collected: set[str] = set()

    for rel_entry in raw_paths:
        target = repo_root / rel_entry
        if not target.exists():
            raise SemverError(f"Configured path does not exist for component '{name}': {rel_entry}")
        if target.is_file():
            if target.suffix.lower() in SKIP_EXTS:
                continue
            rel = target.resolve().relative_to(repo_root).as_posix()
            if _is_unhashed(rel, unhashed):
                continue
            collected.add(rel)
        elif target.is_dir():
            for dirpath, dirnames, filenames in os.walk(target):
                dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
                for fname in sorted(filenames):
                    fpath = Path(dirpath) / fname
                    if fpath.suffix.lower() in SKIP_EXTS:
                        continue
                    rel = fpath.resolve().relative_to(repo_root).as_posix()
                    if _is_unhashed(rel, unhashed):
                        continue
                    collected.add(rel)

    return sorted(collected)


def component_hash(
    name: str,
    params: dict[str, Any] | None = None,
    root: Path | None = None,
    *,
    _cfg: dict[str, Any] | None = None,
) -> str:
    """Compute the 16-hex-char content hash for component ``name``."""
    cfg = _cfg if _cfg is not None else load_semver_config(root)
    repo_root: Path = cfg["root"]
    comp = cfg["components"].get(name)
    if comp is None:
        raise SemverError(f"Unknown component: {name!r}")

    effective_params = comp.get("params", {}) if params is None else params
    files = component_files(name, _cfg=cfg)

    h = hashlib.sha256()
    h.update(name.encode("utf-8"))
    h.update(b"\0")
    h.update(_canonical_json(effective_params).encode("utf-8"))
    h.update(b"\0")
    for rel in files:
        data = (repo_root / rel).read_bytes()
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(str(len(data)).encode("ascii"))
        h.update(b"\0")
        h.update(data)
    return h.hexdigest()[:16]


def group_hash(name: str, root: Path | None = None, *, _cfg: dict[str, Any] | None = None) -> str:
    """Compute the 16-hex-char content hash for group ``name``."""
    cfg = _cfg if _cfg is not None else load_semver_config(root)
    group = cfg["groups"].get(name)
    if group is None:
        raise SemverError(f"Unknown group: {name!r}")
    members: list[str] = list(group.get("components") or [])
    lines = [f"{member}={component_hash(member, _cfg=cfg)}" for member in members]
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()[:16]


def current_hash(name: str, root: Path | None = None, *, _cfg: dict[str, Any] | None = None) -> str:
    """Compute the current hash for a declared component or group."""
    cfg = _cfg if _cfg is not None else load_semver_config(root)
    if name in cfg["components"]:
        return component_hash(name, _cfg=cfg)
    if name in cfg["groups"]:
        return group_hash(name, _cfg=cfg)
    raise SemverError(f"Unknown component or group: {name!r}")


def map_path_for(name: str, root: Path | None = None, *, _cfg: dict[str, Any] | None = None) -> Path:
    """Resolve the ``VERSIONS.json`` path for component or group ``name``."""
    cfg = _cfg if _cfg is not None else load_semver_config(root)
    repo_root: Path = cfg["root"]

    if name in cfg["components"]:
        comp = cfg["components"][name]
        if comp.get("map"):
            return (repo_root / comp["map"]) / "VERSIONS.json"
        paths = comp.get("paths") or []
        if not paths:
            raise SemverError(f"Component '{name}' has neither 'map' nor 'paths'")
        first = repo_root / paths[0]
        if first.is_dir():
            return first / "VERSIONS.json"
        if first.is_file():
            return first.parent / "VERSIONS.json"
        # Path does not exist yet: infer folder vs file by suffix.
        return first.parent / "VERSIONS.json" if first.suffix else first / "VERSIONS.json"

    if name in cfg["groups"]:
        group = cfg["groups"][name]
        if not group.get("map"):
            raise SemverError(f"Group '{name}' must specify a 'map' folder")
        return (repo_root / group["map"]) / "VERSIONS.json"

    raise SemverError(f"Unknown component or group: {name!r}")


def _all_declared_names(cfg: dict[str, Any]) -> list[str]:
    return list(cfg["components"].keys()) + list(cfg["groups"].keys())


# ---------------------------------------------------------------------------
# Map I/O, conflict marker detection & union parsing
# ---------------------------------------------------------------------------


def has_conflict_markers(text: str) -> bool:
    """Return True if ``text`` contains git merge conflict markers."""
    for line in text.splitlines():
        if line.startswith(CONFLICT_PREFIXES):
            return True
    return False


def parse_sides(text: str) -> tuple[str, str]:
    """Split a conflicted text file into ``(ours_text, theirs_text)``.

    Common lines go to both sides, ``ours`` and ``theirs`` hunks go to their
    respective side, and diff3 ``base`` (``|||||||``) hunks go to neither.
    """
    ours: list[str] = []
    theirs: list[str] = []
    state = "common"

    for line in text.splitlines(keepends=True):
        if line.startswith("<<<<<<<"):
            state = "ours"
        elif line.startswith("|||||||"):
            state = "base"
        elif line.startswith("======="):
            state = "theirs"
        elif line.startswith(">>>>>>>"):
            state = "common"
        elif state == "common":
            ours.append(line)
            theirs.append(line)
        elif state == "ours":
            ours.append(line)
        elif state == "theirs":
            theirs.append(line)
        # state == "base": discarded

    return "".join(ours), "".join(theirs)


def union_entries(*entry_lists: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Union entry lists in order of first appearance, deduplicating by ``hash``."""
    seen: set[str] = set()
    merged: list[dict[str, Any]] = []
    for entries in entry_lists:
        for entry in entries:
            h = entry.get("hash")
            if h not in seen:
                seen.add(h)
                merged.append(dict(entry))
    return merged


def _parse_map_json(text: str, label_path: str) -> dict[str, list[dict[str, Any]]]:
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SemverError(f"Invalid JSON in {label_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise SemverError(f"Map {label_path} must be a JSON object")
    out: dict[str, list[dict[str, Any]]] = {}
    for k, v in data.items():
        if not isinstance(v, list):
            raise SemverError(f"Map {label_path} entry for '{k}' must be a list")
        out[k] = v
    return out


def read_map(path: Path, root: Path | None = None) -> dict[str, list[dict[str, Any]]]:
    """Read a ``VERSIONS.json`` map, refusing files with git conflict markers."""
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    rel = _rel_str(path, root)
    if has_conflict_markers(text):
        raise SemverError(
            f"Map {rel} has git conflict markers; run `python -m devkit.semver reconcile` first."
        )
    return _parse_map_json(text, rel)


def read_map_sides(path: Path, root: Path | None = None) -> tuple[list[dict[str, list[dict[str, Any]]]], bool]:
    """Read a ``VERSIONS.json`` map, returning ``(side_dicts, had_conflicts)``.

    If the file is not conflicted, ``side_dicts`` has one dict (or empty dict if
    missing). If conflicted, ``side_dicts`` has ``[ours_dict, theirs_dict]``.
    """
    if not path.exists():
        return [{}], False
    text = path.read_text(encoding="utf-8")
    rel = _rel_str(path, root)
    if not has_conflict_markers(text):
        return [_parse_map_json(text, rel)], False

    ours_text, theirs_text = parse_sides(text)
    ours_data = _parse_map_json(ours_text, f"{rel} (ours)")
    theirs_data = _parse_map_json(theirs_text, f"{rel} (theirs)")
    return [ours_data, theirs_data], True


def write_map_atomic(path: Path, data: dict[str, list[dict[str, Any]]]) -> None:
    """Atomically write ``VERSIONS.json`` with 2-space indent, UTF-8, trailing newline."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".VERSIONS.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _rel_str(path: Path, root: Path | None = None) -> str:
    repo_root = (root if root is not None else get_root()).resolve()
    try:
        return path.resolve().relative_to(repo_root).as_posix()
    except ValueError:
        return str(path)


# ---------------------------------------------------------------------------
# Git helpers
# ---------------------------------------------------------------------------


def git_ref_exists(ref: str, root: Path) -> bool:
    """Return True if ``ref`` resolves to a commit in ``root``."""
    proc = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
        cwd=str(root),
        capture_output=True,
        text=True,
    )
    return proc.returncode == 0


def git_show_map(ref: str, rel_posix: str, root: Path) -> dict[str, list[dict[str, Any]]]:
    """Read ``VERSIONS.json`` at ``ref``; returns ``{}`` if absent at ``ref``."""
    if not git_ref_exists(ref, root):
        raise SemverError(f"Unknown git ref: {ref}")
    proc = subprocess.run(
        ["git", "show", f"{ref}:{rel_posix}"],
        cwd=str(root),
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return {}
    return _parse_map_json(proc.stdout, f"{ref}:{rel_posix}")


def _git_user_name(root: Path) -> str:
    proc = subprocess.run(
        ["git", "config", "user.name"],
        cwd=str(root),
        capture_output=True,
        text=True,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip()
    return os.environ.get("USER") or os.environ.get("USERNAME") or "unknown"


# ---------------------------------------------------------------------------
# Public query & validation API
# ---------------------------------------------------------------------------


def label(name: str, params: dict[str, Any] | None = None, root: Path | None = None) -> str:
    """Return the version label for ``name``, appending differing ``params`` as canonical JSON."""
    cfg = load_semver_config(root)
    repo_root: Path = cfg["root"]
    if name not in cfg["components"] and name not in cfg["groups"]:
        raise SemverError(f"Unknown component or group: {name!r}")

    cur_h = current_hash(name, _cfg=cfg)
    mpath = map_path_for(name, _cfg=cfg)
    entries = read_map(mpath, repo_root).get(name, [])
    version: str | None = None
    for entry in entries:
        if entry.get("hash") == cur_h:
            version = entry.get("version")
            break
    if version is None:
        raise SemverError(f"{name}: current hash {cur_h} is unmapped in {_rel_str(mpath, repo_root)}")

    if params is not None and name in cfg["components"]:
        defaults = cfg["components"][name].get("params") or {}
        diff = {k: v for k, v in params.items() if k not in defaults or defaults[k] != v}
        if diff:
            return f"{version}+{_canonical_json(diff)}"
    return version


def validate_entries(
    name: str,
    entries: list[dict[str, Any]],
    group_members: list[str] | None = None,
) -> list[str]:
    """Validate one name's version history and return a list of human-readable problems."""
    problems: list[str] = []
    seen_hashes: dict[str, str] = {}
    prev_version: str | None = None

    for idx, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            problems.append(f"{name} entry {idx}: entry must be a JSON object")
            continue

        missing = [f for f in REQUIRED_ENTRY_FIELDS if f not in entry or entry[f] in (None, "")]
        v = entry.get("version", "?")
        if missing:
            problems.append(f"{name} entry {idx} ({v}): missing required fields: {', '.join(missing)}")
            continue

        version = str(entry["version"])
        h = str(entry["hash"])
        level = str(entry["level"])

        if not SEMVER_RE.match(version):
            problems.append(f"{name} entry {idx} ({version}): invalid version format (expected MAJOR.MINOR.PATCH)")
            prev_version = None
        else:
            if idx == 1:
                if version != "1.0.0":
                    problems.append(f"{name} entry 1 ({version}): initial entry must be 1.0.0")
                if level != "initial":
                    problems.append(f"{name} entry 1 ({version}): initial entry level must be 'initial', got {level!r}")
            else:
                if level not in VALID_LEVELS:
                    problems.append(
                        f"{name} entry {idx} ({version}): invalid level {level!r} (expected major, minor, or patch)"
                    )
                elif prev_version is not None:
                    expected = bump_version(prev_version, level)
                    if version != expected:
                        problems.append(
                            f"{name} entry {idx} ({version}): a {level} bump should give {expected}"
                        )
            prev_version = version

        if h in seen_hashes:
            problems.append(f"{name} entry {idx} ({version}): duplicate hash {h} (already recorded as {seen_hashes[h]})")
        else:
            seen_hashes[h] = version

        if group_members is not None:
            comps = entry.get("components")
            if not isinstance(comps, dict):
                problems.append(f"{name} entry {idx} ({version}): group entry missing 'components' object")
            elif set(comps.keys()) != set(group_members):
                problems.append(
                    f"{name} entry {idx} ({version}): group 'components' keys {sorted(comps.keys())} "
                    f"do not match declared members {sorted(group_members)}"
                )

    return problems


def validate_all(root: Path | None = None) -> list[str]:
    """Validate all declared components' and groups' maps, returning all problems."""
    cfg = load_semver_config(root)
    repo_root: Path = cfg["root"]
    problems: list[str] = []

    checked_files: set[Path] = set()
    for name in _all_declared_names(cfg):
        mpath = map_path_for(name, _cfg=cfg)
        if mpath not in checked_files:
            checked_files.add(mpath)
            if mpath.exists() and has_conflict_markers(mpath.read_text(encoding="utf-8")):
                problems.append(f"{_rel_str(mpath, repo_root)}: map has git conflict markers")
                continue
        if mpath.exists() and has_conflict_markers(mpath.read_text(encoding="utf-8")):
            continue
        data = read_map(mpath, repo_root)
        entries = data.get(name, [])
        members = list(cfg["groups"][name].get("components") or []) if name in cfg["groups"] else None
        problems.extend(validate_entries(name, entries, group_members=members))

    return problems


# ---------------------------------------------------------------------------
# Provisional / branch protocol helpers
# ---------------------------------------------------------------------------


def _provisional_entries(
    target: list[dict[str, Any]], branch: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    target_hashes = {e.get("hash") for e in target}
    return [e for e in branch if e.get("hash") not in target_hashes]


def is_behind(target: list[dict[str, Any]], branch: list[dict[str, Any]]) -> bool:
    """Return True if ``branch`` has provisional entries that trail ``target``."""
    provisional = _provisional_entries(target, branch)
    if not provisional:
        return False
    if len(branch) < len(target):
        return True
    if [e.get("hash") for e in branch[: len(target)]] != [e.get("hash") for e in target]:
        return True

    first_prov = branch[len(target)]
    if target:
        level = first_prov.get("level")
        if level not in VALID_LEVELS:
            return True
        expected = bump_version(target[-1]["version"], level)
        if first_prov.get("version") != expected:
            return True
    else:
        if first_prov.get("version") != "1.0.0" or first_prov.get("level") != "initial":
            return True
    return False


def stale(ref: str | None = None, root: Path | None = None) -> list[str]:
    """Return problems for conflicted maps or names behind ``ref``."""
    cfg = load_semver_config(root)
    repo_root: Path = cfg["root"]
    target_ref = ref or cfg["base_ref"]

    if not git_ref_exists(target_ref, repo_root):
        raise SemverError(f"Unknown git ref: {target_ref}")

    issues: list[str] = []
    conflicted_paths: set[Path] = set()
    checked_files: set[Path] = set()

    for name in _all_declared_names(cfg):
        mpath = map_path_for(name, _cfg=cfg)
        rel_map = _rel_str(mpath, repo_root)
        if mpath not in checked_files:
            checked_files.add(mpath)
            if mpath.exists() and has_conflict_markers(mpath.read_text(encoding="utf-8")):
                conflicted_paths.add(mpath)
                issues.append(f"{rel_map}: map has git conflict markers")
        if mpath in conflicted_paths:
            continue

        branch = read_map(mpath, repo_root).get(name, [])
        target = git_show_map(target_ref, rel_map, repo_root).get(name, [])
        if is_behind(target, branch):
            prov = _provisional_entries(target, branch)
            prov_vers = ", ".join(str(e.get("version", "?")) for e in prov)
            ref_ver = target[-1]["version"] if target else "(none)"
            issues.append(f"{name}: this branch recorded {prov_vers} before {target_ref}'s {ref_ver} ({rel_map})")

    return issues


def unconfirmed(ref: str | None = None, root: Path | None = None) -> list[str]:
    """Return provisional rebased entries whose ``confirmed`` field is falsy."""
    cfg = load_semver_config(root)
    repo_root: Path = cfg["root"]
    target_ref = ref or cfg["base_ref"]

    if not git_ref_exists(target_ref, repo_root):
        raise SemverError(f"Unknown git ref: {target_ref}")

    issues: list[str] = []
    for name in _all_declared_names(cfg):
        mpath = map_path_for(name, _cfg=cfg)
        rel_map = _rel_str(mpath, repo_root)
        if mpath.exists() and has_conflict_markers(mpath.read_text(encoding="utf-8")):
            continue
        branch = read_map(mpath, repo_root).get(name, [])
        target = git_show_map(target_ref, rel_map, repo_root).get(name, [])
        target_hashes = {e.get("hash") for e in target}
        for entry in branch:
            if entry.get("hash") in target_hashes:
                continue
            rb = entry.get("rebased")
            if isinstance(rb, dict) and not rb.get("confirmed"):
                issues.append(f"{name} {entry.get('version')} ({entry.get('level')})")
    return issues


# ---------------------------------------------------------------------------
# Operations: status, add, check, reconcile, confirm
# ---------------------------------------------------------------------------


def get_status(root: Path | None = None) -> list[dict[str, Any]]:
    """Return status records for all declared components (first) and groups."""
    cfg = load_semver_config(root)
    repo_root: Path = cfg["root"]
    rows: list[dict[str, Any]] = []

    for kind, names in (("component", list(cfg["components"])), ("group", list(cfg["groups"]))):
        for name in names:
            mpath = map_path_for(name, _cfg=cfg)
            rel_map = _rel_str(mpath, repo_root)
            cur_h = current_hash(name, _cfg=cfg)
            entries = read_map(mpath, repo_root).get(name, [])
            mapped_ver: str | None = None
            for entry in entries:
                if entry.get("hash") == cur_h:
                    mapped_ver = entry.get("version")
                    break
            latest = entries[-1] if entries else None
            rows.append(
                {
                    "name": name,
                    "kind": kind,
                    "map": rel_map,
                    "hash": cur_h,
                    "version": mapped_ver,
                    "latest": latest,
                }
            )
    return rows


def add_version(name: str, level: str, reason: str, root: Path | None = None) -> dict[str, Any]:
    """Append the current hash of ``name`` to its ``VERSIONS.json`` map."""
    cfg = load_semver_config(root)
    repo_root: Path = cfg["root"]
    is_comp = name in cfg["components"]
    is_group = name in cfg["groups"]
    if not is_comp and not is_group:
        raise SemverError(f"Unknown component or group: {name!r}")

    reason = reason.strip()
    if not reason:
        raise SemverError("add requires a non-empty --reason")

    mpath = map_path_for(name, _cfg=cfg)
    data = read_map(mpath, repo_root)
    entries = list(data.get(name, []))
    cur_h = current_hash(name, _cfg=cfg)

    for existing in entries:
        if existing.get("hash") == cur_h:
            raise SemverError(f"{name}: hash {cur_h} is already {existing.get('version')}")

    if not entries:
        new_version = "1.0.0"
        new_level = "initial"
    else:
        if level not in VALID_LEVELS:
            raise SemverError(
                f"{name}: non-first entry requires level major, minor, or patch (got {level!r})"
            )
        new_version = bump_version(entries[-1]["version"], level)
        new_level = level

    entry: dict[str, Any] = {
        "version": new_version,
        "hash": cur_h,
        "level": new_level,
        "date": datetime.date.today().isoformat(),
        "reason": reason,
    }

    if is_group:
        member_versions: dict[str, str] = {}
        for member in cfg["groups"][name].get("components") or []:
            m_h = component_hash(member, _cfg=cfg)
            m_map = map_path_for(member, _cfg=cfg)
            m_entries = read_map(m_map, repo_root).get(member, [])
            found = next((e["version"] for e in m_entries if e.get("hash") == m_h), None)
            if found is None:
                raise SemverError(
                    f"Group '{name}': member '{member}' (hash {m_h}) is unmapped; record it first."
                )
            member_versions[member] = found
        entry["components"] = member_versions

    entries.append(entry)
    data[name] = entries
    write_map_atomic(mpath, data)
    return entry


def check_versions(against: str | None = None, root: Path | None = None) -> tuple[bool, list[str]]:
    """Check maps for conflicts, staleness/unconfirmed (with ``against``), and unmapped code.

    Returns ``(ok, messages)``.
    """
    cfg = load_semver_config(root)
    repo_root: Path = cfg["root"]
    messages: list[str] = []

    # 1. Conflict markers
    seen_maps: set[Path] = set()
    for name in _all_declared_names(cfg):
        mpath = map_path_for(name, _cfg=cfg)
        if mpath in seen_maps:
            continue
        seen_maps.add(mpath)
        if mpath.exists() and has_conflict_markers(mpath.read_text(encoding="utf-8")):
            messages.append(
                f"{_rel_str(mpath, repo_root)}: map has git conflict markers; "
                "run `python -m devkit.semver reconcile`."
            )
    if messages:
        return False, messages

    # 2. Against ref: stale and unconfirmed before unmapped
    if against is not None:
        stale_issues = stale(against, repo_root)
        if stale_issues:
            messages.extend(stale_issues)
            messages.append(f"Maps need reconciling onto {against}; run `python -m devkit.semver reconcile --onto {against}`.")
            return False, messages

        unconf_issues = unconfirmed(against, repo_root)
        if unconf_issues:
            messages.extend(f"Unconfirmed carried level: {item}" for item in unconf_issues)
            messages.append(
                f"{len(unconf_issues)} carried level(s) unconfirmed against {against}; "
                "run `python -m devkit.semver confirm` (see version-components skill)."
            )
            return False, messages

    # 3. Unmapped current code
    unmapped: list[str] = []
    for row in get_status(repo_root):
        if row["version"] is None:
            unmapped.append(f"{row['name']} ({row['hash']}, {row['map']})")
    if unmapped:
        messages.extend(unmapped)
        messages.append(
            f"{len(unmapped)} unmapped component(s)/group(s): {', '.join(unmapped)}. "
            "Use the version-components skill to record versions."
        )
        return False, messages

    return True, []


def reconcile(
    onto: str | None = None,
    from_refs: list[str] | None = None,
    dry_run: bool = False,
    root: Path | None = None,
) -> list[str]:
    """Reconcile provisional branch map entries onto ``onto`` (default ``base_ref``).

    Returns one summary line per changed name.
    """
    cfg = load_semver_config(root)
    repo_root: Path = cfg["root"]
    target_ref = onto or cfg["base_ref"]
    extra_refs = list(from_refs or [])

    if not git_ref_exists(target_ref, repo_root):
        raise SemverError(f"Unknown git ref: {target_ref}")
    for fref in extra_refs:
        if not git_ref_exists(fref, repo_root):
            raise SemverError(f"Unknown git ref: {fref}")

    # Collect unique map paths and preload sides + target + from_refs
    declared_names = _all_declared_names(cfg)
    map_paths: dict[Path, str] = {}
    for name in declared_names:
        mpath = map_path_for(name, _cfg=cfg)
        map_paths[mpath] = _rel_str(mpath, repo_root)

    working_sides: dict[Path, list[dict[str, list[dict[str, Any]]]]] = {}
    had_conflicts: dict[Path, bool] = {}
    from_maps: dict[Path, list[dict[str, list[dict[str, Any]]]]] = {}
    target_maps: dict[Path, dict[str, list[dict[str, Any]]]] = {}
    original_maps: dict[Path, dict[str, list[dict[str, Any]]] | None] = {}
    updated_maps: dict[Path, dict[str, list[dict[str, Any]]]] = {}

    for mpath, rel_map in map_paths.items():
        sides, conflicted = read_map_sides(mpath, repo_root)
        working_sides[mpath] = sides
        had_conflicts[mpath] = conflicted
        original_maps[mpath] = None if (conflicted or not mpath.exists()) else sides[0]
        from_maps[mpath] = [git_show_map(fref, rel_map, repo_root) for fref in extra_refs]
        target_maps[mpath] = git_show_map(target_ref, rel_map, repo_root)

        # Preserve any undeclared names already present in the map (unioned across sides)
        base_out: dict[str, list[dict[str, Any]]] = {}
        all_keys: list[str] = []
        for src in [*sides, *from_maps[mpath], target_maps[mpath]]:
            for k in src:
                if k not in all_keys:
                    all_keys.append(k)
        for k in all_keys:
            if k not in cfg["components"] and k not in cfg["groups"]:
                base_out[k] = union_entries(*(src.get(k, []) for src in sides))
        updated_maps[mpath] = base_out

    reconciled_versions: dict[str, str] = {}
    change_lines: list[str] = []

    # Process components first, then groups
    for name in declared_names:
        mpath = map_path_for(name, _cfg=cfg)
        rel_map = map_paths[mpath]
        target = list(target_maps[mpath].get(name, []))
        sources = [src.get(name, []) for src in [*working_sides[mpath], *from_maps[mpath]]]
        non_empty_sources = [s for s in sources if s]
        branch = union_entries(*non_empty_sources)

        target_hashes = {e.get("hash") for e in target}
        provisional = _provisional_entries(target, branch)
        any_source_behind = any(is_behind(target, src) for src in non_empty_sources)
        behind = is_behind(target, branch) or any_source_behind
        cur_h = current_hash(name, _cfg=cfg)

        if not provisional or not behind:
            result = target if len(target) > len(branch) else branch
            updated_maps[mpath][name] = result
            found_v = next((e["version"] for e in result if e.get("hash") == cur_h), None)
            if found_v:
                reconciled_versions[name] = found_v
            continue

        was_versions = ",".join(str(e.get("version", "?")) for e in provisional)

        if cur_h in target_hashes:
            result = list(target)
            updated_maps[mpath][name] = result
            target_ver = next(e["version"] for e in target if e.get("hash") == cur_h)
            reconciled_versions[name] = target_ver
            change_lines.append(f"{name} dropped {was_versions} -> {target_ver} {rel_map}")
            continue

        # Collapse provisional entries into one rebased entry
        prov_levels = [e.get("level") for e in provisional if e.get("level") in LEVEL_ORDER]
        largest_level = max(prov_levels, key=lambda lv: LEVEL_ORDER[lv]) if prov_levels else "patch"

        if target:
            new_level = largest_level
            new_version = bump_version(target[-1]["version"], new_level)
        else:
            new_level = "initial"
            new_version = "1.0.0"

        seen_reasons: list[str] = []
        for e in provisional:
            r = str(e.get("reason") or "").strip()
            if r and r not in seen_reasons:
                seen_reasons.append(r)
        combined_reason = "; ".join(seen_reasons) if seen_reasons else f"Reconciled onto {target_ref}"

        new_entry: dict[str, Any] = {
            "version": new_version,
            "hash": cur_h,
            "level": new_level,
            "date": datetime.date.today().isoformat(),
            "reason": combined_reason,
            "rebased": {
                "onto": target_ref,
                "was": [{"version": e.get("version"), "hash": e.get("hash")} for e in provisional],
                "confirmed": False,
            },
        }

        if name in cfg["groups"]:
            comp_map: dict[str, str] = {}
            for member in cfg["groups"][name].get("components") or []:
                m_ver = reconciled_versions.get(member)
                if m_ver is None:
                    m_h = component_hash(member, _cfg=cfg)
                    m_entries = updated_maps[map_path_for(member, _cfg=cfg)].get(member, [])
                    m_ver = next((e["version"] for e in m_entries if e.get("hash") == m_h), None)
                if m_ver is None:
                    raise SemverError(
                        f"Group '{name}': member '{member}' has no reconciled version for its current hash."
                    )
                comp_map[member] = m_ver
            new_entry["components"] = comp_map

        result = list(target) + [new_entry]
        updated_maps[mpath][name] = result
        reconciled_versions[name] = new_version
        change_lines.append(f"{name} rebased {was_versions} -> {new_version} {rel_map}")

    if not dry_run:
        for mpath in map_paths:
            new_data = updated_maps[mpath]
            orig = original_maps[mpath]
            if had_conflicts[mpath] or orig is None or new_data != orig:
                write_map_atomic(mpath, new_data)

    return change_lines


def confirm(
    name: str,
    level: str | None,
    reason: str,
    onto: str | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Confirm or re-judge the carried level on the latest provisional rebased entry for ``name``."""
    cfg = load_semver_config(root)
    repo_root: Path = cfg["root"]
    target_ref = onto or cfg["base_ref"]

    if name not in cfg["components"] and name not in cfg["groups"]:
        raise SemverError(f"Unknown component or group: {name!r}")

    reason = reason.strip()
    if not reason:
        raise SemverError("confirm requires a non-empty --reason")

    if level is not None and level not in VALID_LEVELS:
        raise SemverError(f"Invalid level {level!r}; must be major, minor, or patch")

    mpath = map_path_for(name, _cfg=cfg)
    rel_map = _rel_str(mpath, repo_root)
    data = read_map(mpath, repo_root)
    branch = list(data.get(name, []))
    target = git_show_map(target_ref, rel_map, repo_root).get(name, [])
    target_hashes = {e.get("hash") for e in target}

    if is_behind(target, branch):
        raise SemverError(
            f"{name}: map is behind {target_ref}; run `python -m devkit.semver reconcile --onto {target_ref}` first."
        )

    # Locate the latest entry with a 'rebased' dict
    rebased_idx: int | None = None
    for idx in range(len(branch) - 1, -1, -1):
        if isinstance(branch[idx].get("rebased"), dict):
            rebased_idx = idx
            break

    if rebased_idx is None:
        raise SemverError(f"{name}: no provisional rebased entry to confirm")

    entry = branch[rebased_idx]
    if entry.get("hash") in target_hashes:
        raise SemverError(f"{target_ref} already has {entry.get('version')}, and the base's entries are final")

    old_level = str(entry["level"])
    new_level = level if level is not None else old_level
    entry["level"] = new_level

    renumbered: dict[str, str] = {}
    for j in range(rebased_idx, len(branch)):
        old_v = str(branch[j]["version"])
        if j == 0:
            new_v = "1.0.0"
        else:
            new_v = bump_version(branch[j - 1]["version"], branch[j]["level"])
        branch[j]["version"] = new_v
        if old_v != new_v:
            renumbered[old_v] = new_v

    entry["rebased"]["confirmed"] = {
        "by": _git_user_name(repo_root),
        "date": datetime.date.today().isoformat(),
        "carried": old_level,
        "reason": reason,
    }

    data[name] = branch
    write_map_atomic(mpath, data)

    # Update provisional group entries that reference any renumbered version of this component
    if renumbered and name in cfg["components"]:
        for gname, gspec in cfg["groups"].items():
            if name not in (gspec.get("components") or []):
                continue
            gmpath = map_path_for(gname, _cfg=cfg)
            grel = _rel_str(gmpath, repo_root)
            gdata = read_map(gmpath, repo_root)
            gentries = list(gdata.get(gname, []))
            gtarget = git_show_map(target_ref, grel, repo_root).get(gname, [])
            gtarget_hashes = {e.get("hash") for e in gtarget}

            modified = False
            for ge in gentries:
                if ge.get("hash") in gtarget_hashes:
                    continue
                comps = ge.get("components")
                if isinstance(comps, dict) and comps.get(name) in renumbered:
                    comps[name] = renumbered[comps[name]]
                    if isinstance(ge.get("rebased"), dict):
                        ge["rebased"]["confirmed"] = False
                    modified = True

            if modified:
                gdata[gname] = gentries
                write_map_atomic(gmpath, gdata)

    return entry


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m devkit.semver",
        description="Content-hashed semantic versioning for components and groups.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="Show current hash and mapped version per component/group.")
    p_status.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")

    p_files = sub.add_parser("files", help="List repo-relative hashed file paths for a component.")
    p_files.add_argument("name", help="Component name.")

    p_add = sub.add_parser("add", help="Record the current hash as the next version.")
    p_add.add_argument("name", help="Component or group name.")
    p_add.add_argument("level", help="Version bump level (initial, major, minor, patch).")
    p_add.add_argument("--reason", required=True, help="One-line reason for the version bump.")

    p_check = sub.add_parser("check", help="Check that all components and groups are mapped.")
    p_check.add_argument("--against", default=None, help="Also check staleness and confirmation against REF.")

    p_rec = sub.add_parser("reconcile", help="Reconcile provisional branch entries onto base ref.")
    p_rec.add_argument("--onto", default=None, help="Base ref (defaults to semver.base_ref).")
    p_rec.add_argument("--from", dest="from_refs", action="append", default=[], help="Extra ref(s) to union.")
    p_rec.add_argument("--dry-run", action="store_true", help="Preview changes without writing files.")

    p_conf = sub.add_parser("confirm", help="Confirm or re-judge a carried level on a rebased entry.")
    p_conf.add_argument("name", help="Component or group name.")
    p_conf.add_argument("level", nargs="?", default=None, help="Optional new level (major, minor, patch).")
    p_conf.add_argument("--reason", required=True, help="Reason for confirming or changing the level.")
    p_conf.add_argument("--onto", default=None, help="Base ref (defaults to semver.base_ref).")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "status":
            rows = get_status()
            if args.as_json:
                print(json.dumps(rows, indent=2, ensure_ascii=False))
            else:
                for r in rows:
                    ver = r["version"] or "UNMAPPED"
                    latest_v = r["latest"]["version"] if r["latest"] else "-"
                    print(f"{r['name']:20s} {ver:10s} hash={r['hash']} latest={latest_v:8s} ({r['map']})")
            return 0

        if args.command == "files":
            for rel in component_files(args.name):
                print(rel)
            return 0

        if args.command == "add":
            entry = add_version(args.name, args.level, args.reason)
            print(f"{args.name} -> {entry['version']} ({entry['level']}, {entry['hash']})")
            return 0

        if args.command == "check":
            ok, messages = check_versions(against=args.against)
            for msg in messages:
                print(msg)
            return 0 if ok else 1

        if args.command == "reconcile":
            lines = reconcile(onto=args.onto, from_refs=args.from_refs, dry_run=args.dry_run)
            for line in lines:
                print(line)
            if args.dry_run:
                return 0
            ok, messages = check_versions()
            for msg in messages:
                print(msg)
            return 0 if ok else 1

        if args.command == "confirm":
            entry = confirm(args.name, args.level, args.reason, onto=args.onto)
            print(f"{args.name} confirmed as {entry['version']} ({entry['level']})")
            return 0

    except (SemverError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
