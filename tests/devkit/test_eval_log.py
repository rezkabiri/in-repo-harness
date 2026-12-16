"""Unit and CLI tests for devkit/eval_log.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from devkit import eval_log, pm_graph, semver  # noqa: E402


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed:\n{proc.stdout}\n{proc.stderr}")
    return proc


def _run_cli(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["DEVKIT_ROOT"] = str(repo)
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{REPO_ROOT}{os.pathsep}{existing_pp}" if existing_pp else str(REPO_ROOT)
    return subprocess.run(
        [sys.executable, "-m", "devkit.eval_log", *args],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
    )


def _init_eval_repo(root: Path, *, with_semver: bool = True) -> Path:
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test Author")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "commit.gpgsign", "false")

    cfg: dict[str, Any] = {
        "pm": {
            "stage": 3,
            "docs_dir": "docs",
            "graph_path": "pm/graph.json",
            "eval_log": "evals/EVAL_LOG.jsonl",
            "eval_kpis": ["accuracy", "latency_p95_ms"],
        }
    }
    if with_semver:
        cfg["semver"] = {
            "base_ref": "main",
            "components": {
                "extractor": {
                    "paths": ["src/extractor"],
                    "map": "src/extractor",
                }
            },
            "groups": {
                "pipeline": {
                    "components": ["extractor"],
                    "map": "src",
                }
            },
        }
        (root / "src" / "extractor").mkdir(parents=True)
        (root / "src" / "extractor" / "run.py").write_text("def run(): return 1\n", encoding="utf-8")

    (root / "devkit.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    if with_semver:
        semver.add_version("extractor", "major", "Initial extractor", root=root)
        semver.add_version("pipeline", "major", "Initial pipeline", root=root)

    _git(root, "add", "-A")
    _git(root, "commit", "-m", "chore: initial commit")
    return root


class TestEvalLog(unittest.TestCase):
    """Tests for eval_log add, diff, summary, and check."""

    def test_add_refuses_dirty_tree_and_unmapped_semver_then_succeeds_clean(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_eval_repo(Path(tmp), with_semver=True)

            # 1. Dirty working tree -> refused
            (repo / "untracked.txt").write_text("dirty\n", encoding="utf-8")
            dirty_proc = _run_cli(
                repo,
                "add",
                "--metrics",
                '{"accuracy": 0.9}',
                "--dataset",
                "gold:v1",
                "--notes",
                "dirty attempt",
            )
            self.assertEqual(dirty_proc.returncode, 1)
            self.assertIn("working tree is dirty", dirty_proc.stderr)
            (repo / "untracked.txt").unlink()

            # 2. Clean commit with unmapped semver code -> refused
            (repo / "src" / "extractor" / "run.py").write_text(
                "def run(): return 2\n", encoding="utf-8"
            )
            _git(repo, "add", "-A")
            _git(repo, "commit", "-m", "feat: unmapped change")

            unmapped_proc = _run_cli(
                repo,
                "add",
                "--metrics",
                '{"accuracy": 0.91}',
                "--dataset",
                "gold:v1",
                "--notes",
                "unmapped attempt",
            )
            self.assertEqual(unmapped_proc.returncode, 1)
            self.assertIn("semver check failed", unmapped_proc.stderr)

            # 3. Record semver versions, commit cleanly -> add succeeds and stamps all fields
            semver.add_version("extractor", "minor", "Return 2", root=repo)
            semver.add_version("pipeline", "minor", "Bump extractor", root=repo)
            _git(repo, "add", "-A")
            _git(repo, "commit", "-m", "chore: version extractor and pipeline")

            expected_sha = _git(repo, "rev-parse", "--short", "HEAD").stdout.strip()
            expected_extractor_label = semver.label("extractor", root=repo)
            expected_pipeline_label = semver.label("pipeline", root=repo)

            ok_proc = _run_cli(
                repo,
                "add",
                "--metrics",
                '{"accuracy": 0.94, "latency_p95_ms": 180}',
                "--dataset",
                "gold:v1",
                "--manifest-sha",
                "sha256:abc123",
                "--evaluator",
                "eval-v2",
                "--slices",
                '{"EC-001": 0.95}',
                "--related",
                "REQ-001,EC-001",
                "--artifacts",
                "gs://bucket/evals/run1",
                "--notes",
                "Baseline milestone",
            )
            self.assertEqual(ok_proc.returncode, 0, ok_proc.stderr)

            records = eval_log.read_records(repo / "evals" / "EVAL_LOG.jsonl")
            self.assertEqual(len(records), 1)
            rec = records[0]
            self.assertEqual(rec["git_sha"], expected_sha)
            self.assertEqual(rec["branch"], "main")
            self.assertEqual(
                rec["versions"],
                {
                    "extractor": expected_extractor_label,
                    "pipeline": expected_pipeline_label,
                },
            )
            self.assertEqual(
                rec["dataset"],
                {"name": "gold", "version": "v1", "manifest_sha": "sha256:abc123"},
            )
            self.assertEqual(rec["evaluator_version"], "eval-v2")
            self.assertEqual(rec["metrics"], {"accuracy": 0.94, "latency_p95_ms": 180})
            self.assertEqual(rec["slice_metrics"], {"EC-001": 0.95})
            self.assertEqual(rec["related"], ["REQ-001", "EC-001"])
            self.assertEqual(rec["artifacts_uri"], "gs://bucket/evals/run1")
            self.assertEqual(rec["notes"], "Baseline milestone")

    def test_diff_computes_deltas_versions_and_apples_to_apples_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_eval_repo(Path(tmp), with_semver=False)
            log_path = repo / "evals" / "EVAL_LOG.jsonl"
            log_path.parent.mkdir(parents=True, exist_ok=True)

            run_1 = {
                "run_id": "run-001",
                "date": "2026-01-10",
                "git_sha": "aaa1111",
                "branch": "main",
                "versions": {"extractor": "1.0.0", "pipeline": "1.0.0"},
                "dataset": {"name": "gold", "version": "v1", "manifest_sha": "sha1"},
                "evaluator_version": "eval-v1",
                "metrics": {"accuracy": 0.80, "latency_p95_ms": 200},
                "slice_metrics": {"EC-001": 0.50},
                "notes": "First run",
            }
            run_2 = {
                "run_id": "run-002",
                "date": "2026-01-11",
                "git_sha": "bbb2222",
                "branch": "main",
                "versions": {"extractor": "1.1.0", "pipeline": "1.0.0"},
                "dataset": {"name": "gold", "version": "v1", "manifest_sha": "sha1"},
                "evaluator_version": "eval-v1",
                "metrics": {"accuracy": 0.92, "latency_p95_ms": 180},
                "slice_metrics": {"EC-001": 0.85},
                "notes": "Improved extractor",
            }
            run_3 = {
                "run_id": "run-003",
                "date": "2026-01-12",
                "git_sha": "ccc3333",
                "branch": "main",
                "versions": {"extractor": "1.1.0", "pipeline": "1.0.0"},
                "dataset": {"name": "gold", "version": "v2", "manifest_sha": "sha2"},
                "evaluator_version": "eval-v2",
                "metrics": {"accuracy": 0.95, "latency_p95_ms": 170},
                "slice_metrics": {"EC-001": 0.90},
                "notes": "New dataset & evaluator",
            }
            log_path.write_text(
                "\n".join(json.dumps(r) for r in (run_1, run_2, run_3)) + "\n",
                encoding="utf-8",
            )

            # Apples-to-apples diff (--json)
            proc_clean = _run_cli(repo, "diff", "run-001", "run-002", "--json")
            self.assertEqual(proc_clean.returncode, 0, proc_clean.stderr)
            d12 = json.loads(proc_clean.stdout)
            self.assertTrue(d12["apples_to_apples"])
            self.assertEqual(d12["warnings"], [])
            self.assertEqual(
                d12["version_changes"],
                [{"name": "extractor", "from": "1.0.0", "to": "1.1.0"}],
            )
            self.assertAlmostEqual(d12["metric_deltas"]["accuracy"]["delta"], 0.12)
            self.assertEqual(d12["metric_deltas"]["latency_p95_ms"]["delta"], -20)
            self.assertAlmostEqual(d12["slice_deltas"]["EC-001"]["delta"], 0.35)

            # Non-apples-to-apples diff (--json & text)
            proc_warn_json = _run_cli(repo, "diff", "run-002", "run-003", "--json")
            self.assertEqual(proc_warn_json.returncode, 0, proc_warn_json.stderr)
            d23 = json.loads(proc_warn_json.stdout)
            self.assertFalse(d23["apples_to_apples"])
            warnings_joined = "\n".join(d23["warnings"])
            self.assertIn("dataset.version", warnings_joined)
            self.assertIn("dataset.manifest_sha", warnings_joined)
            self.assertIn("evaluator_version", warnings_joined)

            proc_warn_txt = _run_cli(repo, "diff", "run-002", "run-003")
            self.assertEqual(proc_warn_txt.returncode, 0)
            self.assertIn("NOT APPLES-TO-APPLES", proc_warn_txt.stdout)
            self.assertIn("NOT APPLES-TO-APPLES", proc_warn_txt.stderr)
            self.assertIn("Slice metric deltas:", proc_warn_txt.stdout)

    def test_summary_stdout_and_atomic_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_eval_repo(Path(tmp), with_semver=False)
            log_path = repo / "evals" / "EVAL_LOG.jsonl"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text(
                json.dumps(
                    {
                        "run_id": "run-001",
                        "date": "2026-01-10",
                        "git_sha": "abc1234",
                        "branch": "main",
                        "versions": {"extractor": "1.0.0"},
                        "dataset": {"name": "gold", "version": "v1"},
                        "metrics": {"accuracy": 0.91, "latency_p95_ms": 150},
                        "notes": "Initial benchmark",
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            proc_stdout = _run_cli(repo, "summary")
            self.assertEqual(proc_stdout.returncode, 0, proc_stdout.stderr)
            self.assertIn("# Evaluation Trajectory", proc_stdout.stdout)
            self.assertIn("| Run ID | Date | Git SHA | Versions | Dataset | accuracy | latency_p95_ms | Notes |", proc_stdout.stdout)
            self.assertIn("run-001", proc_stdout.stdout)

            proc_write = _run_cli(repo, "summary", "--write", "docs/EVALS.md")
            self.assertEqual(proc_write.returncode, 0, proc_write.stderr)
            out_file = repo / "docs" / "EVALS.md"
            self.assertTrue(out_file.is_file())
            self.assertEqual(out_file.read_text(encoding="utf-8"), proc_stdout.stdout)

    def test_check_absent_valid_and_failure_modes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_eval_repo(Path(tmp), with_semver=False)

            # 1. Absent log -> passes
            proc_absent = _run_cli(repo, "check")
            self.assertEqual(proc_absent.returncode, 0, proc_absent.stderr)

            # Build pm/graph.json with REQ-001 so related ID validation is active
            (repo / "docs").mkdir(parents=True, exist_ok=True)
            (repo / "docs" / "REQUIREMENTS.md").write_text(
                "## REQ-001: Core requirement\n- **Status:** Active\n",
                encoding="utf-8",
            )
            pm_graph.build_graph(repo)

            log_path = repo / "evals" / "EVAL_LOG.jsonl"
            log_path.parent.mkdir(parents=True, exist_ok=True)

            valid_rec = {
                "run_id": "run-001",
                "date": "2026-01-10",
                "git_sha": "abc1234",
                "dataset": {"name": "gold", "version": "v1"},
                "metrics": {"accuracy": 0.9},
                "related": ["REQ-001"],
                "notes": "Valid",
            }
            log_path.write_text(json.dumps(valid_rec) + "\n", encoding="utf-8")
            proc_valid = _run_cli(repo, "check")
            self.assertEqual(proc_valid.returncode, 0, proc_valid.stderr)

            # 2. Malformed JSONL -> fails
            log_path.write_text("{not valid json\n", encoding="utf-8")
            ok_bad_json, probs = eval_log.check_log(repo)
            self.assertFalse(ok_bad_json)
            self.assertTrue(any("invalid JSON" in p for p in probs))

            # 3. Missing required fields -> fails
            log_path.write_text(json.dumps({"run_id": "run-002"}) + "\n", encoding="utf-8")
            ok_missing, probs = eval_log.check_log(repo)
            self.assertFalse(ok_missing)
            self.assertTrue(any("missing required fields" in p for p in probs))

            # 4. Duplicate run_id -> fails
            log_path.write_text(
                json.dumps(valid_rec) + "\n" + json.dumps(valid_rec) + "\n",
                encoding="utf-8",
            )
            ok_dup, probs = eval_log.check_log(repo)
            self.assertFalse(ok_dup)
            self.assertTrue(any("duplicate run_id 'run-001'" in p for p in probs))

            # 5. Dangling related ID when pm/graph.json exists -> fails
            dangling_rec = dict(valid_rec, run_id="run-003", related=["REQ-999"])
            log_path.write_text(json.dumps(dangling_rec) + "\n", encoding="utf-8")
            proc_dangling = _run_cli(repo, "check")
            self.assertEqual(proc_dangling.returncode, 1)
            self.assertIn("related node ID 'REQ-999' not found", proc_dangling.stderr)


if __name__ == "__main__":
    unittest.main()
