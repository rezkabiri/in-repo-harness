"""Append-only evaluation ledger CLI (add, diff, summary, check)."""

from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from devkit.config import get_root, load_config

REQUIRED_RECORD_FIELDS = ("run_id", "date", "git_sha", "metrics", "dataset")


class EvalLogError(Exception):
    """Domain error for eval ledger operations (printed cleanly without traceback)."""


# ---------------------------------------------------------------------------
# Configuration & I/O helpers
# ---------------------------------------------------------------------------


def load_eval_config(root: Path | None = None) -> dict[str, Any]:
    """Load and resolve eval-related fields from the ``pm`` section of ``devkit.json``."""
    repo_root = (root if root is not None else get_root()).resolve()
    cfg = load_config(repo_root)
    sec = cfg.get("pm")
    pm = sec if isinstance(sec, dict) else {}

    return {
        "root": repo_root,
        "eval_log": str(pm.get("eval_log") or "evals/EVAL_LOG.jsonl"),
        "graph_path": str(pm.get("graph_path") or "pm/graph.json"),
        "eval_kpis": list(pm.get("eval_kpis") or []),
    }


def _write_text_atomic(path: Path, text: str) -> None:
    """Atomically write UTF-8 ``text`` to ``path``, creating parent directories if needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _parse_json_or_file(raw: str, label: str, repo_root: Path) -> dict[str, Any]:
    """Parse ``raw`` as a path to a JSON file or an inline JSON object string."""
    candidate = Path(raw)
    file_path: Path | None = None
    if candidate.is_file():
        file_path = candidate
    elif not candidate.is_absolute() and (repo_root / candidate).is_file():
        file_path = repo_root / candidate

    if file_path is not None:
        try:
            text = file_path.read_text(encoding="utf-8")
            data = json.loads(text)
        except (OSError, json.JSONDecodeError) as exc:
            raise EvalLogError(f"Invalid JSON in {label} file '{raw}': {exc}") from exc
    else:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise EvalLogError(f"Invalid JSON for {label}: {exc}") from exc

    if not isinstance(data, dict):
        raise EvalLogError(f"{label} must be a JSON object")
    return data


def _parse_dataset(raw: str, manifest_sha: str | None = None) -> dict[str, str]:
    """Parse ``<name>:<version>`` into a dataset metadata dict."""
    if ":" not in raw:
        raise EvalLogError(f"Invalid --dataset {raw!r}; expected '<name>:<version>'")
    name, version = raw.split(":", 1)
    name = name.strip()
    version = version.strip()
    if not name or not version:
        raise EvalLogError(f"Invalid --dataset {raw!r}; both name and version must be non-empty")
    ds: dict[str, str] = {"name": name, "version": version}
    if manifest_sha is not None and manifest_sha.strip():
        ds["manifest_sha"] = manifest_sha.strip()
    return ds


def _is_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def read_records(log_path: Path) -> list[dict[str, Any]]:
    """Read all JSONL records from ``log_path`` (empty list if file is absent)."""
    if not log_path.is_file():
        return []
    try:
        raw_lines = log_path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise EvalLogError(f"Unable to read {log_path}: {exc}") from exc

    records: list[dict[str, Any]] = []
    for lineno, line in enumerate(raw_lines, start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise EvalLogError(f"{log_path}:{lineno}: invalid JSON: {exc}") from exc
        if not isinstance(obj, dict):
            raise EvalLogError(f"{log_path}:{lineno}: record must be a JSON object")
        records.append(obj)
    return records


# ---------------------------------------------------------------------------
# Git & semver helpers
# ---------------------------------------------------------------------------


def _run_git(args: list[str], repo_root: Path) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        err = proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}"
        raise EvalLogError(f"git {' '.join(args)} failed: {err}")
    return proc.stdout


def _ensure_clean_worktree(repo_root: Path) -> None:
    status = _run_git(["status", "--porcelain"], repo_root)
    if status.strip():
        raise EvalLogError(
            "Refusing to log eval run: git working tree is dirty. "
            "Commit or stash changes first."
        )


def _collect_semver_versions(repo_root: Path) -> dict[str, str]:
    """Verify ``semver check`` and return ``{name: semver.label(name)}`` when configured."""
    cfg = load_config(repo_root)
    sec = cfg.get("semver")
    if not isinstance(sec, dict):
        return {}
    if not sec.get("components") and not sec.get("groups") and not sec.get("provider"):
        return {}

    from devkit.semver import SemverError, check_versions, label, load_semver_config

    try:
        ok, messages = check_versions(root=repo_root)
        if not ok:
            detail = "\n  ".join(messages)
            raise EvalLogError(f"Refusing to log eval run: semver check failed:\n  {detail}")
        scfg = load_semver_config(repo_root)
        versions: dict[str, str] = {}
        for name in [*scfg["components"].keys(), *scfg["groups"].keys()]:
            versions[name] = label(name, root=repo_root)
        return versions
    except SemverError as exc:
        raise EvalLogError(f"Semver error: {exc}") from exc


# ---------------------------------------------------------------------------
# Operations: add, diff, summary, check
# ---------------------------------------------------------------------------


def add_run(
    *,
    metrics: dict[str, Any],
    dataset: dict[str, str],
    notes: str,
    evaluator_version: str | None = None,
    slice_metrics: dict[str, Any] | None = None,
    related: list[str] | None = None,
    artifacts_uri: str | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Verify clean git & semver state, build a record, and append atomically to EVAL_LOG.jsonl."""
    cfg = load_eval_config(root)
    repo_root: Path = cfg["root"]
    log_path = repo_root / cfg["eval_log"]

    _ensure_clean_worktree(repo_root)
    versions = _collect_semver_versions(repo_root)

    git_sha = _run_git(["rev-parse", "--short", "HEAD"], repo_root).strip()
    branch = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], repo_root).strip()

    now = datetime.datetime.now(datetime.timezone.utc)
    base_run_id = f"{now.strftime('%Y-%m-%dT%H-%M-%SZ')}-{git_sha}"

    existing_text = ""
    existing_ids: set[str] = set()
    if log_path.is_file():
        existing_text = log_path.read_text(encoding="utf-8")
        for rec in read_records(log_path):
            rid = rec.get("run_id")
            if isinstance(rid, str):
                existing_ids.add(rid)

    run_id = base_run_id
    suffix = 2
    while run_id in existing_ids:
        run_id = f"{base_run_id}-{suffix}"
        suffix += 1

    record: dict[str, Any] = {
        "run_id": run_id,
        "date": now.strftime("%Y-%m-%d"),
        "git_sha": git_sha,
        "branch": branch,
        "versions": versions,
        "dataset": dataset,
    }
    if evaluator_version is not None and evaluator_version.strip():
        record["evaluator_version"] = evaluator_version.strip()
    record["metrics"] = metrics
    if slice_metrics is not None:
        record["slice_metrics"] = slice_metrics
    if related:
        record["related"] = related
    if artifacts_uri is not None and artifacts_uri.strip():
        record["artifacts_uri"] = artifacts_uri.strip()
    record["notes"] = notes

    line = json.dumps(record, ensure_ascii=False) + "\n"
    if existing_text and not existing_text.endswith("\n"):
        new_text = existing_text + "\n" + line
    else:
        new_text = existing_text + line

    _write_text_atomic(log_path, new_text)
    return record


