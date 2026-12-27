"""Deterministic Change Impact Analysis using stored architecture dependency edges.

Edge direction in RepositoryDependencyEdge:
    source_file_id -> target_file_id  means  `source` imports `target`.

Impact analysis therefore traverses REVERSE edges (target_file_id -> source_file_id)
using breadth-first search (BFS) against the complete stored graph for an index
(never limited to the UI graph visualization cap).
"""
from __future__ import annotations

import json
import re
from collections import defaultdict, deque
from pathlib import PurePosixPath

from sqlalchemy.orm import Session

from models.repository_architecture import (
    ImpactAnalysisResponse,
    ImpactCoverage,
    ImpactEdgeRef,
    ImpactFileRef,
    ImpactPathItem,
    ImpactSummary,
    ImpactTestItem,
    RepositoryDependencyEdge,
    RepositoryFileNode,
)
from services.repository_architecture_service import (
    ArchitectureFileNotFoundError,
    _is_safe_relative_path,
    ensure_architecture_for_analysis,
)

DEFAULT_IMPACT_DEPTH = 3
MIN_IMPACT_DEPTH = 1
MAX_IMPACT_DEPTH = 5
MAX_IMPACT_FILES = 200
MAX_NAMING_CANDIDATE_TESTS = 25

TEST_DIRS = {"tests", "test", "__tests__"}
TEST_SUFFIXES = (
    "_test.py",
    ".test.js",
    ".test.jsx",
    ".test.ts",
    ".test.tsx",
    ".spec.js",
    ".spec.jsx",
    ".spec.ts",
    ".spec.tsx",
)
GENERIC_STEMS = {
    "index",
    "main",
    "app",
    "init",
    "__init__",
    "utils",
    "helpers",
    "common",
    "config",
    "styles",
    "style",
    "types",
    "schema",
    "models",
    "routes",
    "base",
    "constants",
}
CORE_LIMITATION_WARNING = (
    "Static import analysis does not guarantee runtime behavior. Dynamic imports, "
    "configuration, environment bindings, reflection, and external dependencies may "
    "not appear. Absence of dependents does not prove a change is safe."
)


TEST_CODE_EXTENSIONS = (".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")


def is_test_file_path(file_path: str) -> bool:
    """Identify test files using explicit naming and directory conventions."""
    norm = file_path.replace("\\", "/").lower()
    parts = norm.split("/")
    filename = parts[-1]
    parent_dirs = set(parts[:-1])
    if filename.startswith("test_") and filename.endswith(".py"):
        return True
    if filename.endswith(TEST_SUFFIXES):
        return True
    if (parent_dirs & TEST_DIRS) and filename.endswith(TEST_CODE_EXTENSIONS):
        return True
    return False


def _normalize_stem(file_path: str) -> str:
    stem = PurePosixPath(file_path).stem.lower()
    # Strip trailing suffixes like .test / .spec / _service for safer matching?
    # Keep conservative: only strip .test / .spec and trailing _service.
    for suf in (".test", ".spec"):
        if stem.endswith(suf):
            stem = stem[: -len(suf)]
    return stem


def _test_name_tokens(file_path: str) -> set[str]:
    stem = PurePosixPath(file_path).stem.lower()
    for suf in (".test", ".spec", "_test"):
        if stem.endswith(suf):
            stem = stem[: -len(suf)]
    if stem.startswith("test_"):
        stem = stem[len("test_"):]
    return {tok for tok in re.split(r"[^a-z0-9]+", stem) if len(tok) >= 4}


def _matches_naming_candidate(selected_path: str, candidate_test_path: str) -> bool:
    sel_stem = _normalize_stem(selected_path)
    if len(sel_stem) < 3 or sel_stem in GENERIC_STEMS:
        return False

    # Strip common "_service" / "_model" suffix so repository_index_service matches test_repository_index.
    base_stem = sel_stem
    for role_suf in ("_service", "_model", "_routes", "_router"):
        if base_stem.endswith(role_suf) and len(base_stem) - len(role_suf) >= 4:
            base_stem = base_stem[: -len(role_suf)]
            break

    cand_name = PurePosixPath(candidate_test_path).stem.lower()
    if base_stem in cand_name:
        return True

    # Also match if selected stem is a multi-word module name and test shares the exact stem token.
    if "_" not in base_stem and len(base_stem) >= 5:
        return base_stem in _test_name_tokens(candidate_test_path)
    return False


