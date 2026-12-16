"""Structured Markdown -> deterministic dependency graph compiler and validator."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

from devkit.config import get_root, load_config

SOURCE_FILES = (
    "REQUIREMENTS.md",
    "EDGE_CASES.md",
    "ADR.md",
    "OPEN_QUESTIONS.md",
)

ALLOWED_STATUSES: dict[str, frozenset[str]] = {
    "REQ": frozenset({"Proposed", "Active", "Blocked", "Implemented", "Superseded", "Dropped"}),
    "EC": frozenset({"Active", "Absorbed", "Retired"}),
    "ADR": frozenset({"Proposed", "Accepted", "Superseded"}),
    "OQ": frozenset({"Open", "Resolved", "Dropped"}),
}

ALLOWED_ADR_TYPES = frozenset({"Architecture", "Data"})

EDGE_KEY_MAP: dict[str, str] = {
    "depends-on": "depends_on",
    "excepts": "excepts",
    "refines": "refines",
    "decided-by": "decided_by",
    "supersedes": "supersedes",
    "conflicts-with": "conflicts_with",
}

SINGLE_VALUE_KEYS = frozenset({"status", "type", "date", "scope", "owner"})
LIST_VALUE_KEYS = frozenset({"components", "source", "verified-by", *EDGE_KEY_MAP.keys()})
KNOWN_KEYS = SINGLE_VALUE_KEYS | LIST_VALUE_KEYS

BLAST_RADIUS_EDGE_TYPES = frozenset({"depends_on", "excepts", "refines", "decided_by"})
PARENT_EDGE_TYPES = frozenset({"depends_on", "excepts", "refines", "decided_by"})
INACTIVE_TARGET_STATUSES = frozenset({"Superseded", "Dropped"})
RESOLVED_CONFLICT_STATUSES = frozenset({"Superseded", "Dropped", "Retired", "Resolved"})

# Match ## REQ-001: Title, ## ADR-001: Title, ## ADR 001: Title
_H2_NODE_RE = re.compile(r"^##\s+(REQ|EC|ADR|OQ)[-\s]+(\d+)\s*:\s*(.+?)\s*$")
# Match inline Stage 2 ### EC-001: Title (optionally indented)
_H3_EC_RE = re.compile(r"^\s*###\s+(EC)-(\d+)\s*:\s*(.+?)\s*$")
# Match fenced code block delimiters (``` or ~~~)
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
# Match bold-key metadata lines: "- **Key:** value", "* **Key:** value", "**Key:** value", "**Key**: value"
_META_RE = re.compile(r"^\s*(?:[-*]\s+)?\*\*([A-Za-z][A-Za-z0-9_-]*)(?::\*\*|\*\*:)\s*(.*)$")
# Detect likely malformed bold metadata attempts inside a metadata block
_META_ATTEMPT_RE = re.compile(r"^\s*(?:[-*]\s+)?\*\*")
# Match canonical or space-separated node IDs
_NODE_ID_RE = re.compile(r"^(REQ|EC|ADR|OQ)[-\s]+(\d+)$")
# Match "Superseded by ADR-002" (or "Superseded by REQ-005")
_SUPERSEDED_BY_RE = re.compile(r"^Superseded\s+by\s+(REQ|EC|ADR|OQ)[-\s]+(\d+)$")
# Match COMP:<name>
_COMP_RE = re.compile(r"^COMP:([A-Za-z0-9_.-]+)$")


class PMGraphError(Exception):
    """Domain error for PM graph operations (printed cleanly without traceback)."""


# ---------------------------------------------------------------------------
# Configuration & I/O helpers
# ---------------------------------------------------------------------------


def load_pm_config(root: Path | None = None) -> dict[str, Any]:
    """Load and resolve the ``pm`` section of ``devkit.json`` with defaults."""
    repo_root = (root if root is not None else get_root()).resolve()
    cfg = load_config(repo_root)
    sec = cfg.get("pm")
    configured = isinstance(sec, dict)
    pm = sec if configured else {}

    return {
        "root": repo_root,
        "configured": configured,
        "stage": pm.get("stage", 1),
        "enabled": list(pm.get("enabled") or []),
        "docs_dir": str(pm.get("docs_dir") or "docs"),
        "graph_path": str(pm.get("graph_path") or "pm/graph.json"),
        "eval_log": str(pm.get("eval_log") or "evals/EVAL_LOG.jsonl"),
        "eval_kpis": list(pm.get("eval_kpis") or []),
        "context_path": str(pm.get("context_path") or "docs/PM_CONTEXT.md"),
    }


def _rel_posix(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def serialize_graph(graph: dict[str, Any]) -> str:
    """Serialize a graph dict deterministically (2-space indent, sorted keys, trailing newline)."""
    return json.dumps(graph, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def write_graph_atomic(path: Path, graph: dict[str, Any]) -> None:
    """Atomically write ``graph`` to ``path`` as UTF-8 JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = serialize_graph(graph)
    fd, tmp_name = tempfile.mkstemp(prefix=".graph.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _normalize_node_id(raw: str) -> str | None:
    m = _NODE_ID_RE.match(raw.strip())
    if not m:
        return None
    return f"{m.group(1)}-{m.group(2)}"


def _split_csv(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


# ---------------------------------------------------------------------------
# Markdown parsing & graph compilation
# ---------------------------------------------------------------------------


def _parse_markdown_file(
    path: Path,
    repo_root: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, str]], list[str]]:
    """Parse one structured Markdown file into raw node dicts, edges, and parse problems."""
    rel = _rel_posix(path, repo_root)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        return [], [], [f"{rel}: unable to read file: {exc}"]

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, str]] = []
    problems: list[str] = []

    in_fence = False
    fence_char = ""
    fence_len = 0

    i = 0
    total = len(lines)
    while i < total:
        line = lines[i]
        fm = _FENCE_RE.match(line)
        if fm:
            marker = fm.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len and line.strip() == marker:
                in_fence = False
                fence_char = ""
                fence_len = 0
            i += 1
            continue

        if in_fence:
            i += 1
            continue

        hm = _H2_NODE_RE.match(line) or _H3_EC_RE.match(line)
        if not hm:
            i += 1
            continue

        node_type = hm.group(1)
        node_num = hm.group(2)
        node_id = f"{node_type}-{node_num}"
        title = hm.group(3).strip()
        heading_line = i + 1

        # Scan metadata block immediately following heading.
        meta: dict[str, list[tuple[int, str]]] = {}
        j = i + 1
        seen_meta = False

        while j < total:
            cur = lines[j]
            if _FENCE_RE.match(cur):
                break
            if cur.startswith("#"):
                break
            if not cur.strip():
                if seen_meta:
                    break
                # Allow a single blank line before metadata only if followed by a metadata line.
                k = j + 1
                while k < total and not lines[k].strip():
                    k += 1
                if k < total and (_META_RE.match(lines[k]) or _META_ATTEMPT_RE.match(lines[k])):
                    j = k
                    continue
                break

            mm = _META_RE.match(cur)
            if mm:
                seen_meta = True
                raw_key = mm.group(1).strip()
                key = raw_key.lower()
                val = mm.group(2).strip()
                if not val:
                    problems.append(f"{rel}:{j + 1}: {node_id}: empty value for metadata key '{raw_key}'")
                else:
                    if key in SINGLE_VALUE_KEYS and key in meta:
                        problems.append(f"{rel}:{j + 1}: {node_id}: duplicate metadata key '{raw_key}'")
                    else:
                        meta.setdefault(key, []).append((j + 1, val))
                j += 1
                continue

            if _META_ATTEMPT_RE.match(cur):
                problems.append(
                    f"{rel}:{j + 1}: {node_id}: malformed metadata line (expected '- **Key:** value'): {cur.strip()}"
                )
                seen_meta = True
                j += 1
                continue

            break

        # Build node record and validate metadata.
        node: dict[str, Any] = {
            "id": node_id,
            "type": node_type,
            "title": title,
            "file": rel,
            "line": heading_line,
            "components": [],
            "verified_by": [],
        }

        # Status (required)
        status_entries = meta.get("status")
        if not status_entries:
            problems.append(f"{rel}:{heading_line}: {node_id}: missing required metadata key 'Status'")
            node["status"] = ""
        else:
            st_line, raw_status = status_entries[0]
            allowed = ALLOWED_STATUSES[node_type]
            if raw_status in allowed:
                node["status"] = raw_status
            elif node_type == "ADR" and _SUPERSEDED_BY_RE.match(raw_status):
                node["status"] = "Superseded"
                node["status_detail"] = raw_status
            elif node_type == "REQ" and _SUPERSEDED_BY_RE.match(raw_status):
                node["status"] = "Superseded"
                node["status_detail"] = raw_status
            else:
                problems.append(
                    f"{rel}:{st_line}: {node_id}: invalid Status {raw_status!r} for {node_type} "
                    f"(allowed: {', '.join(sorted(allowed))})"
                )
                node["status"] = raw_status

        # ADR Type (optional validation)
        if "type" in meta:
            t_line, adr_type = meta["type"][0]
            if node_type == "ADR" and adr_type not in ALLOWED_ADR_TYPES:
                problems.append(
                    f"{rel}:{t_line}: {node_id}: invalid ADR Type {adr_type!r} "
                    f"(allowed: {', '.join(sorted(ALLOWED_ADR_TYPES))})"
                )
            node["adr_type"] = adr_type

        if "date" in meta:
            node["date"] = meta["date"][0][1]

        if "scope" in meta:
            node["scope"] = meta["scope"][0][1]

        if "owner" in meta:
            node["owner"] = meta["owner"][0][1]

        if "source" in meta:
            sources: list[str] = []
            for _, val in meta["source"]:
                sources.extend(_split_csv(val))
            node["source"] = sorted(dict.fromkeys(sources))

        if "components" in meta:
            comps: set[str] = set()
            for c_line, val in meta["components"]:
                for item in _split_csv(val):
                    if not _COMP_RE.match(item):
                        problems.append(
                            f"{rel}:{c_line}: {node_id}: malformed component reference {item!r} "
                            "(expected 'COMP:<name>')"
                        )
                    else:
                        comps.add(item)
            node["components"] = sorted(comps)

        if "verified-by" in meta:
            v_items: list[str] = []
            for _, val in meta["verified-by"]:
                v_items.extend(_split_csv(val))
            node["verified_by"] = sorted(dict.fromkeys(v_items))

        # Typed edges
        for meta_key, edge_type in EDGE_KEY_MAP.items():
            if meta_key not in meta:
                continue
            for e_line, val in meta[meta_key]:
                for raw_target in _split_csv(val):
                    norm_target = _normalize_node_id(raw_target)
                    if norm_target is None:
                        problems.append(
                            f"{rel}:{e_line}: {node_id}: malformed target ID {raw_target!r} in '{meta_key}'"
                        )
                    else:
                        edges.append({"from": node_id, "to": norm_target, "type": edge_type})

        nodes.append(node)
        i = j

    return nodes, edges, problems


