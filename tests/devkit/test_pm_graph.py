"""Unit and CLI tests for devkit/pm_graph.py."""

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

from devkit import pm_graph  # noqa: E402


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


def _init_scratch_repo(root: Path, config: dict[str, Any] | None = None) -> Path:
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.name", "Test Author")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "commit.gpgsign", "false")

    cfg = config if config is not None else {
        "pm": {
            "stage": 3,
            "enabled": ["meeting_notes", "open_questions", "requirements", "edge_cases", "graph"],
            "docs_dir": "docs",
            "graph_path": "pm/graph.json",
            "eval_log": "evals/EVAL_LOG.jsonl",
        }
    }
    (root / "devkit.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    (root / "docs").mkdir(parents=True, exist_ok=True)
    return root


def _run_cli(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["DEVKIT_ROOT"] = str(repo)
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{REPO_ROOT}{os.pathsep}{existing_pp}" if existing_pp else str(REPO_ROOT)
    return subprocess.run(
        [sys.executable, "-m", "devkit.pm_graph", *args],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
    )


def _write_doc(repo: Path, filename: str, content: str) -> Path:
    path = repo / "docs" / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


class TestPMGraph(unittest.TestCase):
    """Tests for structured Markdown parsing, graph validation, blast-radius, and audit."""

    def test_parses_all_node_types_and_ignores_fenced_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp))

            _write_doc(
                repo,
                "REQUIREMENTS.md",
                """# Requirements

```markdown
## REQ-999: Fake Requirement Inside Backtick Fence
- **Status:** Active
- **Depends-On:** REQ-001
```

~~~text
## EC-999: Fake Edge Case Inside Tilde Fence
- **Status:** Active
~~~

## REQ-001: Support invoice parsing
- **Status:** Active
- **Components:** COMP:extractor
- **Decided-By:** ADR-001
- **Verified-By:** tests/test_extractor.py::test_parse

### EC-001: Inline Stage 2 empty invoice
- **Status:** Active
- **Excepts:** REQ-001
- **Components:** COMP:extractor
- **Verified-By:** UNVERIFIED
""",
            )
            _write_doc(
                repo,
                "EDGE_CASES.md",
                """# Edge Cases

## EC-002: Multi-currency invoice
- **Status:** Active
- **Excepts:** REQ-001
- **Components:** COMP:extractor
- **Verified-By:** EVAL:currency-v1
""",
            )
            _write_doc(
                repo,
                "ADR.md",
                """# Architecture Decision Records

## ADR-001: Use deterministic parser
- **Type:** Architecture
- **Date:** 2026-01-10
- **Status:** Accepted

## ADR 002: Store manifests in JSON
- **Type:** Data
- **Date:** 2026-01-11
- **Status:** Accepted
- **Supersedes:** ADR-001
""",
            )
            _write_doc(
                repo,
                "OPEN_QUESTIONS.md",
                """# Open Questions

## OQ-001: Should credit notes use negative totals?
- **Status:** Open
- **Owner:** Finance
""",
            )

            graph, problems = pm_graph.compile_graph(repo)
            self.assertEqual(problems, [])

            nodes = graph["nodes"]
            self.assertEqual(
                sorted(nodes.keys()),
                ["ADR-001", "ADR-002", "EC-001", "EC-002", "OQ-001", "REQ-001"],
            )
            self.assertNotIn("REQ-999", nodes)
            self.assertNotIn("EC-999", nodes)

            self.assertEqual(nodes["REQ-001"]["type"], "REQ")
            self.assertEqual(nodes["REQ-001"]["status"], "Active")
            self.assertEqual(nodes["REQ-001"]["components"], ["COMP:extractor"])
            self.assertEqual(nodes["EC-001"]["file"], "docs/REQUIREMENTS.md")
            self.assertEqual(nodes["EC-002"]["file"], "docs/EDGE_CASES.md")
            self.assertEqual(nodes["ADR-001"]["adr_type"], "Architecture")
            self.assertEqual(nodes["ADR-002"]["adr_type"], "Data")
            self.assertEqual(nodes["OQ-001"]["owner"], "Finance")

            edges = {(e["from"], e["type"], e["to"]) for e in graph["edges"]}
            self.assertIn(("REQ-001", "decided_by", "ADR-001"), edges)
            self.assertIn(("EC-001", "excepts", "REQ-001"), edges)
            self.assertIn(("EC-002", "excepts", "REQ-001"), edges)
            self.assertIn(("ADR-002", "supersedes", "ADR-001"), edges)

    def test_build_is_deterministic_and_check_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp))
            _write_doc(
                repo,
                "REQUIREMENTS.md",
                """## REQ-002: Second requirement
- **Status:** Active
- **Depends-On:** REQ-001

## REQ-001: First requirement
- **Status:** Implemented
""",
            )

            proc1 = _run_cli(repo, "build")
            self.assertEqual(proc1.returncode, 0, proc1.stderr)
            graph_file = repo / "pm" / "graph.json"
            self.assertTrue(graph_file.is_file())
            first_bytes = graph_file.read_bytes()

            proc2 = _run_cli(repo, "build")
            self.assertEqual(proc2.returncode, 0, proc2.stderr)
            self.assertEqual(first_bytes, graph_file.read_bytes())

            chk = _run_cli(repo, "check")
            self.assertEqual(chk.returncode, 0, chk.stderr)
            self.assertIn("passed", chk.stdout)

    def test_check_fails_on_malformed_metadata_and_invalid_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp))
            _write_doc(
                repo,
                "REQUIREMENTS.md",
                """## REQ-001: Bad metadata
- **Status:** BogusStatus
- **BrokenLine without colon
""",
            )
            ok, problems = pm_graph.check_graph(repo, check_freshness=False)
            self.assertFalse(ok)
            joined = "\n".join(problems)
            self.assertIn("invalid Status", joined)
            self.assertIn("malformed metadata", joined)

    def test_check_fails_on_duplicate_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp))
            _write_doc(
                repo,
                "REQUIREMENTS.md",
                """## REQ-001: First
- **Status:** Active

## REQ-001: Duplicate
- **Status:** Active
""",
            )
            ok, problems = pm_graph.check_graph(repo, check_freshness=False)
            self.assertFalse(ok)
            self.assertTrue(any("duplicate node ID REQ-001" in p for p in problems))

    def test_check_fails_on_dangling_edge_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp))
            _write_doc(
                repo,
                "REQUIREMENTS.md",
                """## REQ-001: Dangling ref
- **Status:** Active
- **Depends-On:** REQ-404
""",
            )
            ok, problems = pm_graph.check_graph(repo, check_freshness=False)
            self.assertFalse(ok)
            self.assertTrue(any("non-existent ID 'REQ-404'" in p for p in problems))

    def test_check_fails_on_undeclared_component_when_semver_configured(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = {
                "pm": {"stage": 3, "docs_dir": "docs", "graph_path": "pm/graph.json"},
                "semver": {
                    "base_ref": "main",
                    "components": {
                        "parser": {"paths": ["src/parser"], "map": "src/parser"},
                    },
                    "groups": {},
                },
            }
            repo = _init_scratch_repo(Path(tmp), config=cfg)
            (repo / "src" / "parser").mkdir(parents=True)
            (repo / "src" / "parser" / "main.py").write_text("x = 1\n", encoding="utf-8")

            _write_doc(
                repo,
                "REQUIREMENTS.md",
                """## REQ-001: Uses undeclared component
- **Status:** Active
- **Components:** COMP:parser, COMP:ghost
""",
            )
            ok, problems = pm_graph.check_graph(repo, check_freshness=False)
            self.assertFalse(ok)
            self.assertTrue(any("undeclared component 'COMP:ghost'" in p for p in problems))
            self.assertFalse(any("COMP:parser" in p and "undeclared" in p for p in problems))

    def test_check_fails_on_depends_on_cycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp))
            _write_doc(
                repo,
                "REQUIREMENTS.md",
                """## REQ-001: A
- **Status:** Active
- **Depends-On:** REQ-002

## REQ-002: B
- **Status:** Active
- **Depends-On:** REQ-001
""",
            )
            ok, problems = pm_graph.check_graph(repo, check_freshness=False)
            self.assertFalse(ok)
            self.assertTrue(any("Cycle detected in depends_on" in p for p in problems))

    def test_check_fails_on_missing_and_stale_graph_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp))
            _write_doc(
                repo,
                "REQUIREMENTS.md",
                """## REQ-001: Initial
- **Status:** Active
""",
            )
            # Missing graph.json
            ok_missing, probs_missing = pm_graph.check_graph(repo, check_freshness=True)
            self.assertFalse(ok_missing)
            self.assertTrue(any("is missing" in p for p in probs_missing))

            # Build fresh graph.json
            pm_graph.build_graph(repo)
            ok_fresh, probs_fresh = pm_graph.check_graph(repo, check_freshness=True)
            self.assertTrue(ok_fresh, probs_fresh)

            # Mutate Markdown -> stale graph.json
            _write_doc(
                repo,
                "REQUIREMENTS.md",
                """## REQ-001: Updated title
- **Status:** Active
""",
            )
            ok_stale, probs_stale = pm_graph.check_graph(repo, check_freshness=True)
            self.assertFalse(ok_stale)
            self.assertTrue(any("is stale" in p for p in probs_stale))

    def test_check_fails_when_active_or_implemented_points_to_superseded_or_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp))
            _write_doc(
                repo,
                "ADR.md",
                """## ADR-001: Old architecture
- **Type:** Architecture
- **Status:** Superseded by ADR-002

## ADR-002: New architecture
- **Type:** Architecture
- **Status:** Accepted
""",
            )
            _write_doc(
                repo,
                "REQUIREMENTS.md",
                """## REQ-001: Dropped parent
- **Status:** Dropped

## REQ-002: Active child pointing to Superseded ADR and Dropped parent
- **Status:** Active
- **Depends-On:** REQ-001
- **Decided-By:** ADR-001
""",
            )
            ok, problems = pm_graph.check_graph(repo, check_freshness=False)
            self.assertFalse(ok)
            joined = "\n".join(problems)
            self.assertIn("ADR-001 which is Superseded", joined)
            self.assertIn("REQ-001 which is Dropped", joined)

    def test_check_fails_when_implemented_req_has_open_oq_or_unresolved_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp))
            _write_doc(
                repo,
                "OPEN_QUESTIONS.md",
                """## OQ-001: Unresolved question
- **Status:** Open
""",
            )
            _write_doc(
                repo,
                "REQUIREMENTS.md",
                """## REQ-001: Conflicting active req
- **Status:** Active

## REQ-002: Implemented prematurely
- **Status:** Implemented
- **Depends-On:** OQ-001
- **Conflicts-With:** REQ-001
""",
            )
            ok, problems = pm_graph.check_graph(repo, check_freshness=False)
            self.assertFalse(ok)
            joined = "\n".join(problems)
            self.assertIn("still depends on Open OQ-001", joined)
            self.assertIn("unresolved conflicts_with REQ-001", joined)

    def test_blast_radius_cli_text_and_json_and_unknown_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp))
            _write_doc(
                repo,
                "ADR.md",
                """## ADR-001: Core storage format
- **Type:** Architecture
- **Status:** Accepted
""",
            )
            _write_doc(
                repo,
                "REQUIREMENTS.md",
                """## REQ-001: Base ingestion
- **Status:** Active
- **Decided-By:** ADR-001
- **Components:** COMP:ingest

## REQ-002: Downstream export
- **Status:** Active
- **Depends-On:** REQ-001
- **Components:** COMP:export

## REQ-003: Refined export format
- **Status:** Active
- **Refines:** REQ-002
- **Components:** COMP:formatter
""",
            )
            _write_doc(
                repo,
                "EDGE_CASES.md",
                """## EC-001: Empty payload handling
- **Status:** Active
- **Excepts:** REQ-001
- **Components:** COMP:validator
""",
            )

            # JSON output
            proc_json = _run_cli(repo, "blast-radius", "ADR-001", "--json")
            self.assertEqual(proc_json.returncode, 0, proc_json.stderr)
            data = json.loads(proc_json.stdout)
            self.assertEqual(data["target"]["id"], "ADR-001")
            affected_reqs = {item["id"] for item in data["affected"]["REQ"]}
            affected_ecs = {item["id"] for item in data["affected"]["EC"]}
            self.assertEqual(affected_reqs, {"REQ-001", "REQ-002", "REQ-003"})
            self.assertEqual(affected_ecs, {"EC-001"})
            self.assertEqual(
                data["components"],
                ["COMP:export", "COMP:formatter", "COMP:ingest", "COMP:validator"],
            )

            # Human-readable text output
            proc_txt = _run_cli(repo, "blast-radius", "ADR-001")
            self.assertEqual(proc_txt.returncode, 0, proc_txt.stderr)
            self.assertIn("Target: ADR-001", proc_txt.stdout)
            self.assertIn("REQ-003", proc_txt.stdout)
            self.assertIn("EC-001", proc_txt.stdout)
            self.assertIn("COMP:validator", proc_txt.stdout)

            # Unknown ID exits 1
            proc_unknown = _run_cli(repo, "blast-radius", "REQ-999")
            self.assertEqual(proc_unknown.returncode, 1)
            self.assertIn("Unknown node ID", proc_unknown.stderr)

    def test_audit_verified_by_paths_and_unverified_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = _init_scratch_repo(Path(tmp))
            (repo / "tests").mkdir(parents=True)
            (repo / "tests" / "test_ok.py").write_text("def test_pass(): pass\n", encoding="utf-8")

            # Valid file path with ::test_name suffix, EVAL:<id>, and UNVERIFIED edge case -> passes with warning
            _write_doc(
                repo,
                "REQUIREMENTS.md",
                """## REQ-001: Verified requirement
- **Status:** Implemented
- **Verified-By:** tests/test_ok.py::test_pass, EVAL:run-001
""",
            )
            _write_doc(
                repo,
                "EDGE_CASES.md",
                """## EC-001: Unverified edge case
- **Status:** Active
- **Excepts:** REQ-001
- **Verified-By:** UNVERIFIED
""",
            )
            pm_graph.build_graph(repo)

            proc_ok = _run_cli(repo, "audit")
            self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)
            self.assertIn("EC-001", proc_ok.stderr)
            self.assertIn("UNVERIFIED", proc_ok.stderr)
            self.assertIn("1 warning(s)", proc_ok.stdout)

            # Broken file path -> fails with exit 1
            _write_doc(
                repo,
                "REQUIREMENTS.md",
                """## REQ-001: Broken test anchor
- **Status:** Implemented
- **Verified-By:** tests/does_not_exist.py::test_missing
""",
            )
            pm_graph.build_graph(repo)

            proc_fail = _run_cli(repo, "audit")
            self.assertEqual(proc_fail.returncode, 1)
            self.assertIn("Verified-By path does not exist: tests/does_not_exist.py", proc_fail.stderr)


if __name__ == "__main__":
    unittest.main()
