"""Subprocess integration tests for devkit/hooks.py (Claude Code & Antigravity)."""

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

HOOKS_SCRIPT = REPO_ROOT / "devkit" / "hooks.py"

from devkit import semver  # noqa: E402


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


def _run_hook(
    repo: Path,
    checks: list[str],
    event: dict[str, Any] | str,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["DEVKIT_ROOT"] = str(repo)
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{REPO_ROOT}{os.pathsep}{existing_pp}" if existing_pp else str(REPO_ROOT)
    stdin_text = event if isinstance(event, str) else json.dumps(event)
    return subprocess.run(
        [sys.executable, str(HOOKS_SCRIPT), *checks],
        cwd=str(repo),
        env=env,
        input=stdin_text,
        capture_output=True,
        text=True,
    )


def _claude_file_event(
    path: str,
    cwd: Path | None = None,
    key: str = "file_path",
) -> dict[str, Any]:
    ev: dict[str, Any] = {"tool_name": "Edit", "tool_input": {key: path}}
    if cwd is not None:
        ev["cwd"] = str(cwd)
    return ev


def _ag_file_event(
    path: str,
    cwd: Path | None = None,
    key: str = "TargetFile",
) -> dict[str, Any]:
    ev: dict[str, Any] = {"toolCall": {"name": "write_file", "args": {key: path}}}
    if cwd is not None:
        ev["cwd"] = str(cwd)
    return ev


def _claude_cmd_event(cmd: str, cwd: Path | None = None) -> dict[str, Any]:
    ev: dict[str, Any] = {"tool_name": "Bash", "tool_input": {"command": cmd}}
    if cwd is not None:
        ev["cwd"] = str(cwd)
    return ev


def _ag_cmd_event(cmd: str, cwd: Path | None = None) -> dict[str, Any]:
    ev: dict[str, Any] = {"toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}}
    if cwd is not None:
        ev["cwd"] = str(cwd)
    return ev


def _init_repo(root: Path) -> Path:
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test Author")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "commit.gpgsign", "false")

    (root / "src" / "schemas" / "v1").mkdir(parents=True)
    (root / "src" / "schemas" / "v1" / "out.json").write_text("{}\n", encoding="utf-8")
    (root / "migrations").mkdir(parents=True)
    (root / "migrations" / "001_init.sql").write_text("-- sql\n", encoding="utf-8")
    (root / "src" / "comp").mkdir(parents=True)
    (root / "src" / "comp" / "main.py").write_text("x = 1\n", encoding="utf-8")
    (root / "src" / "normal.py").write_text("y = 2\n", encoding="utf-8")

    cfg = {
        "protected": [
            {"glob": "src/schemas/**", "reason": "Output contract."},
            {"glob": "migrations/", "reason": "Database migration."},
            {"glob": "*.schema.json", "reason": "JSON schema contract."},
        ],
        "data_policy": {
            "max_bytes": 1000000,
            "allowed": ["tests/fixtures/**"],
        },
        "secrets_policy": {
            "allowed": ["tests/fixtures/**", ".env.example"],
        },
        "semver": {
            "base_ref": "main",
            "components": {
                "comp": {"paths": ["src/comp"], "map": "src/comp"},
            },
        },
    }
    (root / "devkit.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    semver.add_version("comp", "initial", "init comp", root=root)
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "chore: initial commit")
    return root


class TestHooksProtected(unittest.TestCase):
    """Protected path hook across both harnesses and glob shapes."""

    def test_protected_ask_and_pass_both_harnesses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(Path(tmp).resolve())
            outside = Path(tmp).resolve().parent / "outside_file.schema.json"

            # 1. Absolute path matching **
            abs_target = str(repo / "src" / "schemas" / "v1" / "out.json")
            for is_ag, ev in (
                (False, _claude_file_event(abs_target, repo)),
                (True, _ag_file_event(abs_target, repo)),
            ):
                proc = _run_hook(repo, ["protected"], ev)
                self.assertEqual(proc.returncode, 0)
                out = json.loads(proc.stdout)
                if is_ag:
                    self.assertEqual(out["decision"], "force_ask")
                    self.assertIn("Protected path src/schemas/v1/out.json", out["reason"])
                else:
                    hs = out["hookSpecificOutput"]
                    self.assertEqual(hs["permissionDecision"], "ask")
                    self.assertIn("Protected path src/schemas/v1/out.json", hs["permissionDecisionReason"])

            # 2. Relative path resolved against cwd (trailing slash glob: migrations/)
            rel_ev_claude = _claude_file_event("001_init.sql", cwd=repo / "migrations")
            proc_rel = _run_hook(repo, ["protected"], rel_ev_claude)
            self.assertEqual(proc_rel.returncode, 0)
            self.assertIn(
                "migrations/001_init.sql",
                json.loads(proc_rel.stdout)["hookSpecificOutput"]["permissionDecisionReason"],
            )

            # 3. Bare basename glob (*.schema.json) via Antigravity AbsolutePath
            base_ev_ag = _ag_file_event(str(repo / "deep" / "api.schema.json"), repo, key="AbsolutePath")
            proc_base = _run_hook(repo, ["protected"], base_ev_ag)
            self.assertEqual(proc_base.returncode, 0)
            out_base = json.loads(proc_base.stdout)
            self.assertEqual(out_base["decision"], "force_ask")
            self.assertIn("*.schema.json", out_base["reason"])

            # 4. Claude notebook_path
            nb_ev = _claude_file_event("src/schemas/v1/out.json", cwd=repo, key="notebook_path")
            proc_nb = _run_hook(repo, ["protected"], nb_ev)
            self.assertEqual(proc_nb.returncode, 0)
            self.assertIn(
                "Output contract.",
                json.loads(proc_nb.stdout)["hookSpecificOutput"]["permissionDecisionReason"],
            )

            # 5. Unprotected file -> pass (empty stdout for Claude, {"decision": "ask"} for Antigravity)
            proc_pass_c = _run_hook(repo, ["protected"], _claude_file_event("src/normal.py", repo))
            self.assertEqual(proc_pass_c.returncode, 0)
            self.assertEqual(proc_pass_c.stdout.strip(), "")

            proc_pass_ag = _run_hook(repo, ["protected"], _ag_file_event("src/normal.py", repo))
            self.assertEqual(proc_pass_ag.returncode, 0)
            out_pass_ag = json.loads(proc_pass_ag.stdout)
            self.assertEqual(out_pass_ag, {"decision": "ask"})
            self.assertNotIn(out_pass_ag["decision"], ("allow", "deny"))

            # 6. Outside-root path is ignored (passes)
            proc_out_c = _run_hook(repo, ["protected"], _claude_file_event(str(outside), repo))
            self.assertEqual(proc_out_c.stdout.strip(), "")
            proc_out_ag = _run_hook(repo, ["protected"], _ag_file_event(str(outside), repo))
            self.assertEqual(json.loads(proc_out_ag.stdout), {"decision": "ask"})


class TestHooksDataSecretsVersions(unittest.TestCase):
    """Data, secrets, versions, combined Antigravity checks, fail-safe, and exit codes."""

    def test_data_ask_on_add_commit_and_push(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(Path(tmp).resolve())
            (repo / "dump.csv").write_text("a,b\n1,2\n", encoding="utf-8")

            # git add -> asks
            p_add = _run_hook(repo, ["data"], _claude_cmd_event("git add dump.csv", repo))
            self.assertEqual(p_add.returncode, 0)
            self.assertIn("Data in git:", json.loads(p_add.stdout)["hookSpecificOutput"]["permissionDecisionReason"])

            # Stage dump.csv -> git commit asks
            _git(repo, "add", "dump.csv")
            p_com = _run_hook(repo, ["data"], _ag_cmd_event('git commit -m "add dump"', repo))
            out_com = json.loads(p_com.stdout)
            self.assertEqual(out_com["decision"], "force_ask")
            self.assertIn("dump.csv", out_com["reason"])

            # Commit dump.csv -> git push asks
            _git(repo, "commit", "-m", "chore: commit dump")
            p_push = _run_hook(repo, ["data"], _claude_cmd_event("git push origin main", repo))
            self.assertIn("dump.csv", json.loads(p_push.stdout)["hookSpecificOutput"]["permissionDecisionReason"])

    def test_secrets_ask_on_add_commit_push_without_leaking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(Path(tmp).resolve())
            fake_pat = "ghp_" + "Z9y8X7w6V5u4T3s2R1q0P9o8N7m6L5k4J3i2"
            (repo / "src" / "token.py").write_text(f"PAT = '{fake_pat}'\n", encoding="utf-8")

            # git add -> asks without leaking secret
            p_add = _run_hook(repo, ["secrets"], _ag_cmd_event("git add src/token.py", repo))
            out_add = json.loads(p_add.stdout)
            self.assertEqual(out_add["decision"], "force_ask")
            self.assertIn("Potential secret in git:", out_add["reason"])
            self.assertIn("github_pat", out_add["reason"])
            self.assertNotIn(fake_pat, p_add.stdout)
            self.assertNotIn(fake_pat, p_add.stderr)

            # git commit -> asks without leaking secret
            _git(repo, "add", "src/token.py")
            p_com = _run_hook(repo, ["secrets"], _claude_cmd_event('git commit -m "add token"', repo))
            self.assertIn("github_pat", json.loads(p_com.stdout)["hookSpecificOutput"]["permissionDecisionReason"])
            self.assertNotIn(fake_pat, p_com.stdout)
            self.assertNotIn(fake_pat, p_com.stderr)

            # git push -> asks without leaking secret
            _git(repo, "commit", "-m", "chore: commit token")
            p_push = _run_hook(repo, ["secrets"], _ag_cmd_event("git push", repo))
            out_push = json.loads(p_push.stdout)
            self.assertEqual(out_push["decision"], "force_ask")
            self.assertIn("github_pat", out_push["reason"])
            self.assertNotIn(fake_pat, p_push.stdout)
            self.assertNotIn(fake_pat, p_push.stderr)

    def test_versions_ask_on_unmapped_commit_and_pass_once_recorded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(Path(tmp).resolve())
            (repo / "src" / "comp" / "main.py").write_text("x = 2\n", encoding="utf-8")

            # Unmapped commit -> asks
            p_fail = _run_hook(repo, ["versions"], _claude_cmd_event('git commit -m "change comp"', repo))
            self.assertEqual(p_fail.returncode, 0)
            reason = json.loads(p_fail.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
            self.assertIn("Semantic versions:", reason)
            self.assertIn("version-components", reason)

            # Record version -> passes
            semver.add_version("comp", "minor", "x = 2", root=repo)
            p_pass_c = _run_hook(repo, ["versions"], _claude_cmd_event('git commit -m "change comp"', repo))
            self.assertEqual(p_pass_c.stdout.strip(), "")

            p_pass_ag = _run_hook(repo, ["versions"], _ag_cmd_event('git commit -m "change comp"', repo))
            self.assertEqual(json.loads(p_pass_ag.stdout), {"decision": "ask"})

    def test_combined_antigravity_checks_join_reasons_with_pipe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(Path(tmp).resolve())
            fake_key = "AIza" + "SyC1d2E3f4G5h6I7j8K9l0M1n2O3p4Q5r6S"

            # Trigger all three: secret file, data file, and unmapped component
            (repo / "src" / "leak.py").write_text(f"K = '{fake_key}'\n", encoding="utf-8")
            (repo / "table.csv").write_text("a,b\n1,2\n", encoding="utf-8")
            (repo / "src" / "comp" / "main.py").write_text("x = 999\n", encoding="utf-8")
            _git(repo, "add", "src/leak.py", "table.csv", "src/comp/main.py")

            proc = _run_hook(
                repo,
                ["secrets", "data", "versions"],
                _ag_cmd_event('git commit -m "all three"', repo),
            )
            self.assertEqual(proc.returncode, 0)
            out = json.loads(proc.stdout)
            self.assertEqual(out["decision"], "force_ask")
            parts = out["reason"].split(" | ")
            self.assertEqual(len(parts), 3, f"Expected 3 joined reasons, got: {out['reason']}")
            self.assertTrue(parts[0].startswith("Potential secret in git:"))
            self.assertTrue(parts[1].startswith("Data in git:"))
            self.assertTrue(parts[2].startswith("Semantic versions:"))
            self.assertNotIn(fake_key, proc.stdout)

    def test_broken_config_fails_safe_ask_and_unknown_check_exits_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(Path(tmp).resolve())
            (repo / "devkit.json").write_text("{not valid json", encoding="utf-8")

            # Claude Code fail-safe ask
            p_c = _run_hook(repo, ["protected"], _claude_file_event("src/normal.py", repo))
            self.assertEqual(p_c.returncode, 0)
            reason_c = json.loads(p_c.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
            self.assertIn("The protected hook failed (ValueError:", reason_c)

            # Antigravity fail-safe force_ask
            p_ag = _run_hook(repo, ["data"], _ag_cmd_event("git add a.py", repo))
            self.assertEqual(p_ag.returncode, 0)
            out_ag = json.loads(p_ag.stdout)
            self.assertEqual(out_ag["decision"], "force_ask")
            self.assertIn("The data hook failed (ValueError:", out_ag["reason"])

            # Unknown check exits 2
            p_unk = _run_hook(repo, ["nonexistent"], _claude_cmd_event("ls", repo))
            self.assertEqual(p_unk.returncode, 2)
            self.assertIn("Usage:", p_unk.stderr)


if __name__ == "__main__":
    unittest.main()