def compile_graph(root: Path | None = None) -> tuple[dict[str, Any], list[str]]:
    """Compile structured Markdown files in ``docs_dir`` into a deterministic graph.

    Returns ``(graph, parse_problems)``.
    """
    cfg = load_pm_config(root)
    repo_root: Path = cfg["root"]
    docs_dir = repo_root / cfg["docs_dir"]

    nodes_by_id: dict[str, dict[str, Any]] = {}
    edge_set: set[tuple[str, str, str]] = set()
    problems: list[str] = []

    for filename in SOURCE_FILES:
        fpath = docs_dir / filename
        if not fpath.is_file():
            continue
        file_nodes, file_edges, file_problems = _parse_markdown_file(fpath, repo_root)
        problems.extend(file_problems)

        for node in file_nodes:
            nid = node["id"]
            if nid in nodes_by_id:
                prev = nodes_by_id[nid]
                problems.append(
                    f"{node['file']}:{node['line']}: duplicate node ID {nid} "
                    f"(first defined at {prev['file']}:{prev['line']})"
                )
            else:
                nodes_by_id[nid] = node

        for edge in file_edges:
            edge_set.add((edge["from"], edge["type"], edge["to"]))

    sorted_nodes = {nid: nodes_by_id[nid] for nid in sorted(nodes_by_id)}
    sorted_edges = [
        {"from": src, "to": dst, "type": etype}
        for src, etype, dst in sorted(edge_set)
    ]
    graph = {"nodes": sorted_nodes, "edges": sorted_edges}
    return graph, problems


