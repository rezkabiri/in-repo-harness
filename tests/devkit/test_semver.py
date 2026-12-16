"""Comprehensive unit and integration tests for devkit.semver."""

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

from devkit import semver  # noqa: E402


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
    )
    if check and proc.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} failed (rc={proc.returncode}):\n"
            f"stdout: {proc.stdout}\nstderr: {proc.stderr}"
        )
    return proc


def _run_semver_cli(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["DEVKIT_ROOT"] = str(repo)
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{REPO_ROOT}{os.pathsep}{existing_pp}" if existing_pp else str(REPO_ROOT)
    return subprocess.run(
        [sys.executable, "-m", "devkit.semver", *args],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
    )


def _init_scratch_repo(root: Path, config: dict[str, Any] | None = None) -> Path:
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test Author")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "commit.gpgsign", "false")

    (root / "src" / "alpha").mkdir(parents=True, exist_ok=True)
    (root / "src" / "beta").mkdir(parents=True, exist_ok=True)
    (root / "src" / "shared").mkdir(parents=True, exist_ok=True)

    (root / "src" / "alpha" / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    (root / "src" / "alpha" / "README.md").write_text("# Alpha\n", encoding="utf-8")
    (root / "src" / "beta" / "b.py").write_text("def b():\n    return 2\n", encoding="utf-8")
    (root / "src" / "shared" / "common.py").write_text("CONST = 1\n", encoding="utf-8")

    cfg = config if config is not None else {
        "semver": {
            "base_ref": "main",
            "components": {
                "alpha": {
                    "paths": ["src/alpha"],
                    "params": {"model": "m1", "temperature": 0},
                    "map": "src/alpha",
                },
                "beta": {
                    "paths": ["src/beta"],
                    "map": "src/beta",
                },
            },
            "groups": {
                "pipeline": {
                    "components": ["alpha", "beta"],
                    "map": "src",
                }
            },
            "shared": ["src/shared/common.py"],
            "unhashed": ["CHANGELOG.md"],
        }
    }
    (root / "devkit.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    return root


def _commit_all(repo: Path, msg: str) -> None:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", msg)


class TestSemverHashingAndMaps(unittest.TestCase):
    """Map locations, hashing exclusions, shared files, files CLI, labels, providers."""

    def test_map_location_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve()
            (repo / "pkg" / "dir_comp").mkdir(parents=True)
            (repo / "pkg" / "dir_comp" / "x.py").write_text("x = 1\n", encoding="utf-8")
            (repo / "pkg" / "file_comp").mkdir(parents=True)
            (repo / "pkg" / "file_comp" / "single.py").write_text("y = 2\n", encoding="utf-8")
            (repo / "pkg" / "explicit_maps").mkdir(parents=True)

            cfg = {
                "semver": {
                    "components": {
                        "from_dir": {"paths": ["pkg/dir_comp"]},
                        "from_file": {"paths": ["pkg/file_comp/single.py"]},
                        "explicit": {"paths": ["pkg/dir_comp"], "map": "pkg/explicit_maps"},
                    },
                    "groups": {
                        "grp": {"components": ["from_dir", "from_file"], "map": "pkg/explicit_maps"},
                    },
                }
            }
            (repo / "devkit.json").write_text(json.dumps(cfg), encoding="utf-8")

            self.assertEqual(
                semver.map_path_for("from_dir", root=repo),
                repo / "pkg" / "dir_comp" / "VERSIONS.json",
            )
            self.assertEqual(
                semver.map_path_for("from_file", root=repo),
                repo / "pkg" / "file_comp" / "VERSIONS.json",
            )
            self.assertEqual(
                semver.map_path_for("explicit", root=repo),
                repo / "pkg" / "explicit_maps" / "VERSIONS.json",
            )
            self.assertEqual(
                semver.map_path_for("grp", root=repo),
                repo / "pkg" / "explicit_maps" / "VERSIONS.json",
            )

    def test_readme_map_unhashed_and_shared_hashing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp).resolve())
            h_alpha_0 = semver.component_hash("alpha", root=repo)
            h_beta_0 = semver.component_hash("beta", root=repo)

            # Editing README.md, CHANGELOG.md, and writing VERSIONS.json must NOT move hash
            (repo / "src" / "alpha" / "README.md").write_text("# Updated\n", encoding="utf-8")
            (repo / "src" / "alpha" / "CHANGELOG.md").write_text("v1\n", encoding="utf-8")
            (repo / "src" / "alpha" / "__pycache__").mkdir()
            (repo / "src" / "alpha" / "__pycache__" / "a.cpython-311.pyc").write_bytes(b"\x00\x01")
            (repo / "src" / "alpha" / "temp.tmp").write_text("tmp", encoding="utf-8")

            self.assertEqual(semver.component_hash("alpha", root=repo), h_alpha_0)

            semver.add_version("alpha", "initial", "initial alpha", root=repo)
            self.assertEqual(semver.component_hash("alpha", root=repo), h_alpha_0)

            # Verify `files NAME` CLI output
            proc = _run_semver_cli(repo, "files", "alpha")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(
                proc.stdout.strip().splitlines(),
                ["src/alpha/a.py", "src/shared/common.py"],
            )

            # Editing shared file changes ALL components' hashes
            (repo / "src" / "shared" / "common.py").write_text("CONST = 2\n", encoding="utf-8")
            self.assertNotEqual(semver.component_hash("alpha", root=repo), h_alpha_0)
            self.assertNotEqual(semver.component_hash("beta", root=repo), h_beta_0)

    def test_add_progression_refusals_and_unmapping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp).resolve())

            # Group add fails while members are unmapped
            with self.assertRaises(semver.SemverError):
                semver.add_version("pipeline", "initial", "group init", root=repo)

            # Initial entry is always 1.0.0 with level "initial"
            e1 = semver.add_version("alpha", "minor", "first", root=repo)
            self.assertEqual(e1["version"], "1.0.0")
            self.assertEqual(e1["level"], "initial")

            # Refuses already-mapped hash
            with self.assertRaises(semver.SemverError) as ctx:
                semver.add_version("alpha", "patch", "dup", root=repo)
            self.assertIn("already 1.0.0", str(ctx.exception))

            semver.add_version("beta", "initial", "first beta", root=repo)
            g1 = semver.add_version("pipeline", "initial", "first pipeline", root=repo)
            self.assertEqual(g1["version"], "1.0.0")
            self.assertEqual(g1["components"], {"alpha": "1.0.0", "beta": "1.0.0"})

            # Edit unmaps alpha and pipeline (not beta)
            (repo / "src" / "alpha" / "a.py").write_text("def a():\n    return 2\n", encoding="utf-8")
            status = {r["name"]: r["version"] for r in semver.get_status(root=repo)}
            self.assertIsNone(status["alpha"])
            self.assertEqual(status["beta"], "1.0.0")
            self.assertIsNone(status["pipeline"])

            # Minor -> 1.1.0
            e2 = semver.add_version("alpha", "minor", "return 2", root=repo)
            self.assertEqual(e2["version"], "1.1.0")

            # Major -> 2.0.0
            (repo / "src" / "alpha" / "a.py").write_text("def a():\n    return '3'\n", encoding="utf-8")
            e3 = semver.add_version("alpha", "major", "return str", root=repo)
            self.assertEqual(e3["version"], "2.0.0")

            # Patch -> 2.0.1
            (repo / "src" / "alpha" / "a.py").write_text("def a():\n    # comment\n    return '3'\n", encoding="utf-8")
            e4 = semver.add_version("alpha", "patch", "add comment", root=repo)
            self.assertEqual(e4["version"], "2.0.1")

            g2 = semver.add_version("pipeline", "major", "alpha contract changed", root=repo)
            self.assertEqual(g2["version"], "2.0.0")
            self.assertEqual(g2["components"], {"alpha": "2.0.1", "beta": "1.0.0"})

    def test_label_overrides_missing_path_and_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp).resolve())
            semver.add_version("alpha", "initial", "init", root=repo)

            # Label without overrides or with matching defaults
            self.assertEqual(semver.label("alpha", root=repo), "1.0.0")
            self.assertEqual(semver.label("alpha", {"model": "m1", "temperature": 0}, root=repo), "1.0.0")
            # Label with overrides
            self.assertEqual(
                semver.label("alpha", {"model": "m2", "temperature": 0, "notes": False}, root=repo),
                '1.0.0+{"model":"m2","notes":false}',
            )

            # Missing configured path is an error
            cfg = json.loads((repo / "devkit.json").read_text(encoding="utf-8"))
            cfg["semver"]["components"]["ghost"] = {"paths": ["src/does_not_exist"]}
            (repo / "devkit.json").write_text(json.dumps(cfg), encoding="utf-8")
            with self.assertRaises(semver.SemverError) as ctx:
                semver.component_files("ghost", root=repo)
            self.assertIn("src/does_not_exist", str(ctx.exception))

        # Dynamic provider adds new component and overrides existing one
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp).resolve())
            (repo / "src" / "gamma").mkdir(parents=True)
            (repo / "src" / "gamma" / "g.py").write_text("g = 1\n", encoding="utf-8")
            (repo / "src" / "dyn_prov.py").write_text(
                "def get_components():\n"
                "    return {\n"
                "        'gamma': {'paths': ['src/gamma'], 'map': 'src/gamma'},\n"
                "        'alpha': {'paths': ['src/alpha'], 'params': {'model': 'overridden'}, 'map': 'src/alpha'},\n"
                "    }\n",
                encoding="utf-8",
            )
            cfg = json.loads((repo / "devkit.json").read_text(encoding="utf-8"))
            cfg["semver"]["provider"] = "dyn_prov:get_components"
            cfg["semver"]["pythonpath"] = ["src"]
            (repo / "devkit.json").write_text(json.dumps(cfg), encoding="utf-8")

            # Use CLI subprocess so sys.modules stays isolated per test
            proc = _run_semver_cli(repo, "status", "--json")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            rows = {r["name"]: r for r in json.loads(proc.stdout)}
            self.assertIn("gamma", rows)
            # Hash of alpha with overridden param differs from default param hash
            self.assertNotEqual(rows["alpha"]["hash"], semver.component_hash("alpha", {"model": "m1", "temperature": 0}, root=repo))

    def test_cli_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp).resolve())

            # Unmapped -> check exits 1
            p_chk = _run_semver_cli(repo, "check")
            self.assertEqual(p_chk.returncode, 1)
            self.assertIn("alpha", p_chk.stdout)

            # add -> 0
            self.assertEqual(_run_semver_cli(repo, "add", "alpha", "initial", "--reason", "init").returncode, 0)
            # duplicate add -> 1
            p_dup = _run_semver_cli(repo, "add", "alpha", "patch", "--reason", "dup")
            self.assertEqual(p_dup.returncode, 1)
            self.assertIn("already 1.0.0", p_dup.stderr)

            self.assertEqual(_run_semver_cli(repo, "add", "beta", "initial", "--reason", "init").returncode, 0)
            self.assertEqual(_run_semver_cli(repo, "add", "pipeline", "initial", "--reason", "init").returncode, 0)

            # All mapped -> check exits 0
            self.assertEqual(_run_semver_cli(repo, "check").returncode, 0)

            # status --json -> 0 and valid JSON
            p_st = _run_semver_cli(repo, "status", "--json")
            self.assertEqual(p_st.returncode, 0)
            data = json.loads(p_st.stdout)
            self.assertEqual([r["name"] for r in data], ["alpha", "beta", "pipeline"])
            self.assertTrue(all(r["version"] == "1.0.0" for r in data))