def _reconstruct_path(
    node_id: int,
    parent_map: dict[int, int | None],
    nodes_by_id: dict[int, RepositoryFileNode],
) -> tuple[list[int], list[str]]:
    """Build path from selected file -> ... -> impacted dependent file."""
    chain: list[int] = []
    cur: int | None = node_id
    while cur is not None:
        chain.append(cur)
        cur = parent_map.get(cur)
    chain.reverse()
    return chain, [nodes_by_id[nid].file_path for nid in chain]


def _collect_coverage(
    all_nodes: list[RepositoryFileNode],
    index_truncated: bool,
) -> ImpactCoverage:
    python_ast = 0
    js_conservative = 0
    metadata_only = 0
    partial_or_error = 0
    unresolved_total = 0

    for node in all_nodes:
        if node.parser_mode == "python_ast":
            python_ast += 1
        elif node.parser_mode == "js_conservative":
            js_conservative += 1
        else:
            metadata_only += 1
        if node.parser_status in {"partial", "syntax_error", "error"}:
            partial_or_error += 1
        try:
            imports = json.loads(node.imports_json or "[]")
            unresolved_total += sum(1 for item in imports if not item.get("resolved_path"))
        except json.JSONDecodeError:
            pass

    return ImpactCoverage(
        python_ast_files=python_ast,
        js_conservative_files=js_conservative,
        metadata_only_files=metadata_only,
        partial_or_error_files=partial_or_error,
        total_unresolved_imports=unresolved_total,
        index_truncated=index_truncated,
    )