def build_graph(root: Path | None = None) -> dict[str, Any]:
    """Compile Markdown sources and write ``pm/graph.json`` atomically."""
    cfg = load_pm_config(root)
    repo_root: Path = cfg["root"]
    graph, problems = compile_graph(repo_root)
    if problems:
        raise PMGraphError("Cannot build graph due to parse errors:\n  " + "\n  ".join(problems))
    graph_path = repo_root / cfg["graph_path"]
    write_graph_atomic(graph_path, graph)
    return graph


# ---------------------------------------------------------------------------
# Validation, blast-radius, and audit
# ---------------------------------------------------------------------------


def _declared_semver_names(repo_root: Path) -> set[str] | None:
    """Return declared semver component+group names, or ``None`` if semver is not configured."""
    cfg = load_config(repo_root)
    sec = cfg.get("semver")
    if not isinstance(sec, dict):
        return None
    if not sec.get("components") and not sec.get("groups") and not sec.get("provider"):
        return None
    from devkit.semver import load_semver_config

    scfg = load_semver_config(repo_root)
    return set(scfg["components"].keys()) | set(scfg["groups"].keys())


def _find_depends_on_cycles(nodes: dict[str, dict[str, Any]], edges: list[dict[str, str]]) -> list[list[str]]:
    """Return any cycles in ``depends_on`` edges as lists of node IDs."""
    adj: dict[str, list[str]] = {nid: [] for nid in nodes}
    for edge in edges:
        if edge["type"] == "depends_on" and edge["from"] in adj and edge["to"] in nodes:
            adj[edge["from"]].append(edge["to"])

    WHITE, GRAY, BLACK = 0, 1, 2
    color: dict[str, int] = {nid: WHITE for nid in nodes}
    stack: list[str] = []
    cycles: list[list[str]] = []
    seen_cycles: set[tuple[str, ...]] = set()

    def dfs(u: str) -> None:
        color[u] = GRAY
        stack.append(u)
        for v in adj[u]:
            if color[v] == GRAY:
                idx = stack.index(v)
                cyc = stack[idx:] + [v]
                key = tuple(sorted(cyc[:-1]))
                if key not in seen_cycles:
                    seen_cycles.add(key)
                    cycles.append(cyc)
            elif color[v] == WHITE:
                dfs(v)
        stack.pop()
        color[u] = BLACK

    for nid in sorted(nodes):
        if color[nid] == WHITE:
            dfs(nid)
    return cycles