class TestSemverValidator(unittest.TestCase):
    """Validator catches wrong bump, duplicate hash, group mismatch, and conflicts."""

    def test_validate_entries_problems(self) -> None:
        bad_bump = [
            {"version": "1.0.0", "hash": "aaaa1111bbbb2222", "level": "initial", "date": "2026-01-01", "reason": "init"},
            {"version": "1.2.0", "hash": "cccc3333dddd4444", "level": "patch", "date": "2026-01-02", "reason": "oops"},
        ]
        probs = semver.validate_entries("alpha", bad_bump)
        self.assertTrue(any("a patch bump should give 1.0.1" in p for p in probs), probs)

        dup_hash = [
            {"version": "1.0.0", "hash": "aaaa1111bbbb2222", "level": "initial", "date": "2026-01-01", "reason": "init"},
            {"version": "1.0.1", "hash": "aaaa1111bbbb2222", "level": "patch", "date": "2026-01-02", "reason": "dup"},
        ]
        probs_dup = semver.validate_entries("alpha", dup_hash)
        self.assertTrue(any("duplicate hash" in p for p in probs_dup), probs_dup)

        # Keeping both sides of a conflict by hand produces a wrong bump (e.g. 1.1.0 followed by 1.0.1)
        both_sides = [
            {"version": "1.0.0", "hash": "h0", "level": "initial", "date": "2026-01-01", "reason": "init"},
            {"version": "1.1.0", "hash": "h1", "level": "minor", "date": "2026-01-02", "reason": "main"},
            {"version": "1.0.1", "hash": "h2", "level": "patch", "date": "2026-01-03", "reason": "branch"},
        ]
        probs_both = semver.validate_entries("alpha", both_sides)
        self.assertTrue(any("a patch bump should give 1.1.1" in p for p in probs_both), probs_both)

        # Group member mismatch
        bad_group = [
            {
                "version": "1.0.0",
                "hash": "g0",
                "level": "initial",
                "date": "2026-01-01",
                "reason": "init",
                "components": {"alpha": "1.0.0"},
            }
        ]
        probs_grp = semver.validate_entries("pipeline", bad_group, group_members=["alpha", "beta"])
        self.assertTrue(any("do not match declared members" in p for p in probs_grp), probs_grp)

    def test_validate_all_catches_conflicted_map(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp).resolve())
            mpath = repo / "src" / "alpha" / "VERSIONS.json"
            mpath.write_text(
                '{\n  "alpha": [\n<<<<<<< HEAD\n    {}\n=======\n    {}\n>>>>>>> main\n  ]\n}\n',
                encoding="utf-8",
            )
            probs = semver.validate_all(root=repo)
            self.assertTrue(any("conflict markers" in p for p in probs), probs)
            with self.assertRaises(semver.SemverError):
                semver.read_map(mpath, repo)