def analyze_file_impact(
    db: Session,
    analysis_id: int,
    file_id: int,
    depth: int = DEFAULT_IMPACT_DEPTH,
) -> ImpactAnalysisResponse:
    """Compute direct, indirect, and test impact for a repository file via reverse BFS."""
    if depth < MIN_IMPACT_DEPTH or depth > MAX_IMPACT_DEPTH:
        raise ValueError(f"depth must be between {MIN_IMPACT_DEPTH} and {MAX_IMPACT_DEPTH}")

    _, index = ensure_architecture_for_analysis(db, analysis_id)

    # Batch load the complete stored graph for this index (2 queries, zero N+1).
    all_nodes = (
        db.query(RepositoryFileNode)
        .filter(RepositoryFileNode.index_id == index.id)
        .order_by(RepositoryFileNode.file_path.asc())
        .all()
    )
    nodes_by_id: dict[int, RepositoryFileNode] = {
        n.id: n for n in all_nodes if _is_safe_relative_path(n.file_path)
    }

    selected_node = nodes_by_id.get(file_id)
    if selected_node is None:
        raise ArchitectureFileNotFoundError("Architecture file node not found")

    all_edges = (
        db.query(RepositoryDependencyEdge)
        .filter(RepositoryDependencyEdge.index_id == index.id)
        .all()
    )

    # Reverse adjacency: target_file_id -> list of (dependent_source_id, import_raw).
    reverse_adj: dict[int, list[tuple[int, str]]] = defaultdict(list)
    seen_pairs: set[tuple[int, int]] = set()
    for edge in all_edges:
        src = edge.source_file_id
        tgt = edge.target_file_id
        if src not in nodes_by_id or tgt not in nodes_by_id or src == tgt:
            continue
        pair = (src, tgt)
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        reverse_adj[tgt].append((src, edge.import_raw))

    # Sort adjacency deterministically by dependent path then id.
    for tgt in reverse_adj:
        reverse_adj[tgt].sort(key=lambda item: (nodes_by_id[item[0]].file_path, item[0]))

    # BFS over reverse edges (target -> dependents).
    distances: dict[int, int] = {selected_node.id: 0}
    parent_map: dict[int, int | None] = {selected_node.id: None}
    parent_import: dict[int, str] = {}
    queue: deque[int] = deque([selected_node.id])
    discovered_order: list[int] = []
    has_more_beyond_depth = False

    while queue:
        current_id = queue.popleft()
        cur_dist = distances[current_id]
        for dep_id, import_raw in reverse_adj.get(current_id, ()):
            if dep_id in distances:
                continue
            if cur_dist >= depth:
                has_more_beyond_depth = True
                continue
            distances[dep_id] = cur_dist + 1
            parent_map[dep_id] = current_id
            parent_import[dep_id] = import_raw
            discovered_order.append(dep_id)
            queue.append(dep_id)

    # Detect directed cycles among visited nodes (reverse edge back to an ancestor in BFS tree).
    def _is_ancestor(maybe_ancestor: int, node_id: int) -> bool:
        cur: int | None = node_id
        while cur is not None:
            if cur == maybe_ancestor:
                return True
            cur = parent_map.get(cur)
        return False

    cycles_encountered = 0
    seen_cycle_edges: set[tuple[int, int]] = set()
    for current_id in distances:
        for dep_id, _ in reverse_adj.get(current_id, ()):
            if dep_id in distances and _is_ancestor(dep_id, current_id):
                edge_key = (dep_id, current_id)
                if edge_key not in seen_cycle_edges:
                    seen_cycle_edges.add(edge_key)
                    cycles_encountered += 1

    # Stable ordering: distance asc, then file_path asc.
    discovered_order.sort(key=lambda nid: (distances[nid], nodes_by_id[nid].file_path))

    truncated = len(discovered_order) > MAX_IMPACT_FILES
    limited_ids = discovered_order[:MAX_IMPACT_FILES]

    direct_dependents: list[ImpactFileRef] = []
    indirect_dependents: list[ImpactFileRef] = []
    dependency_paths: list[ImpactPathItem] = []
    impact_edges: list[ImpactEdgeRef] = []
    seen_edge_refs: set[tuple[int, int]] = set()
    related_tests: list[ImpactTestItem] = []
    connected_test_ids: set[int] = set()
    max_observed_depth = 0

    for nid in limited_ids:
        node = nodes_by_id[nid]
        dist = distances[nid]
        if dist > max_observed_depth:
            max_observed_depth = dist
        classification = "direct" if dist == 1 else "indirect"
        node_ids, node_paths = _reconstruct_path(nid, parent_map, nodes_by_id)
        is_test = is_test_file_path(node.file_path)

        via_label = nodes_by_id[parent_map[nid]].file_path if parent_map[nid] is not None else selected_node.file_path
        reason = (
            f"Directly imports {selected_node.file_path} ({parent_import.get(nid, 'static import')})"
            if dist == 1
            else f"Transitively depends on {selected_node.file_path} via {via_label} (distance {dist})"
        )

        ref = ImpactFileRef(
            file_id=node.id,
            file_path=node.file_path,
            language=node.language,
            file_role=node.file_role,
            distance=dist,
            classification=classification,
            is_test=is_test,
            first_chunk_id=node.first_chunk_id,
            path=node_paths,
            reason=reason,
        )
        if dist == 1:
            direct_dependents.append(ref)
        else:
            indirect_dependents.append(ref)

        dependency_paths.append(
            ImpactPathItem(
                target_file_id=node.id,
                target_file_path=node.file_path,
                distance=dist,
                classification=classification,
                node_ids=node_ids,
                node_paths=node_paths,
            )
        )

        # Record the exact forward import edges along the shortest path (source imports target).
        for idx in range(len(node_ids) - 1):
            imported_id = node_ids[idx]
            importer_id = node_ids[idx + 1]
            edge_key = (importer_id, imported_id)
            if edge_key not in seen_edge_refs:
                seen_edge_refs.add(edge_key)
                impact_edges.append(
                    ImpactEdgeRef(
                        source=importer_id,
                        target=imported_id,
                        import_raw=parent_import.get(importer_id, ""),
                    )
                )

        if is_test:
            connected_test_ids.add(node.id)
            related_tests.append(
                ImpactTestItem(
                    file_id=node.id,
                    file_path=node.file_path,
                    language=node.language,
                    match_type="dependency_connected",
                    distance=dist,
                    path=node_paths,
                    reason=(
                        f"Directly imports {selected_node.file_path}"
                        if dist == 1
                        else f"Transitively imports {selected_node.file_path} at distance {dist}"
                    ),
                )
            )

    # Naming-based test candidates (explicitly distinguished from dependency-connected tests).
    naming_candidates_count = 0
    for node in all_nodes:
        if node.id not in nodes_by_id or node.id == selected_node.id or node.id in connected_test_ids:
            continue
        if not is_test_file_path(node.file_path):
            continue
        if _matches_naming_candidate(selected_node.file_path, node.file_path):
            if naming_candidates_count >= MAX_NAMING_CANDIDATE_TESTS:
                break
            naming_candidates_count += 1
            related_tests.append(
                ImpactTestItem(
                    file_id=node.id,
                    file_path=node.file_path,
                    language=node.language,
                    match_type="naming_candidate",
                    distance=None,
                    path=[],
                    reason="Naming match only — no static import dependency confirmed within traversal depth.",
                )
            )

    coverage = _collect_coverage(list(nodes_by_id.values()), bool(index.truncated))
    warnings: list[str] = [CORE_LIMITATION_WARNING]

    if coverage.js_conservative_files > 0:
        warnings.append(
            f"Conservative JS/TS regex extraction used on {coverage.js_conservative_files} file"
            f"{'s' if coverage.js_conservative_files != 1 else ''}; complex re-exports or path aliases may be missed."
        )
    if coverage.partial_or_error_files > 0:
        warnings.append(
            f"{coverage.partial_or_error_files} file{'s' if coverage.partial_or_error_files != 1 else ''} "
            "had partial parsing or syntax errors (e.g., dynamic imports)."
        )
    if coverage.total_unresolved_imports > 0:
        warnings.append(
            f"{coverage.total_unresolved_imports} unresolved/external import"
            f"{'s' if coverage.total_unresolved_imports != 1 else ''} exist in the repository."
        )
    if coverage.index_truncated:
        warnings.append("Repository index was truncated; impact results may be incomplete.")
    if has_more_beyond_depth:
        warnings.append(
            f"Additional reverse dependents exist beyond requested depth {depth}."
        )
    if cycles_encountered > 0:
        warnings.append(
            f"Detected {cycles_encountered} circular dependency relationship"
            f"{'s' if cycles_encountered != 1 else ''} during reverse traversal; BFS prevented loops."
        )
    if truncated:
        warnings.append(
            f"Impact list truncated to the closest {MAX_IMPACT_FILES} files."
        )

    selected_ref = ImpactFileRef(
        file_id=selected_node.id,
        file_path=selected_node.file_path,
        language=selected_node.language,
        file_role=selected_node.file_role,
        distance=0,
        classification="selected",
        is_test=is_test_file_path(selected_node.file_path),
        first_chunk_id=selected_node.first_chunk_id,
        path=[selected_node.file_path],
        reason="Selected target file for change impact analysis.",
    )

    summary = ImpactSummary(
        direct_dependents_count=len(direct_dependents),
        indirect_dependents_count=len(indirect_dependents),
        total_dependents_count=len(direct_dependents) + len(indirect_dependents),
        dependency_connected_tests_count=len(connected_test_ids),
        naming_candidate_tests_count=naming_candidates_count,
        max_observed_depth=max_observed_depth,
        cycles_encountered=cycles_encountered,
        has_more_beyond_depth=has_more_beyond_depth,
        graph_total_files=len(nodes_by_id),
        graph_total_edges=len(seen_pairs),
    )

    return ImpactAnalysisResponse(
        analysis_id=analysis_id,
        selected_file=selected_ref,
        requested_depth=depth,
        direct_dependents=direct_dependents,
        indirect_dependents=indirect_dependents,
        related_tests=related_tests,
        dependency_paths=dependency_paths,
        impact_edges=impact_edges,
        summary=summary,
        coverage=coverage,
        warnings=warnings,
        truncated=truncated,
    )
