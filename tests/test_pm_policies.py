"""Repository-wide PM/TPM policy and skill parity tests (kept on install)."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from devkit import eval_log, pm_graph  # noqa: E402

_KEY_LINE_RE = re.compile(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$")


def _parse_yaml_frontmatter(text: str) -> dict[str, str] | None:
    """Minimal stdlib YAML frontmatter parser supporting inline and block scalars."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None

    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return None

    fields: dict[str, str] = {}
    i = 1
    while i < end_idx:
        line = lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue
        match = _KEY_LINE_RE.match(line)
        if not match:
            return None
        key = match.group(1).strip()
        raw_val = match.group(2).strip()

        if raw_val in (">", ">-", ">+", "|", "|-", "|+"):
            block_lines: list[str] = []
            i += 1
            while i < end_idx:
                next_line = lines[i]
                if not next_line.strip():
                    block_lines.append("")
                    i += 1
                    continue
                if next_line.startswith((" ", "\t")):
                    block_lines.append(next_line.strip())
                    i += 1
                    continue
                break
            joiner = " " if raw_val.startswith(">") else "\n"
            fields[key] = joiner.join(part for part in block_lines if part).strip()
            continue

        # Handle quoted or unquoted scalar, plus indented continuation lines.
        if (
            len(raw_val) >= 2
            and raw_val[0] == raw_val[-1]
            and raw_val[0] in ("'", '"')
        ):
            val = raw_val[1:-1]
        else:
            val = raw_val

        cont_lines: list[str] = [val] if val else []
        i += 1
        while i < end_idx:
            next_line = lines[i]
            if next_line.startswith((" ", "\t")) and next_line.strip():
                cont_lines.append(next_line.strip())
                i += 1
            else:
                break
        fields[key] = " ".join(cont_lines).strip()

    return fields


def _tree_bytes(root_dir: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    if not root_dir.exists():
        return files
    for path in sorted(root_dir.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts and path.name != ".DS_Store":
            rel = path.relative_to(root_dir).as_posix()
            files[rel] = path.read_bytes()
    return files


class TestPMPolicies(unittest.TestCase):
    """Repository-wide PM/TPM graph, eval ledger, and skill invariants."""

    def test_pm_graph_policy(self) -> None:
        cfg = pm_graph.load_pm_config(root=REPO_ROOT)
        if not cfg["configured"]:
            return

        graph_file = REPO_ROOT / cfg["graph_path"]
        if cfg["stage"] >= 3 or graph_file.is_file():
            ok, problems = pm_graph.check_graph(root=REPO_ROOT)
            self.assertTrue(
                ok,
                "pm_graph check failed:\n" + "\n".join(problems),
            )
        else:
            _, problems = pm_graph.compile_graph(root=REPO_ROOT)
            self.assertEqual(
                problems,
                [],
                "pm_graph.compile_graph() reported syntax/duplicate-ID errors:\n"
                + "\n".join(problems),
            )

    def test_eval_log_policy(self) -> None:
        cfg = pm_graph.load_pm_config(root=REPO_ROOT)
        if not cfg["configured"]:
            return

        ok, problems = eval_log.check_log(root=REPO_ROOT)
        self.assertTrue(
            ok,
            "eval_log check failed:\n" + "\n".join(problems),
        )

    def test_skills_frontmatter_and_parity(self) -> None:
        agents_dir = REPO_ROOT / ".agents" / "skills"
        claude_dir = REPO_ROOT / ".claude" / "skills"

        skill_roots = [d for d in (agents_dir, claude_dir) if d.is_dir()]
        self.assertTrue(
            skill_roots,
            "Expected at least one skills directory (.agents/skills/ or .claude/skills/).",
        )

        for skills_root in skill_roots:
            skill_dirs = sorted(p for p in skills_root.iterdir() if p.is_dir())
            self.assertTrue(skill_dirs, f"{skills_root} must contain at least one skill directory.")
            for skill_dir in skill_dirs:
                skill_md = skill_dir / "SKILL.md"
                self.assertTrue(
                    skill_md.is_file(),
                    f"Missing SKILL.md in {skill_dir.relative_to(REPO_ROOT)}",
                )
                text = skill_md.read_text(encoding="utf-8")
                frontmatter = _parse_yaml_frontmatter(text)
                self.assertIsNotNone(
                    frontmatter,
                    f"Invalid or missing YAML frontmatter in {skill_md.relative_to(REPO_ROOT)}",
                )
                assert frontmatter is not None
                self.assertEqual(
                    frontmatter.get("name"),
                    skill_dir.name,
                    f"Frontmatter 'name' must match folder name in {skill_md.relative_to(REPO_ROOT)}",
                )
                desc = frontmatter.get("description", "")
                self.assertTrue(
                    bool(desc and desc.strip()),
                    f"Frontmatter 'description' must be non-empty in {skill_md.relative_to(REPO_ROOT)}",
                )

        if agents_dir.is_dir() and claude_dir.is_dir():
            agents_files = _tree_bytes(agents_dir)
            claude_files = _tree_bytes(claude_dir)
            self.assertEqual(
                sorted(agents_files.keys()),
                sorted(claude_files.keys()),
                "Skill file sets differ between .agents/skills/ and .claude/skills/",
            )
            for rel in sorted(agents_files):
                self.assertEqual(
                    agents_files[rel],
                    claude_files[rel],
                    f"Skill file differs between .agents/skills/{rel} and .claude/skills/{rel}",
                )


if __name__ == "__main__":
    unittest.main()