def check_graph(root: Path | None = None, *, check_freshness: bool = True) -> tuple[bool, list[str]]:
    """Validate Markdown sources, graph integrity, and ``pm/graph.json`` freshness."""
    cfg = load_pm_config(root)
    repo_root: Path = cfg["root"]
    graph, problems = compile_graph(repo_root)
    nodes: dict[str, dict[str, Any]] = graph["nodes"]
    edges: list[dict[str, str]] = graph["edges"]

    # 1. Dangling edge targets
    for edge in edges:
        if edge["to"] not in nodes:
            src_node = nodes.get(edge["from"], {})
            loc = f"{src_node.get('file', '?')}:{src_node.get('line', '?')}"
            problems.append(
                f"{loc}: {edge['from']}: edge '{edge['type']}' points to non-existent ID '{edge['to']}'"
            )

    # 2. Undeclared COMP:<name> (when semver is configured)
    declared_comps = _declared_semver_names(repo_root)
    if declared_comps is not None:
        for nid, node in nodes.items():
            for comp_ref in node.get("components") or []:
                comp_name = comp_ref.split(":", 1)[1]
                if comp_name not in declared_comps:
                    problems.append(
                        f"{node['file']}:{node['line']}: {nid}: undeclared component '{comp_ref}' "
                        f"(declared in devkit.json semver: {', '.join(sorted(declared_comps)) or '(none)'})"
                    )

    # 3. Cycles in depends_on
    for cyc in _find_depends_on_cycles(nodes, edges):
        problems.append(f"Cycle detected in depends_on: {' -> '.join(cyc)}")

    # 4. Active/Implemented REQ or EC pointing to Superseded/Dropped parent or ADR
    for edge in edges:
        if edge["type"] not in PARENT_EDGE_TYPES:
            continue
        src = nodes.get(edge["from"])
        dst = nodes.get(edge["to"])
        if not src or not dst:
            continue
        if src["type"] in ("REQ", "EC") and src["status"] in ("Active", "Implemented"):
            if dst["status"] in INACTIVE_TARGET_STATUSES:
                problems.append(
                    f"{src['file']}:{src['line']}: {src['id']} ({src['status']}) points via "
                    f"'{edge['type']}' to {dst['id']} which is {dst['status']}"
                )

    # 5. Implemented REQ with Open OQ in Depends-On or unresolved Conflicts-With
    for edge in edges:
        src = nodes.get(edge["from"])
        dst = nodes.get(edge["to"])
        if not src or not dst:
            continue
        if (
            edge["type"] == "depends_on"
            and src["type"] == "REQ"
            and src["status"] == "Implemented"
            and dst["type"] == "OQ"
            and dst["status"] == "Open"
        ):
            problems.append(
                f"{src['file']}:{src['line']}: {src['id']} is Implemented but still depends on Open {dst['id']}"
            )
        if edge["type"] == "conflicts_with":
            if (
                src["type"] == "REQ"
                and src["status"] == "Implemented"
                and dst["status"] not in RESOLVED_CONFLICT_STATUSES
            ):
                problems.append(
                    f"{src['file']}:{src['line']}: {src['id']} is Implemented but has unresolved "
                    f"conflicts_with {dst['id']} ({dst['status']})"
                )
            if (
                dst["type"] == "REQ"
                and dst["status"] == "Implemented"
                and src["status"] not in RESOLVED_CONFLICT_STATUSES
            ):
                problems.append(
                    f"{dst['file']}:{dst['line']}: {dst['id']} is Implemented but has unresolved "
                    f"conflicts_with {src['id']} ({src['status']})"
                )

    # 6. Freshness of pm/graph.json
    if check_freshness:
        graph_path = repo_root / cfg["graph_path"]
        rel_graph = cfg["graph_path"]
        if not graph_path.is_file():
            problems.append(
                f"{rel_graph} is missing; run `python3 -m devkit.pm_graph build`."
            )
        else:
            try:
                existing_text = graph_path.read_text(encoding="utf-8")
            except OSError as exc:
                problems.append(f"{rel_graph}: unable to read file: {exc}")
            else:
                expected_text = serialize_graph(graph)
                if existing_text != expected_text:
                    problems.append(
                        f"{rel_graph} is stale relative to Markdown sources; "
                        "run `python3 -m devkit.pm_graph build`."
                    )

    return len(problems) == 0, problems


