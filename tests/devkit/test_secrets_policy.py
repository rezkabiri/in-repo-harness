"""Unit and integration tests for devkit.secrets_policy."""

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

from devkit import secrets_policy  # noqa: E402


# Build synthetic test tokens dynamically so this test file itself never triggers secrets_policy.
def _fake_secrets() -> dict[str, str]:
    return {
        "private_key_header": "-----BEGIN " + "RSA PRIVATE KEY-----",
        "google_api_key": "AIza" + "SyB9xK2mN4pQ8rT1vW5yZ7aC3eF6gH0jL2m",
        "openai_api_key": "sk-" + "1234567890abcdefghij1234",
        "anthropic_api_key": "sk-" + "ant-api03-abcdef1234567890",
        "aws_access_key_id": "AKIA" + "IOSFODNN7EXAMPLE",
        "github_pat": "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8",
        "slack_token": "xoxb" + "-1234567890-abcdef123456",
    }


def _fake_service_account_json() -> tuple[str, str]:
    pk_marker = "MIIEvQIBADANBgkqhkiG9w0FAKEKEYBODY"
    content = (
        "{\n"
        '  "type": ' + '"service_account",\n'
        '  "project_id": "demo-project",\n'
        '  "private_' + 'key": "' + pk_marker + '"\n'
        "}\n"
    )
    return content, pk_marker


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


def _run_secrets_cli(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["DEVKIT_ROOT"] = str(repo)
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{REPO_ROOT}{os.pathsep}{existing_pp}" if existing_pp else str(REPO_ROOT)
    return subprocess.run(
        [sys.executable, "-m", "devkit.secrets_policy", *args],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
    )


def _init_repo(root: Path, secrets_cfg: dict[str, Any] | None = None) -> Path:
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test Author")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "commit.gpgsign", "false")
    cfg = {
        "secrets_policy": secrets_cfg
        if secrets_cfg is not None
        else {"allowed": ["tests/fixtures/**", ".env.example"]}
    }
    (root / "devkit.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    return root


class TestSecretsPolicyFilenamesAndRegexes(unittest.TestCase):
    """Blocked filenames, allowed exemptions, regex detections, and zero leakage."""

    def test_blocked_vs_allowed_filenames(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(Path(tmp).resolve())
            cfg = secrets_policy.load_secrets_config(repo)

            for blocked in (
                ".env",
                ".env.local",
                "config/.env.production",
                "certs/server.pem",
                "keys/app.key",
                "certs/client.p12",
                "creds/gcp_service_account.json",
                "ssh/id_rsa",
                "ssh/id_ed25519",
            ):
                finding = secrets_policy.check_filename(blocked, cfg)
                self.assertIsNotNone(finding, f"Expected {blocked} to be blocked")

            for allowed in (
                ".env.example",
                ".env.sample",
                "tests/fixtures/.env",
                "tests/fixtures/fake_service_account.json",
                "src/app.py",
            ):
                finding = secrets_policy.check_filename(allowed, cfg)
                self.assertIsNone(finding, f"Expected {allowed} to be allowed, got {finding}")

    def test_regex_detections_and_no_secret_leakage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(Path(tmp).resolve())
            cfg = secrets_policy.load_secrets_config(repo)
            tokens = _fake_secrets()

            for rule_name, token in tokens.items():
                payload = f"LINE1=ok\nSECRET={token}\n".encode("utf-8")
                findings = secrets_policy.scan_bytes("src/config.py", payload, cfg)
                self.assertTrue(
                    any(f"src/config.py:2: {rule_name}" == f for f in findings),
                    f"Expected rule {rule_name} on line 2, got {findings}",
                )
                # CRITICAL: matched secret value MUST NOT appear in findings
                for f in findings:
                    self.assertNotIn(token, f)

            # Service-account JSON detection
            sa_text, pk_marker = _fake_service_account_json()
            sa_findings = secrets_policy.scan_bytes("creds/sa.json", sa_text.encode("utf-8"), cfg)
            self.assertTrue(
                any("service_account_json" in f for f in sa_findings),
                f"Expected service_account_json finding, got {sa_findings}",
            )
            for f in sa_findings:
                self.assertNotIn(pk_marker, f)

            # Allowed fixture path skips content scanning too
            fixture_payload = f"KEY={tokens['google_api_key']}\n".encode("utf-8")
            self.assertEqual(
                secrets_policy.scan_bytes("tests/fixtures/mock.txt", fixture_payload, cfg),
                [],
            )

    def test_extra_patterns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(
                Path(tmp).resolve(),
                {"extra_patterns": [{"name": "custom_token", "pattern": r"MYCORP_[0-9]{8}"}]},
            )
            cfg = secrets_policy.load_secrets_config(repo)
            tok = "MYCORP_" + "98765432"
            findings = secrets_policy.scan_bytes("src/x.py", f"t = '{tok}'\n".encode("utf-8"), cfg)
            self.assertEqual(findings, ["src/x.py:1: custom_token"])
            self.assertNotIn(tok, findings[0])


class TestSecretsPolicyGitModesAndZeroLeakCLI(unittest.TestCase):
    """--staged, --would-add, and CLI verification that secrets never appear in stdout/stderr."""

    def test_staged_and_would_add_modes_never_leak_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_repo(Path(tmp).resolve())
            tokens = _fake_secrets()
            secret_val = tokens["github_pat"]
            aws_val = tokens["aws_access_key_id"]

            # Clean initial commit
            (repo / ".env.example").write_text("API_KEY=replace-me\n", encoding="utf-8")
            (repo / "src").mkdir()
            (repo / "src" / "clean.py").write_text("x = 1\n", encoding="utf-8")
            _git(repo, "add", "-A")
            _git(repo, "commit", "-m", "chore: initial clean commit")

            self.assertEqual(_run_secrets_cli(repo).returncode, 0)

            # Untracked file with secret -> --would-add catches it without leaking value
            (repo / "src" / "leak.py").write_text(f"TOKEN = '{secret_val}'\n", encoding="utf-8")
            proc_wa = _run_secrets_cli(repo, "--would-add", "--", "src/leak.py")
            self.assertEqual(proc_wa.returncode, 1)
            self.assertIn("src/leak.py:1: github_pat", proc_wa.stdout)
            self.assertNotIn(secret_val, proc_wa.stdout)
            self.assertNotIn(secret_val, proc_wa.stderr)

            # Stage a file with AWS key, then remove the secret from the working tree:
            # --staged MUST still scan the staged blob and catch it without leaking!
            (repo / "src" / "staged_leak.py").write_text(f"AWS = '{aws_val}'\n", encoding="utf-8")
            _git(repo, "add", "src/staged_leak.py")
            (repo / "src" / "staged_leak.py").write_text("AWS = ''\n", encoding="utf-8")

            proc_st = _run_secrets_cli(repo, "--staged")
            self.assertEqual(proc_st.returncode, 1)
            self.assertIn("src/staged_leak.py:1: aws_access_key_id", proc_st.stdout)
            self.assertNotIn(aws_val, proc_st.stdout)
            self.assertNotIn(aws_val, proc_st.stderr)

            # Blocked filename in --would-add
            (repo / ".env.local").write_text("FOO=bar\n", encoding="utf-8")
            proc_env = _run_secrets_cli(repo, "--would-add", "--", ".env.local")
            self.assertEqual(proc_env.returncode, 1)
            self.assertIn(".env.local: blocked secret filename", proc_env.stdout)


if __name__ == "__main__":
    unittest.main()
