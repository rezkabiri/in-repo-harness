"""Repository-wide policy tests (kept on install)."""

from __future__ import annotations

import json
import shlex
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from devkit import data_policy, secrets_policy, semver  # noqa: E402


def _extract_checks_from_command(command: str) -> list[str]:
    """Extract check names passed to ``devkit/hooks.py`` from a shell command."""
    tokens = shlex.split(command)
    for idx, tok in enumerate(tokens):
        norm = tok.replace("\\", "/")
        if norm.endswith("devkit/hooks.py") or norm.endswith("/hooks.py") or norm == "hooks.py":
            return tokens[idx + 1 :]
    return []


def _collect_claude_checks(settings_path: Path) -> set[str]:
    data = json.loads(settings_path.read_text(encoding="utf-8"))
    checks: set[str] = set()
    for entry in data.get("hooks", {}).get("PreToolUse", []):
        for hook in entry.get("hooks", []):
            cmd = hook.get("command", "")
            checks.update(_extract_checks_from_command(cmd))
    return checks


def _collect_antigravity_checks(hooks_path: Path) -> set[str]:
    data = json.loads(hooks_path.read_text(encoding="utf-8"))
    checks: set[str] = set()
    for group in data.values():
        if not isinstance(group, dict):
            continue
        for entry in group.get("PreToolUse", []):
            for hook in entry.get("hooks", []):
                cmd = hook.get("command", "")
                checks.update(_extract_checks_from_command(cmd))
    return checks


def _tree_bytes(root_dir: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    if not root_dir.exists():
        return files
    for path in sorted(root_dir.rglob("*")):
        if path.is_file():
            rel = path.relative_to(root_dir).as_posix()
            files[rel] = path.read_bytes()
    return files


class TestRepoPolicies(unittest.TestCase):
    """Repository-wide governance and guardrail invariants."""

    def test_all_declared_components_and_groups_have_versions(self) -> None:
        rows = semver.get_status(root=REPO_ROOT)
        unmapped = [
            f"{r['name']} ({r['hash']}, {r['map']})"
            for r in rows
            if r["version"] is None
        ]
        self.assertEqual(
            unmapped,
            [],
            f"Unmapped component(s)/group(s): {', '.join(unmapped)}. "
            "Run the version-components skill to record versions.",
        )

    def test_all_version_maps_are_well_formed(self) -> None:
        problems = semver.validate_all(root=REPO_ROOT)
        self.assertEqual(
            problems,
            [],
            "Malformed VERSIONS.json entries:\n" + "\n".join(problems),
        )

    def test_no_versions_json_in_hashed_component_files(self) -> None:
        cfg = semver.load_semver_config(root=REPO_ROOT)
        for name in cfg["components"]:
            files = semver.component_files(name, _cfg=cfg)
            bad = [f for f in files if Path(f).name == "VERSIONS.json"]
            self.assertEqual(
                bad,
                [],
                f"Component '{name}' hashes VERSIONS.json file(s): {bad}",
            )

    def test_no_tracked_file_breaks_data_policy(self) -> None:
        violations = data_policy.check_tracked(root=REPO_ROOT)
        self.assertEqual(
            violations,
            [],
            "Tracked file(s) break data_policy:\n"
            + "\n".join(f"  {p}: {why}" for p, why in violations),
        )

    def test_grandfathered_data_paths_are_still_tracked(self) -> None:
        grandfathered = data_policy.load_grandfathered(root=REPO_ROOT)
        if not grandfathered:
            return
        tracked = set(data_policy.tracked_paths(root=REPO_ROOT))
        stale_entries = sorted(grandfathered - tracked)
        self.assertEqual(
            stale_entries,
            [],
            "Grandfathered paths no longer tracked (remove from data_grandfathered.txt): "
            + ", ".join(stale_entries),
        )

    def test_no_tracked_file_breaks_secrets_policy(self) -> None:
        findings = secrets_policy.check_tracked(root=REPO_ROOT)
        self.assertEqual(
            findings,
            [],
            "Tracked file(s) break secrets_policy:\n" + "\n".join(findings),
        )

    def test_skill_trees_are_byte_identical(self) -> None:
        claude_dir = REPO_ROOT / ".claude" / "skills"
        agents_dir = REPO_ROOT / ".agents" / "skills"
        claude_files = _tree_bytes(claude_dir)
        agents_files = _tree_bytes(agents_dir)
        self.assertTrue(claude_files, ".claude/skills/ must not be empty")
        self.assertEqual(
            sorted(claude_files.keys()),
            sorted(agents_files.keys()),
            "Skill file sets differ between .claude/skills/ and .agents/skills/",
        )
        for rel in sorted(claude_files):
            self.assertEqual(
                claude_files[rel],
                agents_files[rel],
                f"Skill file differs between .claude/skills/{rel} and .agents/skills/{rel}",
            )

    def test_hook_wiring_parity_between_harnesses(self) -> None:
        expected = {"protected", "secrets", "data", "versions"}
        claude_checks = _collect_claude_checks(REPO_ROOT / ".claude" / "settings.json")
        antigravity_checks = _collect_antigravity_checks(REPO_ROOT / ".agents" / "hooks.json")
        self.assertEqual(claude_checks, expected, f"Claude hooks mismatch: {claude_checks}")
        self.assertEqual(
            antigravity_checks, expected, f"Antigravity hooks mismatch: {antigravity_checks}"
        )
        self.assertEqual(claude_checks, antigravity_checks)


if __name__ == "__main__":
    unittest.main()