def blast_radius(target_id: str, root: Path | None = None) -> dict[str, Any]:
    """Traverse incoming edges transitively from ``target_id`` and return affected nodes & components."""
    norm_id = _normalize_node_id(target_id) or target_id.strip()
    graph, problems = compile_graph(root)
    if problems:
        raise PMGraphError("Cannot compute blast radius due to parse errors:\n  " + "\n  ".join(problems))

    nodes: dict[str, dict[str, Any]] = graph["nodes"]
    edges: list[dict[str, str]] = graph["edges"]
    if norm_id not in nodes:
        raise PMGraphError(f"Unknown node ID: {target_id!r}")

    # Build reverse adjacency map for incoming edges
    incoming: dict[str, list[tuple[str, str]]] = {nid: [] for nid in nodes}
    for edge in edges:
        if edge["type"] in BLAST_RADIUS_EDGE_TYPES and edge["to"] in incoming:
            incoming[edge["to"]].append((edge["from"], edge["type"]))

    visited: set[str] = {norm_id}
    queue: list[str] = [norm_id]
    traversed_edges: list[dict[str, str]] = []

    while queue:
        cur = queue.pop(0)
        for src_id, etype in sorted(incoming.get(cur, [])):
            traversed_edges.append({"from": src_id, "to": cur, "type": etype})
            if src_id not in visited:
                visited.add(src_id)
                queue.append(src_id)

    affected_ids = sorted(visited - {norm_id})
    grouped: dict[str, list[dict[str, Any]]] = {"REQ": [], "EC": [], "ADR": [], "OQ": []}
    components: set[str] = set(nodes[norm_id].get("components") or [])

    for nid in affected_ids:
        node = nodes[nid]
        grouped.setdefault(node["type"], []).append(
            {
                "id": nid,
                "title": node["title"],
                "status": node["status"],
                "file": node["file"],
                "line": node["line"],
            }
        )
        components.update(node.get("components") or [])

    return {
        "target": {
            "id": norm_id,
            "type": nodes[norm_id]["type"],
            "title": nodes[norm_id]["title"],
            "status": nodes[norm_id]["status"],
            "file": nodes[norm_id]["file"],
            "line": nodes[norm_id]["line"],
        },
        "affected": grouped,
        "components": sorted(components),
        "edges": traversed_edges,
    }