class TestSemverReconcileAndConfirm(unittest.TestCase):
    """Reconciliation, conflict parsing, confirm, and full multi-branch merge test."""

    def _seed_initial_main(self, repo: Path) -> None:
        semver.add_version("alpha", "initial", "initial alpha", root=repo)
        semver.add_version("beta", "initial", "initial beta", root=repo)
        semver.add_version("pipeline", "initial", "initial pipeline", root=repo)
        _commit_all(repo, "feat: initial 1.0.0")

    def test_reconcile_patch_after_minor_and_group_renumbering(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp).resolve())
            self._seed_initial_main(repo)

            # Branch cut from 1.0.0
            _git(repo, "checkout", "-b", "feat-patch")
            (repo / "src" / "alpha" / "patch.py").write_text("p = 1\n", encoding="utf-8")
            semver.add_version("alpha", "patch", "small refactor", root=repo)
            semver.add_version("pipeline", "patch", "alpha refactor", root=repo)
            _commit_all(repo, "refactor: patch alpha")

            # Advance main with a minor bump
            _git(repo, "checkout", "main")
            (repo / "src" / "alpha" / "minor.py").write_text("m = 1\n", encoding="utf-8")
            semver.add_version("alpha", "minor", "new behaviour", root=repo)
            semver.add_version("pipeline", "minor", "alpha minor", root=repo)
            _commit_all(repo, "feat: minor alpha")

            # Merge main into feat-patch -> conflict in VERSIONS.json
            _git(repo, "checkout", "feat-patch")
            merge_proc = _git(repo, "merge", "main", check=False)
            self.assertNotEqual(merge_proc.returncode, 0, "Expected conflict in VERSIONS.json")

            # Normal check fails on conflict markers
            ok, msgs = semver.check_versions(root=repo)
            self.assertFalse(ok)
            self.assertTrue(any("conflict markers" in m for m in msgs), msgs)

            # Dry run writes nothing
            alpha_map = repo / "src" / "alpha" / "VERSIONS.json"
            before_dry = alpha_map.read_text(encoding="utf-8")
            dry_lines = semver.reconcile(onto="main", dry_run=True, root=repo)
            self.assertTrue(dry_lines)
            self.assertEqual(alpha_map.read_text(encoding="utf-8"), before_dry)

            # Real reconcile resolves conflict
            lines = semver.reconcile(onto="main", root=repo)
            self.assertTrue(any("alpha rebased 1.0.1 -> 1.1.1" in ln for ln in lines), lines)
            self.assertTrue(any("pipeline rebased 1.0.1 -> 1.1.1" in ln for ln in lines), lines)

            alpha_entries = semver.read_map(alpha_map, repo)["alpha"]
            self.assertEqual(alpha_entries[-1]["version"], "1.1.1")
            self.assertEqual(alpha_entries[-1]["level"], "patch")
            self.assertEqual(alpha_entries[-1]["rebased"]["onto"], "main")
            self.assertEqual(alpha_entries[-1]["rebased"]["confirmed"], False)
            self.assertEqual(alpha_entries[-1]["rebased"]["was"][0]["version"], "1.0.1")

            pipe_entries = semver.read_map(repo / "src" / "VERSIONS.json", repo)["pipeline"]
            self.assertEqual(pipe_entries[-1]["version"], "1.1.1")
            self.assertEqual(pipe_entries[-1]["components"], {"alpha": "1.1.1", "beta": "1.0.0"})

            # Plain check passes, check --against main fails (unconfirmed)
            self.assertTrue(semver.check_versions(root=repo)[0])
            ok_against, msgs_against = semver.check_versions(against="main", root=repo)
            self.assertFalse(ok_against)
            self.assertTrue(any("unconfirmed" in m.lower() for m in msgs_against), msgs_against)

            # Confirm alpha and pipeline -> check --against main passes
            conf_a = semver.confirm("alpha", None, "verified no output diff", onto="main", root=repo)
            self.assertEqual(conf_a["rebased"]["confirmed"]["by"], "Test Author")
            self.assertEqual(conf_a["rebased"]["confirmed"]["reason"], "verified no output diff")
            self.assertEqual(conf_a["rebased"]["confirmed"]["carried"], "patch")

            semver.confirm("pipeline", None, "verified end-to-end", onto="main", root=repo)
            self.assertTrue(semver.check_versions(against="main", root=repo)[0])

    def test_reconcile_collapse_multiple_entries_at_largest_level(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp).resolve())
            self._seed_initial_main(repo)

            # Branch adds patch (1.0.1) then minor (1.1.0)
            _git(repo, "checkout", "-b", "feat-multi")
            (repo / "src" / "alpha" / "f1.py").write_text("x = 1\n", encoding="utf-8")
            semver.add_version("alpha", "patch", "first refactor", root=repo)
            semver.add_version("pipeline", "patch", "first refactor", root=repo)
            _commit_all(repo, "refactor: f1")

            (repo / "src" / "alpha" / "f2.py").write_text("y = 2\n", encoding="utf-8")
            semver.add_version("alpha", "minor", "add feature y", root=repo)
            semver.add_version("pipeline", "minor", "add feature y", root=repo)
            _commit_all(repo, "feat: f2")

            # Main advances with a patch (1.0.1)
            _git(repo, "checkout", "main")
            (repo / "src" / "alpha" / "m1.py").write_text("m = 1\n", encoding="utf-8")
            semver.add_version("alpha", "patch", "main patch", root=repo)
            semver.add_version("pipeline", "patch", "main patch", root=repo)
            _commit_all(repo, "fix: main patch")

            _git(repo, "checkout", "feat-multi")
            _git(repo, "merge", "main", check=False)

            semver.reconcile(onto="main", root=repo)
            entries = semver.read_map(repo / "src" / "alpha" / "VERSIONS.json", repo)["alpha"]
            # Collapses 1.0.1 + 1.1.0 into one minor bump from main's 1.0.1 -> 1.1.0
            self.assertEqual(len(entries), 3)
            self.assertEqual(entries[-1]["version"], "1.1.0")
            self.assertEqual(entries[-1]["level"], "minor")
            self.assertEqual(len(entries[-1]["rebased"]["was"]), 2)
            self.assertIn("first refactor", entries[-1]["reason"])
            self.assertIn("add feature y", entries[-1]["reason"])

    def test_reconcile_already_following_unchanged_and_same_change_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp).resolve())
            self._seed_initial_main(repo)

            # Already-following branch is unchanged
            _git(repo, "checkout", "-b", "feat-clean")
            (repo / "src" / "alpha" / "c.py").write_text("c = 1\n", encoding="utf-8")
            semver.add_version("alpha", "patch", "clean patch", root=repo)
            semver.add_version("pipeline", "patch", "clean patch", root=repo)
            _commit_all(repo, "refactor: clean")

            lines = semver.reconcile(onto="main", root=repo)
            self.assertEqual(lines, [])
            entries = semver.read_map(repo / "src" / "alpha" / "VERSIONS.json", repo)["alpha"]
            self.assertEqual(entries[-1]["version"], "1.0.1")
            self.assertNotIn("rebased", entries[-1])

        # Same change on both sides -> dropped
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp).resolve())
            self._seed_initial_main(repo)

            _git(repo, "checkout", "-b", "feat-same")
            (repo / "src" / "alpha" / "a.py").write_text("def a():\n    return 99\n", encoding="utf-8")
            semver.add_version("alpha", "minor", "branch change", root=repo)
            semver.add_version("pipeline", "minor", "branch change", root=repo)
            _commit_all(repo, "feat: same on branch")

            _git(repo, "checkout", "main")
            (repo / "src" / "alpha" / "a.py").write_text("def a():\n    return 99\n", encoding="utf-8")
            # Different bump level on main so VERSIONS.json differs while code hash matches!
            semver.add_version("alpha", "patch", "main change", root=repo)
            semver.add_version("pipeline", "patch", "main change", root=repo)
            _commit_all(repo, "fix: same on main")

            _git(repo, "checkout", "feat-same")
            _git(repo, "merge", "main", check=False)

            # Because code hash is identical on both sides, branch's entry isn't even provisional
            # (target already has the hash). Let's also test when branch had a distinct intermediate
            # hash and then reverted/matched target's hash:
            _git(repo, "merge", "--abort", check=False)

        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp).resolve())
            self._seed_initial_main(repo)

            _git(repo, "checkout", "-b", "feat-drop")
            (repo / "src" / "alpha" / "a.py").write_text("def a():\n    return 42\n", encoding="utf-8")
            semver.add_version("alpha", "minor", "branch 42", root=repo)
            semver.add_version("pipeline", "minor", "branch 42", root=repo)
            _commit_all(repo, "feat: 42")

            _git(repo, "checkout", "main")
            (repo / "src" / "alpha" / "a.py").write_text("def a():\n    return 100\n", encoding="utf-8")
            semver.add_version("alpha", "minor", "main 100", root=repo)
            semver.add_version("pipeline", "minor", "main 100", root=repo)
            _commit_all(repo, "feat: 100")

            _git(repo, "checkout", "feat-drop")
            _git(repo, "merge", "main", check=False)
            # Developer resolves code conflict by taking main's version (return 100)
            (repo / "src" / "alpha" / "a.py").write_text("def a():\n    return 100\n", encoding="utf-8")

            lines = semver.reconcile(onto="main", root=repo)
            self.assertTrue(any("alpha dropped" in ln for ln in lines), lines)
            entries = semver.read_map(repo / "src" / "alpha" / "VERSIONS.json", repo)["alpha"]
            self.assertEqual(len(entries), 2)
            self.assertEqual(entries[-1]["version"], "1.1.0")
            self.assertNotIn("rebased", entries[-1])

    def test_parse_sides_diff3_and_from_ref_recovery(self) -> None:
        # diff3 conflict markers: base hunk between ||||||| and ======= is ignored
        conflicted = (
            '{\n'
            '  "alpha": [\n'
            '    {"version": "1.0.0", "hash": "h0", "level": "initial", "date": "2026-01-01", "reason": "init"},\n'
            '<<<<<<< HEAD\n'
            '    {"version": "1.0.1", "hash": "h1", "level": "patch", "date": "2026-01-02", "reason": "ours"}\n'
            '||||||| base\n'
            '    {"version": "0.0.0", "hash": "hbase", "level": "patch", "date": "2026-01-01", "reason": "base"}\n'
            '=======\n'
            '    {"version": "1.1.0", "hash": "h2", "level": "minor", "date": "2026-01-02", "reason": "theirs"}\n'
            '>>>>>>> main\n'
            '  ]\n'
            '}\n'
        )
        ours_t, theirs_t = semver.parse_sides(conflicted)
        self.assertNotIn("hbase", ours_t)
        self.assertNotIn("hbase", theirs_t)
        ours = json.loads(ours_t)["alpha"]
        theirs = json.loads(theirs_t)["alpha"]
        merged = semver.union_entries(ours, theirs)
        self.assertEqual([e["hash"] for e in merged], ["h0", "h1", "h2"])

        # --from recovers entries lost when a rebase took base's side of VERSIONS.json
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp).resolve())
            self._seed_initial_main(repo)

            _git(repo, "checkout", "-b", "feat-rebase")
            (repo / "src" / "alpha" / "r.py").write_text("r = 1\n", encoding="utf-8")
            semver.add_version("alpha", "minor", "recovered minor", root=repo)
            semver.add_version("pipeline", "minor", "recovered minor", root=repo)
            _commit_all(repo, "feat: r")
            old_branch_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()

            _git(repo, "checkout", "main")
            (repo / "src" / "alpha" / "m.py").write_text("m = 1\n", encoding="utf-8")
            semver.add_version("alpha", "patch", "main patch", root=repo)
            semver.add_version("pipeline", "patch", "main patch", root=repo)
            _commit_all(repo, "fix: m")

            # Simulate rebase where main's VERSIONS.json was kept in working tree
            _git(repo, "checkout", "feat-rebase")
            _git(repo, "merge", "main", check=False)
            _git(repo, "checkout", "main", "--", "src/alpha/VERSIONS.json", "src/VERSIONS.json")

            # Reconcile with --from <old_branch_sha> recovers the minor level!
            lines = semver.reconcile(onto="main", from_refs=[old_branch_sha], root=repo)
            self.assertTrue(any("alpha rebased 1.1.0 -> 1.1.0" in ln for ln in lines), lines)
            alpha_entries = semver.read_map(repo / "src" / "alpha" / "VERSIONS.json", repo)["alpha"]
            self.assertEqual(alpha_entries[-1]["level"], "minor")
            self.assertEqual(alpha_entries[-1]["version"], "1.1.0")
            self.assertIn("recovered minor", alpha_entries[-1]["reason"])

    def test_confirm_raise_lower_refusals_and_already_on_base(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp).resolve())
            self._seed_initial_main(repo)

            # Set up a reconciled branch with alpha=1.1.1 (patch) and pipeline=1.1.1 (patch)
            _git(repo, "checkout", "-b", "feat-conf")
            (repo / "src" / "alpha" / "p.py").write_text("p = 1\n", encoding="utf-8")
            semver.add_version("alpha", "patch", "branch patch", root=repo)
            semver.add_version("pipeline", "patch", "branch patch", root=repo)
            _commit_all(repo, "refactor: p")

            _git(repo, "checkout", "main")
            (repo / "src" / "alpha" / "m.py").write_text("m = 1\n", encoding="utf-8")
            semver.add_version("alpha", "minor", "main minor", root=repo)
            semver.add_version("pipeline", "minor", "main minor", root=repo)
            _commit_all(repo, "feat: m")

            _git(repo, "checkout", "feat-conf")
            _git(repo, "merge", "main", check=False)

            # Confirm refuses while behind (and refuses empty reason)
            with self.assertRaises(semver.SemverError):
                semver.confirm("alpha", None, "   ", onto="main", root=repo)

            # Reconcile first
            semver.reconcile(onto="main", root=repo)

            # Confirm pipeline first, then raise alpha from patch -> minor:
            # pipeline's components must update to alpha=1.2.0 and pipeline's confirmed resets to False!
            semver.confirm("pipeline", None, "initial confirm", onto="main", root=repo)
            pipe_before = semver.read_map(repo / "src" / "VERSIONS.json", repo)["pipeline"][-1]
            self.assertTrue(pipe_before["rebased"]["confirmed"])

            # Add one more provisional entry on alpha (1.1.2) so we can verify renumbering of later entries too
            (repo / "src" / "alpha" / "p2.py").write_text("p2 = 2\n", encoding="utf-8")
            semver.add_version("alpha", "patch", "follow-up patch", root=repo)

            # Raising alpha's rebased entry from patch (1.1.1) -> minor (1.2.0) renumbers 1.1.2 -> 1.2.1
            conf = semver.confirm("alpha", "minor", "actually changes output", onto="main", root=repo)
            self.assertEqual(conf["version"], "1.2.0")
            self.assertEqual(conf["level"], "minor")
            alpha_entries = semver.read_map(repo / "src" / "alpha" / "VERSIONS.json", repo)["alpha"]
            self.assertEqual([e["version"] for e in alpha_entries[-2:]], ["1.2.0", "1.2.1"])

            # Group was updated to alpha=1.2.0 and un-confirmed
            pipe_after = semver.read_map(repo / "src" / "VERSIONS.json", repo)["pipeline"][-1]
            self.assertEqual(pipe_after["components"]["alpha"], "1.2.0")
            self.assertEqual(pipe_after["rebased"]["confirmed"], False)

            # Lowering alpha's rebased entry back to patch (1.1.1) renumbers later entry 1.2.1 -> 1.1.2
            conf_low = semver.confirm("alpha", "patch", "re-checked: no output change", onto="main", root=repo)
            self.assertEqual(conf_low["version"], "1.1.1")
            alpha_entries_low = semver.read_map(repo / "src" / "alpha" / "VERSIONS.json", repo)["alpha"]
            self.assertEqual([e["version"] for e in alpha_entries_low[-2:]], ["1.1.1", "1.1.2"])

            # Refuses non-carried component (beta has no rebased entry)
            with self.assertRaises(semver.SemverError) as ctx_nc:
                semver.confirm("beta", None, "no rebased entry", onto="main", root=repo)
            self.assertIn("no provisional rebased entry", str(ctx_nc.exception))

            # Commit unconfirmed pipeline entry and merge to main:
            # once an unconfirmed rebased entry is on base (main), it is NOT reported as unconfirmed
            # and confirm refuses to modify it!
            semver.add_version("pipeline", "patch", "follow-up group", root=repo)
            _commit_all(repo, "chore: merge with unconfirmed rebased entry")

            _git(repo, "checkout", "main")
            _git(repo, "merge", "--no-ff", "feat-conf", "-m", "merge feat-conf")

            self.assertEqual(semver.unconfirmed("main", root=repo), [])
            self.assertTrue(semver.check_versions(against="main", root=repo)[0])

            with self.assertRaises(semver.SemverError) as ctx_base:
                semver.confirm("alpha", "minor", "too late", onto="main", root=repo)
            self.assertIn("already has", str(ctx_base.exception))

    def test_confirm_refuses_behind_map(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp).resolve())
            self._seed_initial_main(repo)

            # Create a branch with a provisional entry, advance main, without reconciling
            _git(repo, "checkout", "-b", "feat-behind")
            (repo / "src" / "alpha" / "b1.py").write_text("b = 1\n", encoding="utf-8")
            semver.add_version("alpha", "patch", "branch patch", root=repo)
            _commit_all(repo, "refactor: b1")

            _git(repo, "checkout", "main")
            (repo / "src" / "alpha" / "m1.py").write_text("m = 1\n", encoding="utf-8")
            semver.add_version("alpha", "minor", "main minor", root=repo)
            _commit_all(repo, "feat: m1")

            _git(repo, "checkout", "feat-behind")
            with self.assertRaises(semver.SemverError) as ctx:
                semver.confirm("alpha", None, "cannot confirm behind", onto="main", root=repo)
            self.assertIn("behind", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
