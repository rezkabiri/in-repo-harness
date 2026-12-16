"""Unit and integration tests for devkit.data_policy."""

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

from devkit import data_policy  # noqa: E402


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


def _run_data_cli(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["DEVKIT_ROOT"] = str(repo)
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{REPO_ROOT}{os.pathsep}{existing_pp}" if existing_pp else str(REPO_ROOT)
    return subprocess.run(
        [sys.executable, "-m", "devkit.data_policy", *args],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
    )


def _init_repo(root: Path, data_cfg: dict[str, Any] | None = None) -> Path:
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test Author")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "commit.gpgsign", "false")
    cfg = {"data_policy": data_cfg if data_cfg is not None else {}}
    (root / "devkit.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    return root


class TestDataPolicyClassification(unittest.TestCase):
    """Classification rules: extensions, name_patterns, max_bytes, allowed, allowed_large."""

    def test_classification_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve()
            (repo / "devkit.json").write_text(
                json.dumps(
                    {
                        "data_policy": {
                            "max_bytes": 1000,
                            "name_patterns": ["*_raw.json"],
                            "allowed": ["tests/fixtures/**"],
                            "allowed_large": ["tests/golden/**"],
                        }
                    }
                ),
                encoding="utf-8",
            )
            cfg = data_policy.load_policy_config(repo)

            # Code file under limit -> pass
            self.assertIsNone(data_policy.classify("src/app.py", 500, cfg))

            # Data extensions (case-insensitive) -> data file
            self.assertEqual(data_policy.classify("data/items.csv", 100, cfg), "a data file")
            self.assertEqual(data_policy.classify("docs/REPORT.PDF", 100, cfg), "a data file")
            self.assertEqual(data_policy.classify("out/table.parquet", 100, cfg), "a data file")

            # Name pattern -> data file by its name
            self.assertEqual(
                data_policy.classify("exports/dump_raw.json", 100, cfg),
                "a data file by its name",
            )
            # Non-matching JSON -> pass
            self.assertIsNone(data_policy.classify("config/settings.json", 100, cfg))

            # Over max_bytes -> size violation (even for code or allowed fixtures!)
            over_code = data_policy.classify("src/huge.py", 1500, cfg)
            self.assertIsNotNone(over_code)
            self.assertIn("over the", over_code or "")

            over_allowed = data_policy.classify("tests/fixtures/big.csv", 1500, cfg)
            self.assertIsNotNone(over_allowed)
            self.assertIn("over the", over_allowed or "")

            # Allowed fixture under max_bytes -> pass
            self.assertIsNone(data_policy.classify("tests/fixtures/small.csv", 200, cfg))

            # Allowed large -> passes even when over max_bytes and data extension
            self.assertIsNone(data_policy.classify("tests/golden/snapshot.csv", 5000, cfg))

            # Grandfathered -> exempt
            self.assertIsNone(
                data_policy.classify("legacy/old.csv", 5000, cfg, grandfathered={"legacy/old.csv"})
            )

    def test_extensions_replace_vs_extra_extensions_extend(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve()

            # Replace default extensions with only .dta
            (repo / "devkit.json").write_text(
                json.dumps({"data_policy": {"extensions": [".dta"]}}),
                encoding="utf-8",
            )
            cfg_replace = data_policy.load_policy_config(repo)
            self.assertIsNone(data_policy.classify("data/a.csv", 10, cfg_replace))
            self.assertEqual(data_policy.classify("data/a.dta", 10, cfg_replace), "a data file")

            # Extend default extensions with .dta
            (repo / "devkit.json").write_text(
                json.dumps({"data_policy": {"extra_extensions": ["dta"]}}),
                encoding="utf-8",
            )
            cfg_extend = data_policy.load_policy_config(repo)
            self.assertEqual(data_policy.classify("data/a.csv", 10, cfg_extend), "a data file")
            self.assertEqual(data_policy.classify("data/a.dta", 10, cfg_extend), "a data file")


class TestDataPolicyGitModes(unittest.TestCase):
    """--staged, --would-add, tracked, --paths-only, and grandfathered list."""

    def test_staged_uses_staged_blob_sizes_and_honours_grandfathered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(
                Path(tmp).resolve(),
                {
                    "max_bytes": 500,
                    "grandfathered": "devkit/data_grandfathered.txt",
                },
            )
            (repo / "devkit").mkdir()
            (repo / "devkit" / "data_grandfathered.txt").write_text(
                "# legacy\nlegacy/kept.csv\n", encoding="utf-8"
            )
            (repo / "legacy").mkdir()
            (repo / "legacy" / "kept.csv").write_text("a,b\n1,2\n", encoding="utf-8")
            (repo / "src").mkdir()
            (repo / "src" / "blob.txt").write_text("x" * 800, encoding="utf-8")

            _git(repo, "add", "legacy/kept.csv", "src/blob.txt")
            # Shrink working-tree file AFTER staging: --staged MUST still inspect the 800-byte staged blob!
            (repo / "src" / "blob.txt").write_text("tiny", encoding="utf-8")

            violations = data_policy.check_staged(root=repo)
            paths = [p for p, _ in violations]
            self.assertEqual(paths, ["src/blob.txt"])
            self.assertNotIn("legacy/kept.csv", paths)

            # Verify CLI --staged exits 1 and reports src/blob.txt
            proc = _run_data_cli(repo, "--staged")
            self.assertEqual(proc.returncode, 1)
            self.assertIn("src/blob.txt", proc.stdout)
            self.assertNotIn("legacy/kept.csv", proc.stdout)

    def test_would_add_honours_gitignore_and_all_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(Path(tmp).resolve())
            (repo / ".gitignore").write_text("ignored/\n*.log\n", encoding="utf-8")
            (repo / "ignored").mkdir()
            (repo / "ignored" / "secret_data.csv").write_text("a,b\n", encoding="utf-8")
            (repo / "debug.log").write_text("line1\n", encoding="utf-8")
            (repo / "visible.csv").write_text("x,y\n", encoding="utf-8")
            (repo / "ok.py").write_text("print(1)\n", encoding="utf-8")

            # -A stages visible.csv and ok.py, but ignores ignored/secret_data.csv and debug.log
            violations = data_policy.check_would_add(["-A"], root=repo)
            self.assertEqual([p for p, _ in violations], ["visible.csv"])

            # Explicit CLI --would-add -- -A exits 1 with visible.csv
            proc = _run_data_cli(repo, "--would-add", "--", "-A")
            self.assertEqual(proc.returncode, 1)
            self.assertIn("visible.csv", proc.stdout)
            self.assertNotIn("secret_data.csv", proc.stdout)
            self.assertNotIn("debug.log", proc.stdout)

            # --paths-only prints bare paths and exits 0
            proc_po = _run_data_cli(repo, "--would-add", "--paths-only", "--", "-A")
            self.assertEqual(proc_po.returncode, 0)
            self.assertEqual(proc_po.stdout.strip().splitlines(), ["visible.csv"])

            # Adding only ok.py -> clean exit 0
            proc_ok = _run_data_cli(repo, "--would-add", "--", "ok.py")
            self.assertEqual(proc_ok.returncode, 0)


class TestExtractGitAddArgs(unittest.TestCase):
    """Shell command parsing for extract_git_add_args and find_git_subcommands."""

    def test_simple_chained_git_c_and_quoted_commit_messages(self) -> None:
        self.assertEqual(
            data_policy.extract_git_add_args("git add a.csv b.py"),
            [["a.csv", "b.py"]],
        )
        self.assertEqual(
            data_policy.extract_git_add_args(
                "echo hi && git -C subdir add foo.csv ; git -c core.autocrlf=false add -A || git add bar.tsv"
            ),
            [["foo.csv"], ["-A"], ["bar.tsv"]],
        )
        # Quoted commit message containing "git add" MUST NOT trigger git add detection
        cmd = 'git commit -m "fix: mention git add foo.csv in docs"'
        self.assertEqual(data_policy.extract_git_add_args(cmd), [])
        self.assertEqual(data_policy.find_git_subcommands(cmd), {"commit"})

        # Multiline script with both git add and git commit
        multiline = "git add src/a.py\ngit commit -m 'feat: add a'"
        self.assertEqual(data_policy.extract_git_add_args(multiline), [["src/a.py"]])
        self.assertEqual(data_policy.find_git_subcommands(multiline), {"add", "commit"})


if __name__ == "__main__":
    unittest.main()