def audit_graph(root: Path | None = None) -> tuple[bool, list[str], list[str]]:
    """Run ``check_graph`` plus ``Verified-By:`` file existence checks and unverified warnings.

    Returns ``(ok, errors, warnings)``.
    """
    cfg = load_pm_config(root)
    repo_root: Path = cfg["root"]

    ok, errors = check_graph(repo_root)
    graph, _ = compile_graph(repo_root)
    warnings: list[str] = []

    for nid, node in graph["nodes"].items():
        verified_by: list[str] = list(node.get("verified_by") or [])
        has_concrete_anchor = False

        for anchor in verified_by:
            upper = anchor.upper()
            if upper == "UNVERIFIED":
                continue
            if upper.startswith("EVAL:"):
                has_concrete_anchor = True
                continue
            file_part = anchor.split("::", 1)[0].strip()
            if not file_part:
                errors.append(
                    f"{node['file']}:{node['line']}: {nid}: empty file path in Verified-By entry {anchor!r}"
                )
                continue
            has_concrete_anchor = True
            target_path = repo_root / file_part
            if not target_path.exists():
                errors.append(
                    f"{node['file']}:{node['line']}: {nid}: Verified-By path does not exist: {file_part}"
                )

        if node["type"] in ("REQ", "EC") and node["status"] in ("Active", "Implemented"):
            if not verified_by:
                warnings.append(
                    f"{node['file']}:{node['line']}: {nid} ({node['status']}) is missing Verified-By"
                )
            elif not has_concrete_anchor:
                warnings.append(
                    f"{node['file']}:{node['line']}: {nid} ({node['status']}) is marked UNVERIFIED"
                )

    return len(errors) == 0 and ok, errors, warnings


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m devkit.pm_graph",
        description="Compile, validate, and query the structured Markdown PM dependency graph.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("build", help="Compile structured Markdown files into pm/graph.json.")
    sub.add_parser("check", help="Validate Markdown metadata, graph integrity, and graph.json freshness.")

    p_br = sub.add_parser("blast-radius", help="Show transitive dependents and affected components for a node ID.")
    p_br.add_argument("node_id", help="Node ID (e.g. REQ-004, ADR-002, EC-007, OQ-001).")
    p_br.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")

    sub.add_parser("audit", help="Run check, verify Verified-By file anchors, and warn on UNVERIFIED nodes.")

    return parser


def _print_blast_radius(result: dict[str, Any]) -> None:
    target = result["target"]
    print(f"Target: {target['id']} [{target['status']}] — {target['title']} ({target['file']}:{target['line']})")
    any_affected = False
    for ntype in ("REQ", "EC", "ADR", "OQ"):
        items = result["affected"].get(ntype) or []
        if not items:
            continue
        any_affected = True
        print(f"\nAffected {ntype} ({len(items)}):")
        for item in items:
            print(f"  - {item['id']} [{item['status']}]: {item['title']} ({item['file']}:{item['line']})")
    if not any_affected:
        print("\nAffected nodes: (none)")
    comps = result["components"]
    print(f"\nAffected COMP ({len(comps)}): {', '.join(comps) if comps else '(none)'}")


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            cfg = load_pm_config()
            graph = build_graph()
            print(
                f"Built {cfg['graph_path']} "
                f"({len(graph['nodes'])} nodes, {len(graph['edges'])} edges)"
            )
            return 0

        if args.command == "check":
            ok, problems = check_graph()
            if not ok:
                for msg in problems:
                    print(f"error: {msg}", file=sys.stderr)
                return 1
            print("pm_graph check passed.")
            return 0

        if args.command == "blast-radius":
            res = blast_radius(args.node_id)
            if args.as_json:
                print(json.dumps(res, indent=2, sort_keys=True, ensure_ascii=False))
            else:
                _print_blast_radius(res)
            return 0

        if args.command == "audit":
            ok, errors, warnings = audit_graph()
            for warn in warnings:
                print(f"warning: {warn}", file=sys.stderr)
            if not ok:
                for err in errors:
                    print(f"error: {err}", file=sys.stderr)
                return 1
            print(f"pm_graph audit passed ({len(warnings)} warning(s)).")
            return 0

    except (PMGraphError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
