"""Integration tests for scripts/install.py (modular, idempotent, dual-harness installer)."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

INSTALL_SCRIPT = REPO_ROOT / "scripts" / "install.py"

ALL_EXPECTED_SKILLS = sorted(
    [
        "data-out-of-git",
        "meeting-notes-todo",
        "pm-audit-drift",
        "pm-eval-track",
        "pm-evolve",
        "pm-frame-build",
        "pm-reconcile",
        "pm-sync-brief",
        "version-components",
    ]
)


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


def _init_empty_git_repo(root: Path) -> Path:
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test Author")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "commit.gpgsign", "false")
    return root


def _run_installer(target: Path, *extra_args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(INSTALL_SCRIPT), "--target", str(target), *extra_args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
    )


class TestInstaller(unittest.TestCase):
    """Tests for full install, idempotency, subset install, and installed Antigravity hook execution."""

    def test_full_install_into_fresh_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = _init_empty_git_repo(Path(tmp))

            proc = _run_installer(target, "--modules", "all", "--harnesses", "both")
            self.assertEqual(proc.returncode, 0, proc.stderr)

            # Devkit scripts
            for rel in (
                "devkit/config.py",
                "devkit/hooks.py",
                "devkit/semver.py",
                "devkit/data_policy.py",
                "devkit/data_grandfathered.txt",
                "devkit/secrets_policy.py",
                "devkit/pm_graph.py",
                "devkit/eval_log.py",
            ):
                self.assertTrue((target / rel).is_file(), f"Missing installed file: {rel}")

            # Executable permission (+x) on devkit/hooks.py
            hooks_mode = (target / "devkit" / "hooks.py").stat().st_mode
            self.assertTrue(bool(hooks_mode & stat.S_IXUSR), "devkit/hooks.py must be executable")

            # All 9 skills installed in both harnesses
            for skills_root in (".claude/skills", ".agents/skills"):
                installed_skills = sorted(
                    p.name for p in (target / skills_root).iterdir() if p.is_dir()
                )
                self.assertEqual(installed_skills, ALL_EXPECTED_SKILLS)
                for skill in ALL_EXPECTED_SKILLS:
                    self.assertTrue((target / skills_root / skill / "SKILL.md").is_file())

            # Governance templates & policy tests
            for rel in (
                "AGENTS.md",
                "docs/ADR.md",
                "docs/OPEN_QUESTIONS.md",
                ".env.example",
                "tests/test_repo_policies.py",
                "tests/test_pm_policies.py",
            ):
                self.assertTrue((target / rel).is_file(), f"Missing template/test: {rel}")

            # Skips example/
            self.assertFalse((target / "example").exists(), "example/ must not be copied on install")

            # Starter devkit.json has no example/ references
            cfg_text = (target / "devkit.json").read_text(encoding="utf-8")
            self.assertNotIn("example/", cfg_text)
            cfg = json.loads(cfg_text)
            for section in ("protected", "data_policy", "secrets_policy", "semver", "pm"):
                self.assertIn(section, cfg)

    def test_idempotency_and_user_edit_preservation_vs_force(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = _init_empty_git_repo(Path(tmp))

            proc1 = _run_installer(target, "--modules", "all", "--harnesses", "both")
            self.assertEqual(proc1.returncode, 0, proc1.stderr)

            claude_path = target / ".claude" / "settings.json"
            ag_path = target / ".agents" / "hooks.json"
            claude_bytes_1 = claude_path.read_bytes()
            ag_bytes_1 = ag_path.read_bytes()

            # Simulate user edits to AGENTS.md and devkit.json
            agents_path = target / "AGENTS.md"
            devkit_cfg_path = target / "devkit.json"
            custom_agents = "# Custom AGENTS\nUser edit preserved.\n"
            custom_cfg = json.dumps({"_comment": "custom user config", "protected": []}, indent=2) + "\n"
            agents_path.write_text(custom_agents, encoding="utf-8")
            devkit_cfg_path.write_text(custom_cfg, encoding="utf-8")

            # Run exact same install a second time (without --force)
            proc2 = _run_installer(target, "--modules", "all", "--harnesses", "both")
            self.assertEqual(proc2.returncode, 0, proc2.stderr)

            # Hook configs are byte-identical with zero duplicates
            self.assertEqual(claude_path.read_bytes(), claude_bytes_1)
            self.assertEqual(ag_path.read_bytes(), ag_bytes_1)

            claude_data = json.loads(claude_path.read_text(encoding="utf-8"))
            pre_entries = claude_data["hooks"]["PreToolUse"]
            seen_pairs: list[tuple[str, str]] = []
            for entry in pre_entries:
                for hook in entry["hooks"]:
                    seen_pairs.append((entry["matcher"], hook["command"]))
            self.assertEqual(len(seen_pairs), len(set(seen_pairs)))

            # User edits preserved without --force
            self.assertEqual(agents_path.read_text(encoding="utf-8"), custom_agents)
            self.assertEqual(devkit_cfg_path.read_text(encoding="utf-8"), custom_cfg)

            # With --force, AGENTS.md and devkit.json are overwritten
            proc3 = _run_installer(target, "--modules", "all", "--harnesses", "both", "--force")
            self.assertEqual(proc3.returncode, 0, proc3.stderr)
            self.assertNotEqual(agents_path.read_text(encoding="utf-8"), custom_agents)
            self.assertNotEqual(devkit_cfg_path.read_text(encoding="utf-8"), custom_cfg)

    def test_subset_install_preserves_existing_custom_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = _init_empty_git_repo(Path(tmp))

            # Pre-seed custom hooks in both .agents/hooks.json and .claude/settings.json
            ag_path = target / ".agents" / "hooks.json"
            ag_path.parent.mkdir(parents=True, exist_ok=True)
            custom_ag = {
                "custom-team-hook": {
                    "PreToolUse": [
                        {
                            "matcher": "run_command",
                            "hooks": [{"type": "command", "command": "echo custom-ag"}],
                        }
                    ]
                }
            }
            ag_path.write_text(json.dumps(custom_ag, indent=2) + "\n", encoding="utf-8")

            claude_path = target / ".claude" / "settings.json"
            claude_path.parent.mkdir(parents=True, exist_ok=True)
            custom_claude = {
                "$schema": "https://json.schemastore.org/claude-code-settings.json",
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "Bash",
                            "hooks": [{"type": "command", "command": "echo custom-claude"}],
                        }
                    ]
                },
            }
            claude_bytes_before = json.dumps(custom_claude, indent=2) + "\n"
            claude_path.write_text(claude_bytes_before, encoding="utf-8")

            # Install only protected + secrets for antigravity
            proc = _run_installer(
                target, "--modules", "protected", "secrets", "--harnesses", "antigravity"
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)

            # Selected modules installed; unselected modules omitted
            self.assertTrue((target / "devkit" / "config.py").is_file())
            self.assertTrue((target / "devkit" / "hooks.py").is_file())
            self.assertTrue((target / "devkit" / "secrets_policy.py").is_file())
            self.assertTrue((target / "devkit" / "data_policy.py").is_file())
            self.assertFalse((target / "devkit" / "data_grandfathered.txt").exists())
            self.assertFalse((target / ".agents" / "skills" / "data-out-of-git").exists())
            self.assertFalse((target / "devkit" / "semver.py").exists())
            self.assertFalse((target / "devkit" / "pm_graph.py").exists())
            self.assertFalse((target / "AGENTS.md").exists())

            # devkit.json only has protected and secrets_policy
            cfg = json.loads((target / "devkit.json").read_text(encoding="utf-8"))
            self.assertIn("protected", cfg)
            self.assertIn("secrets_policy", cfg)
            self.assertNotIn("semver", cfg)
            self.assertNotIn("data_policy", cfg)
            self.assertNotIn("pm", cfg)

            # Antigravity custom hook group preserved alongside kit groups
            ag_data = json.loads(ag_path.read_text(encoding="utf-8"))
            self.assertIn("custom-team-hook", ag_data)
            self.assertIn("devkit-protected-paths", ag_data)
            self.assertIn("devkit-git-checks", ag_data)
            git_cmd = ag_data["devkit-git-checks"]["PreToolUse"][0]["hooks"][0]["command"]
            self.assertTrue(git_cmd.endswith(" secrets"), f"Expected only secrets check: {git_cmd}")

            # Untargeted .claude/settings.json untouched
            self.assertEqual(claude_path.read_text(encoding="utf-8"), claude_bytes_before)

    def test_installed_antigravity_hooks_execute_from_agents_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = _init_empty_git_repo(Path(tmp))

            proc = _run_installer(target, "--modules", "all", "--harnesses", "both")
            self.assertEqual(proc.returncode, 0, proc.stderr)

            ag_data = json.loads((target / ".agents" / "hooks.json").read_text(encoding="utf-8"))
            hook_cmd = ag_data["devkit-protected-paths"]["PreToolUse"][0]["hooks"][0]["command"]

            # Execute installed hook command with cwd = <target>/.agents/
            env = os.environ.copy()
            env["DEVKIT_PYTHON"] = sys.executable
            env["DEVKIT_ROOT"] = str(target)

            protected_event = {
                "toolCall": {
                    "name": "write_file",
                    "args": {"TargetFile": str(target / "src" / "app" / "schemas" / "out.json")},
                },
                "cwd": str(target),
            }
            res_prot = subprocess.run(
                ["/bin/sh", "-c", hook_cmd],
                cwd=str(target / ".agents"),
                env=env,
                input=json.dumps(protected_event),
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_prot.returncode, 0, res_prot.stderr)
            out_prot = json.loads(res_prot.stdout)
            self.assertEqual(out_prot["decision"], "force_ask")
            self.assertIn("Protected path", out_prot.get("reason", ""))

            normal_event = {
                "toolCall": {
                    "name": "write_file",
                    "args": {"TargetFile": str(target / "src" / "app" / "main.py")},
                },
                "cwd": str(target),
            }
            res_norm = subprocess.run(
                ["/bin/sh", "-c", hook_cmd],
                cwd=str(target / ".agents"),
                env=env,
                input=json.dumps(normal_event),
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_norm.returncode, 0, res_norm.stderr)
            out_norm = json.loads(res_norm.stdout)
            self.assertEqual(out_norm["decision"], "ask")
            self.assertNotIn("reason", out_norm)

    def test_standalone_secrets_subset_executes_from_agents_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = _init_empty_git_repo(Path(tmp))
            (target / ".env").write_text("SECRET_KEY=demo_placeholder\n", encoding="utf-8")

            proc = _run_installer(target, "--modules", "secrets", "--harnesses", "antigravity")
            self.assertEqual(proc.returncode, 0, proc.stderr)

            ag_data = json.loads((target / ".agents" / "hooks.json").read_text(encoding="utf-8"))
            git_cmd = ag_data["devkit-git-checks"]["PreToolUse"][0]["hooks"][0]["command"]
            self.assertTrue(git_cmd.endswith(" secrets"), git_cmd)

            env = os.environ.copy()
            env["DEVKIT_PYTHON"] = sys.executable
            env["DEVKIT_ROOT"] = str(target)

            add_event = {
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "git add .env"},
                },
                "cwd": str(target),
            }
            res = subprocess.run(
                ["/bin/sh", "-c", git_cmd],
                cwd=str(target / ".agents"),
                env=env,
                input=json.dumps(add_event),
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            out = json.loads(res.stdout)
            self.assertEqual(out["decision"], "force_ask")
            self.assertIn("Potential secret in git", out.get("reason", ""))
            self.assertNotIn("demo_placeholder", out.get("reason", ""))


if __name__ == "__main__":
    unittest.main()