def diff_runs(
    run_a_id: str | None = None,
    run_b_id: str | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Compare two eval runs and compute metric/slice deltas, version diffs, and apples-to-apples warnings."""
    cfg = load_eval_config(root)
    repo_root: Path = cfg["root"]
    log_path = repo_root / cfg["eval_log"]
    records = read_records(log_path)

    if len(records) < 2 and (run_a_id is None or run_b_id is None):
        raise EvalLogError(
            f"Need at least 2 runs in {cfg['eval_log']} to diff (found {len(records)})."
        )

    by_id = {str(r.get("run_id")): r for r in records if r.get("run_id")}

    if run_a_id is None and run_b_id is None:
        rec_a, rec_b = records[-2], records[-1]
    elif run_a_id is not None and run_b_id is None:
        if run_a_id not in by_id:
            raise EvalLogError(f"Unknown run_id: {run_a_id!r}")
        rec_a, rec_b = by_id[run_a_id], records[-1]
    else:
        assert run_a_id is not None and run_b_id is not None
        if run_a_id not in by_id:
            raise EvalLogError(f"Unknown run_id: {run_a_id!r}")
        if run_b_id not in by_id:
            raise EvalLogError(f"Unknown run_id: {run_b_id!r}")
        rec_a, rec_b = by_id[run_a_id], by_id[run_b_id]

    # Apples-to-apples guard
    warnings: list[str] = []
    ds_a = rec_a.get("dataset") if isinstance(rec_a.get("dataset"), dict) else {}
    ds_b = rec_b.get("dataset") if isinstance(rec_b.get("dataset"), dict) else {}

    for field in ("name", "version", "manifest_sha"):
        va = ds_a.get(field)
        vb = ds_b.get(field)
        if va != vb:
            warnings.append(f"NOT APPLES-TO-APPLES: dataset.{field} changed ({va!r} -> {vb!r})")

    ev_a = rec_a.get("evaluator_version")
    ev_b = rec_b.get("evaluator_version")
    if ev_a != ev_b:
        warnings.append(f"NOT APPLES-TO-APPLES: evaluator_version changed ({ev_a!r} -> {ev_b!r})")

    # Version changes
    vers_a = rec_a.get("versions") if isinstance(rec_a.get("versions"), dict) else {}
    vers_b = rec_b.get("versions") if isinstance(rec_b.get("versions"), dict) else {}
    version_changes: list[dict[str, Any]] = []
    for name in sorted(set(vers_a.keys()) | set(vers_b.keys())):
        if vers_a.get(name) != vers_b.get(name):
            version_changes.append({"name": name, "from": vers_a.get(name), "to": vers_b.get(name)})

    def _compute_deltas(map_a: dict[str, Any], map_b: dict[str, Any]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for k in sorted(set(map_a.keys()) | set(map_b.keys())):
            va = map_a.get(k)
            vb = map_b.get(k)
            delta: float | int | None = None
            if _is_number(va) and _is_number(vb):
                raw_delta = vb - va
                delta = round(raw_delta, 10) if isinstance(raw_delta, float) else raw_delta
            out[k] = {"from": va, "to": vb, "delta": delta}
        return out

    metrics_a = rec_a.get("metrics") if isinstance(rec_a.get("metrics"), dict) else {}
    metrics_b = rec_b.get("metrics") if isinstance(rec_b.get("metrics"), dict) else {}
    slices_a = rec_a.get("slice_metrics") if isinstance(rec_a.get("slice_metrics"), dict) else {}
    slices_b = rec_b.get("slice_metrics") if isinstance(rec_b.get("slice_metrics"), dict) else {}

    return {
        "run_a": rec_a.get("run_id"),
        "run_b": rec_b.get("run_id"),
        "apples_to_apples": len(warnings) == 0,
        "warnings": warnings,
        "version_changes": version_changes,
        "metric_deltas": _compute_deltas(metrics_a, metrics_b),
        "slice_deltas": _compute_deltas(slices_a, slices_b),
    }


def _format_cell(value: Any) -> str:
    if value is None:
        return "-"
    return str(value).replace("|", "\\|").replace("\n", " ")


def render_summary(root: Path | None = None) -> str:
    """Render a concise Markdown trajectory table for ``EVAL_LOG.jsonl``."""
    cfg = load_eval_config(root)
    repo_root: Path = cfg["root"]
    log_path = repo_root / cfg["eval_log"]
    records = read_records(log_path)

    lines = ["# Evaluation Trajectory", ""]
    if not records:
        lines.append("_No evaluation runs recorded yet._")
        return "\n".join(lines) + "\n"

    all_metric_keys: list[str] = []
    for k in cfg["eval_kpis"]:
        if k not in all_metric_keys:
            all_metric_keys.append(k)
    extra_keys: set[str] = set()
    for rec in records:
        m = rec.get("metrics")
        if isinstance(m, dict):
            extra_keys.update(m.keys())
    for k in sorted(extra_keys):
        if k not in all_metric_keys:
            all_metric_keys.append(k)

    headers = ["Run ID", "Date", "Git SHA", "Versions", "Dataset", *all_metric_keys, "Notes"]
    lines.append("| " + " | ".join(headers) + " |")
    lines.append("| " + " | ".join(":---" for _ in headers) + " |")

    for rec in records:
        vers = rec.get("versions") if isinstance(rec.get("versions"), dict) else {}
        vers_str = ", ".join(f"{k}={v}" for k, v in sorted(vers.items())) if vers else "-"
        ds = rec.get("dataset") if isinstance(rec.get("dataset"), dict) else {}
        ds_str = f"{ds.get('name', '?')}:{ds.get('version', '?')}" if ds else "-"
        metrics = rec.get("metrics") if isinstance(rec.get("metrics"), dict) else {}

        row = [
            _format_cell(rec.get("run_id")),
            _format_cell(rec.get("date")),
            _format_cell(rec.get("git_sha")),
            _format_cell(vers_str),
            _format_cell(ds_str),
            *(_format_cell(metrics.get(k)) for k in all_metric_keys),
            _format_cell(rec.get("notes", "")),
        ]
        lines.append("| " + " | ".join(row) + " |")

    return "\n".join(lines) + "\n"


def check_log(root: Path | None = None) -> tuple[bool, list[str]]:
    """Validate ``EVAL_LOG.jsonl`` syntax, required fields, unique run_ids, and graph links."""
    cfg = load_eval_config(root)
    repo_root: Path = cfg["root"]
    log_path = repo_root / cfg["eval_log"]
    rel_log = cfg["eval_log"]

    if not log_path.is_file():
        return True, []

    try:
        raw_lines = log_path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        return False, [f"{rel_log}: unable to read file: {exc}"]

    # Load graph node IDs if pm/graph.json exists
    graph_nodes: set[str] | None = None
    graph_path = repo_root / cfg["graph_path"]
    if graph_path.is_file():
        try:
            gdata = json.loads(graph_path.read_text(encoding="utf-8"))
            if isinstance(gdata, dict) and isinstance(gdata.get("nodes"), dict):
                graph_nodes = set(gdata["nodes"].keys())
        except (OSError, json.JSONDecodeError) as exc:
            return False, [f"{cfg['graph_path']}: invalid JSON: {exc}"]

    problems: list[str] = []
    seen_run_ids: dict[str, int] = {}

    for lineno, line in enumerate(raw_lines, start=1):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError as exc:
            problems.append(f"{rel_log}:{lineno}: invalid JSON: {exc}")
            continue

        if not isinstance(rec, dict):
            problems.append(f"{rel_log}:{lineno}: record must be a JSON object")
            continue

        missing = [
            f for f in REQUIRED_RECORD_FIELDS if f not in rec or rec[f] in (None, "")
        ]
        if missing:
            problems.append(
                f"{rel_log}:{lineno}: missing required fields: {', '.join(missing)}"
            )

        run_id = rec.get("run_id")
        if isinstance(run_id, str) and run_id:
            if run_id in seen_run_ids:
                problems.append(
                    f"{rel_log}:{lineno}: duplicate run_id '{run_id}' "
                    f"(first seen on line {seen_run_ids[run_id]})"
                )
            else:
                seen_run_ids[run_id] = lineno
        elif "run_id" in rec and rec["run_id"] not in (None, ""):
            problems.append(f"{rel_log}:{lineno}: 'run_id' must be a string")

        if "metrics" in rec and not isinstance(rec["metrics"], dict):
            problems.append(f"{rel_log}:{lineno}: 'metrics' must be a JSON object")

        ds = rec.get("dataset")
        if ds is not None:
            if not isinstance(ds, dict):
                problems.append(f"{rel_log}:{lineno}: 'dataset' must be a JSON object")
            else:
                if not ds.get("name") or not ds.get("version"):
                    problems.append(
                        f"{rel_log}:{lineno}: 'dataset' must include non-empty 'name' and 'version'"
                    )

        related = rec.get("related")
        if related is not None:
            if not isinstance(related, list) or not all(isinstance(x, str) for x in related):
                problems.append(f"{rel_log}:{lineno}: 'related' must be a list of node ID strings")
            elif graph_nodes is not None:
                for nid in related:
                    if nid not in graph_nodes:
                        problems.append(
                            f"{rel_log}:{lineno}: related node ID '{nid}' not found in {cfg['graph_path']}"
                        )

    return len(problems) == 0, problems


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m devkit.eval_log",
        description="Append-only evaluation ledger (add, diff, summary, check).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_add = sub.add_parser("add", help="Append a clean milestone eval run to EVAL_LOG.jsonl.")
    p_add.add_argument("--metrics", required=True, help="JSON object string or path to JSON file.")
    p_add.add_argument("--dataset", required=True, help="Dataset identifier in '<name>:<version>' format.")
    p_add.add_argument("--manifest-sha", default=None, help="Optional dataset manifest SHA.")
    p_add.add_argument("--evaluator", default=None, help="Optional evaluator version.")
    p_add.add_argument("--slices", default=None, help="Optional slice metrics JSON object string or file.")
    p_add.add_argument("--related", default=None, help="Optional comma-separated node IDs (e.g. REQ-004,EC-007).")
    p_add.add_argument("--artifacts", default=None, help="Optional external artifacts URI.")
    p_add.add_argument("--notes", required=True, help="Concise notes explaining the run.")

    p_diff = sub.add_parser("diff", help="Diff two eval runs (defaults to previous vs latest).")
    p_diff.add_argument("run_a", nargs="?", default=None, help="Baseline run_id (optional).")
    p_diff.add_argument("run_b", nargs="?", default=None, help="Target run_id (optional).")
    p_diff.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")

    p_sum = sub.add_parser("summary", help="Render a Markdown evaluation trajectory table.")
    p_sum.add_argument("--write", default=None, help="Optional output file path (written atomically).")

    sub.add_parser("check", help="Validate EVAL_LOG.jsonl schema, unique run_ids, and graph links.")

    return parser


def _format_delta(val: float | int | None) -> str:
    if val is None:
        return "n/a"
    sign = "+" if val > 0 else ""
    return f"{sign}{val}"


def _print_diff(result: dict[str, Any]) -> None:
    print(f"Diff: {result['run_a']} -> {result['run_b']}")
    if result["warnings"]:
        print("")
        for w in result["warnings"]:
            print(f"WARNING: {w}", file=sys.stderr)
            print(f"WARNING: {w}")

    print("\nChanged versions:")
    if result["version_changes"]:
        for ch in result["version_changes"]:
            print(f"  - {ch['name']}: {ch['from']} -> {ch['to']}")
    else:
        print("  (none)")

    print("\nMetric deltas:")
    if result["metric_deltas"]:
        for k, d in result["metric_deltas"].items():
            print(f"  - {k}: {d['from']} -> {d['to']} ({_format_delta(d['delta'])})")
    else:
        print("  (none)")

    if result["slice_deltas"]:
        print("\nSlice metric deltas:")
        for k, d in result["slice_deltas"].items():
            print(f"  - {k}: {d['from']} -> {d['to']} ({_format_delta(d['delta'])})")


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "add":
            cfg = load_eval_config()
            repo_root: Path = cfg["root"]
            metrics = _parse_json_or_file(args.metrics, "--metrics", repo_root)
            dataset = _parse_dataset(args.dataset, args.manifest_sha)
            slices = (
                _parse_json_or_file(args.slices, "--slices", repo_root)
                if args.slices is not None
                else None
            )
            related = (
                [item.strip() for item in args.related.split(",") if item.strip()]
                if args.related
                else None
            )
            rec = add_run(
                metrics=metrics,
                dataset=dataset,
                notes=args.notes,
                evaluator_version=args.evaluator,
                slice_metrics=slices,
                related=related,
                artifacts_uri=args.artifacts,
                root=repo_root,
            )
            print(f"Logged {rec['run_id']} to {cfg['eval_log']}")
            return 0

        if args.command == "diff":
            res = diff_runs(args.run_a, args.run_b)
            if args.as_json:
                print(json.dumps(res, indent=2, sort_keys=True, ensure_ascii=False))
            else:
                _print_diff(res)
            return 0

        if args.command == "summary":
            md = render_summary()
            if args.write:
                repo_root = get_root()
                out_path = Path(args.write)
                if not out_path.is_absolute():
                    out_path = repo_root / out_path
                _write_text_atomic(out_path, md)
                print(f"Wrote eval summary to {args.write}")
            else:
                print(md, end="")
            return 0

        if args.command == "check":
            ok, problems = check_log()
            if not ok:
                for msg in problems:
                    print(f"error: {msg}", file=sys.stderr)
                return 1
            print("eval_log check passed.")
            return 0

    except (EvalLogError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
