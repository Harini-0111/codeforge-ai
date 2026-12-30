"""Read-only Evidence Context Orchestrator for future Evidence-Grounded AI Code Review.

Assembles a bounded, deterministic, traceable evidence package by reusing:
  - `retrieve_repository_context` (FTS5 lexical or explicit opt-in hybrid RRF)
  - Materialized `RepositorySymbol` / `RepositorySymbolIndex` rows
  - Materialized `RepositoryFileNode` / `RepositoryDependencyEdge` rows
  - Existing symbol extractors (`extract_python_symbols`, `extract_js_ts_symbols`)
  - Existing test classification (`is_test_file_path`, `_matches_naming_candidate`)

Guarantees:
  - ZERO database writes (never invokes lazy backfill or automatic reindexing).
  - ZERO LLM calls.
  - ZERO unexpected paid embedding API calls (lexical-only unless explicitly opted in).
  - ZERO arbitrary filesystem reads or absolute local path exposure.
  - Strict `analysis_id` scoping for all repository evidence.
  - Per-request semantic provider call counting (no global mutable counters).
"""
from __future__ import annotations

import logging
import re
from collections import Counter, defaultdict, deque
from pathlib import PurePosixPath
from typing import Any, Mapping, Sequence

from sqlalchemy.orm import Session

from models.project_analysis import ProjectAnalysis
from models.repository_architecture import (
    RepositoryDependencyEdge,
    RepositoryFileNode,
)
from models.repository_index import RepositoryIndex
from models.repository_symbol import RepositorySymbol, RepositorySymbolIndex
from models.review_context import (
    EvidenceItem,
    ReviewContextResponse,
    ReviewContextSummary,
)
from services.embedding_service import EmbeddingProvider, get_configured_embedding_provider
from services.repository_architecture_service import (
    JS_TS_LANGUAGES,
    PYTHON_LANGUAGES,
    _is_safe_relative_path,
)
from services.repository_impact_service import (
    _matches_naming_candidate,
    is_test_file_path,
)
from services.repository_retrieval_service import (
    HYBRID_RETRIEVAL_METHOD,
    RepositoryIndexNotFoundError,
    RepositoryIndexNotReadyError,
    RetrievalConfig,
    _is_heavily_overlapping,
    retrieve_repository_context,
)
from services.repository_symbol_service import (
    extract_js_ts_symbols,
    extract_python_symbols,
)

logger = logging.getLogger(__name__)

# Conservative documented context budget constants (no external tokenizer dependency).
DEFAULT_MAX_EVIDENCE_ITEMS = 16
DEFAULT_MAX_CONTEXT_CHARS = 16000
MAX_SUBMITTED_CODE_CHARS = 6000
MAX_SUBMITTED_CODE_BUDGET_RATIO = 0.45
MIN_SUBMITTED_CODE_CAP = 400
MAX_ITEM_CONTENT_CHARS = 3500
MIN_REMAINING_NON_SUBMITTED_CHARS = 80
MAX_CHUNKS_PER_FILE = 2
MAX_RETRIEVAL_CHUNKS = 6
MAX_SYMBOL_DEFS = 6
MAX_DEPENDENCIES = 6
MAX_DEPENDENTS = 6
MAX_CANDIDATE_TESTS = 5
MAX_QUERY_CHARS = 450

# Initial default per-category allocations for two-pass balanced selection (sum = 16).
# These are engineering defaults intended to prevent category starvation, not claims of
# optimal retrieval quality.
DEFAULT_CATEGORY_ALLOCATIONS: dict[str, int] = {
    "submitted_code": 1,
    "symbol_definition": 4,
    "source_chunk": 4,
    "dependency": 2,
    "dependent": 3,
    "candidate_test": 2,
}

CATEGORY_ORDER: tuple[str, ...] = (
    "submitted_code",
    "symbol_definition",
    "source_chunk",
    "dependency",
    "dependent",
    "candidate_test",
)

TRUNCATION_REASON_ORDER: tuple[str, ...] = (
    "retrieval_limit",
    "item_character_limit",
    "character_budget",
    "evidence_item_limit",
)

STATIC_BOUNDARY_WARNING = (
    "Static architecture, symbol, and candidate-test evidence cannot guarantee runtime "
    "behavior. Retrieved evidence is context for review, not proof of a defect."
)
JS_REF_LIMITATION_WARNING = (
    "JavaScript/TypeScript reference analysis is unsupported in this version; only "
    "conservative symbol definitions and import graph edges are available."
)
PYTHON_ATTR_LIMITATION_WARNING = (
    "Python attribute/method references are name-only without receiver type inference."
)
IDENT_TOKEN_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]{2,64})\b")
STOP_IDENTIFIERS = {
    "def", "class", "return", "import", "from", "const", "let", "var", "function",
    "async", "await", "true", "false", "null", "none", "self", "this", "else",
    "elif", "for", "while", "try", "except", "finally", "with", "pass", "yield",
    "export", "default", "new", "and", "not", "raise", "assert", "lambda",
}


class ReviewContextAnalysisNotFoundError(LookupError):
    """Raised when a requested analysis_id does not exist."""


class _CountingEmbeddingProvider:
    """Thread-safe per-request wrapper that counts actual embed_texts invocations."""

    def __init__(self, inner: EmbeddingProvider) -> None:
        self._inner = inner
        self.name = inner.name
        self.model = inner.model
        self.call_count = 0

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        self.call_count += 1
        return self._inner.embed_texts(texts)


def normalize_submitted_path(raw_path: str | None) -> tuple[str | None, str | None]:
    """Normalize a repository-relative path safely; reject absolute/traversal paths."""
    if raw_path is None:
        return None, None
    cleaned = raw_path.strip().replace("\\", "/")
    if not cleaned:
        return None, None
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    if not _is_safe_relative_path(cleaned):
        return None, "Submitted file_path was ignored because it is not a safe repository-relative path."
    return cleaned, None


def _detect_language_hint(file_path: str | None, language: str | None) -> str | None:
    if language and language.strip():
        lang = language.strip().lower()
        return {"py": "python", "js": "javascript", "jsx": "javascript", "ts": "typescript", "tsx": "typescript"}.get(lang, lang)
    if file_path:
        ext = PurePosixPath(file_path).suffix.lower()
        return {
            ".py": "python",
            ".js": "javascript",
            ".jsx": "javascript",
            ".mjs": "javascript",
            ".cjs": "javascript",
            ".ts": "typescript",
            ".tsx": "typescript",
        }.get(ext)
    return None


def _extract_submitted_identifiers(
    code: str,
    language: str | None,
    file_path: str | None,
) -> tuple[list[str], list[str]]:
    """Return (symbol_names, search_tokens) extracted safely from submitted code."""
    names: list[str] = []
    seen: set[str] = set()

    def _push(val: str) -> None:
        if val and val not in seen and val.lower() not in STOP_IDENTIFIERS:
            seen.add(val)
            names.append(val)

    if code and code.strip():
        if language in PYTHON_LANGUAGES:
            status, syms = extract_python_symbols(code)
            if status == "ok":
                for s in syms:
                    _push(s["name"])
        elif language in JS_TS_LANGUAGES:
            _, syms = extract_js_ts_symbols(code)
            for s in syms:
                _push(s["name"])

    tokens = list(names)
    if file_path:
        stem = PurePosixPath(file_path).stem
        if stem and stem.lower() not in {"__init__", "index", "main"}:
            if stem not in seen:
                seen.add(stem)
                tokens.append(stem)

    if code and code.strip() and len(tokens) < 10:
        for m in IDENT_TOKEN_RE.finditer(code):
            tok = m.group(1)
            if tok.lower() in STOP_IDENTIFIERS or tok in seen:
                continue
            seen.add(tok)
            tokens.append(tok)
            if len(tokens) >= 12:
                break

    return names[:16], tokens[:12]


def _build_retrieval_query(
    explicit_query: str | None,
    submitted_path: str | None,
    tokens: list[str],
) -> str:
    parts: list[str] = []
    if explicit_query and explicit_query.strip():
        parts.append(explicit_query.strip())
    elif submitted_path:
        parts.append(PurePosixPath(submitted_path).stem.replace("_", " "))
    for tok in tokens[:8]:
        if tok not in " ".join(parts):
            parts.append(tok)
    query = " ".join(parts).strip()
    return query[:MAX_QUERY_CHARS]


def _truncate_text(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    return text[:max_chars], True


def _effective_submitted_code_cap(max_context_chars: int) -> tuple[int, bool]:
    """Keep submitted code bounded so it cannot silently starve repository evidence.

    Returns (char_cap, capped_by_global_budget_ratio).
    """
    ratio_cap = max(MIN_SUBMITTED_CODE_CAP, int(max_context_chars * MAX_SUBMITTED_CODE_BUDGET_RATIO))
    if ratio_cap < MAX_SUBMITTED_CODE_CHARS:
        return min(ratio_cap, max_context_chars), True
    return min(MAX_SUBMITTED_CODE_CHARS, max_context_chars), False


def _format_symbol_snippet(sym: RepositorySymbol) -> str:
    line_span = (
        f"L{sym.start_line}-L{sym.end_line}"
        if isinstance(sym.end_line, int) and sym.end_line > sym.start_line
        else f"L{sym.start_line}"
    )
    export_txt = "exported" if sym.is_exported else ("internal" if sym.is_exported is False else "unknown")
    return f"{sym.kind} {sym.qualified_name} defined in {sym.file_path} ({line_span}, {sym.language}, {export_txt})"


def _collect_symbol_evidence(
    db: Session,
    analysis_id: int,
    index_id: int,
    submitted_path: str | None,
    symbol_names: list[str],
    search_tokens: list[str],
    warnings: list[str],
) -> tuple[bool, list[dict[str, Any]]]:
    """Read materialized symbols strictly scoped to (analysis_id, index_id). Zero writes."""
    sym_meta = (
        db.query(RepositorySymbolIndex)
        .filter(
            RepositorySymbolIndex.analysis_id == analysis_id,
            RepositorySymbolIndex.index_id == index_id,
        )
        .first()
    )
    if sym_meta is None:
        warnings.append("Symbol index has not been materialized for this repository; symbol evidence skipped.")
        return False, []
    if sym_meta.status == "failed":
        warnings.append("Symbol index is in a failed state; symbol evidence skipped.")
        return False, []
    if sym_meta.status == "empty" or sym_meta.total_symbols == 0:
        return True, []

    lookup_lower = list(dict.fromkeys([t.lower() for t in (symbol_names + search_tokens[:8])]))
    rows: list[RepositorySymbol] = []
    if submitted_path:
        rows.extend(
            db.query(RepositorySymbol)
            .filter(
                RepositorySymbol.analysis_id == analysis_id,
                RepositorySymbol.index_id == index_id,
                RepositorySymbol.file_path == submitted_path,
            )
            .order_by(RepositorySymbol.start_line.asc(), RepositorySymbol.id.asc())
            .limit(MAX_SYMBOL_DEFS)
            .all()
        )

    if lookup_lower and len(rows) < MAX_SYMBOL_DEFS:
        existing_ids = {r.id for r in rows}
        matched = (
            db.query(RepositorySymbol)
            .filter(
                RepositorySymbol.analysis_id == analysis_id,
                RepositorySymbol.index_id == index_id,
                RepositorySymbol.name_lower.in_(lookup_lower),
            )
            .order_by(RepositorySymbol.file_path.asc(), RepositorySymbol.start_line.asc(), RepositorySymbol.id.asc())
            .limit(MAX_SYMBOL_DEFS * 2)
            .all()
        )
        for r in matched:
            if r.id in existing_ids:
                continue
            rows.append(r)
            existing_ids.add(r.id)
            if len(rows) >= MAX_SYMBOL_DEFS:
                break

    saw_js = False
    saw_py_method = False
    candidates: list[dict[str, Any]] = []
    for sym in rows[:MAX_SYMBOL_DEFS]:
        if sym.language in JS_TS_LANGUAGES:
            saw_js = True
        if sym.language in PYTHON_LANGUAGES and sym.kind in {"method", "async_method"}:
            saw_py_method = True
        in_submitted_file = bool(submitted_path and sym.file_path == submitted_path)
        candidates.append(
            {
                "priority": 1.0 if in_submitted_file else 2.0,
                "kind": "symbol_definition",
                "source": "repository",
                "file_path": sym.file_path,
                "start_line": sym.start_line,
                "end_line": sym.end_line,
                "content": _format_symbol_snippet(sym),
                "relevance_score": None,
                "retrieval_reason": (
                    "Symbol defined in submitted file"
                    if in_submitted_file
                    else f"Symbol definition matching identifier '{sym.name}'"
                ),
                "confidence": sym.confidence,
                "metadata": {
                    "symbol_id": sym.id,
                    "file_id": sym.file_id,
                    "name": sym.name,
                    "qualified_name": sym.qualified_name,
                    "symbol_kind": sym.kind,
                    "language": sym.language,
                    "is_exported": sym.is_exported,
                    "parser_mode": sym.parser_mode,
                },
            }
        )

    if saw_js:
        warnings.append(JS_REF_LIMITATION_WARNING)
    if saw_py_method:
        warnings.append(PYTHON_ATTR_LIMITATION_WARNING)
    return True, candidates


def _collect_retrieval_evidence(
    db: Session,
    analysis_id: int,
    query: str,
    submitted_path: str | None,
    submitted_file_resolved: bool,
    allow_semantic: bool,
    embedding_provider: EmbeddingProvider | None,
    warnings: list[str],
) -> tuple[str, str | None, int, bool, list[dict[str, Any]]]:
    """Reuse retrieve_repository_context safely with zero writes and exact call accounting."""
    if not query:
        return "none", "empty_query", 0, False, []

    use_sem = bool(allow_semantic)
    counting_provider: _CountingEmbeddingProvider | None = None
    if use_sem:
        resolved_provider = (
            embedding_provider
            if embedding_provider is not None
            else get_configured_embedding_provider()
        )
        if resolved_provider is not None:
            counting_provider = _CountingEmbeddingProvider(resolved_provider)

    config = RetrievalConfig(
        max_results=MAX_RETRIEVAL_CHUNKS * 2,
        max_context_chars=DEFAULT_MAX_CONTEXT_CHARS,
        max_chunks_per_file=MAX_CHUNKS_PER_FILE,
    )
    res = retrieve_repository_context(
        db=db,
        analysis_id=analysis_id,
        query=query,
        config=config,
        embedding_provider=counting_provider,
        use_semantic=use_sem and counting_provider is not None,
        lexical_only=not (use_sem and counting_provider is not None),
    )
    semantic_calls = counting_provider.call_count if counting_provider is not None else 0
    fallback_reason = res.fallback_reason
    if use_sem and counting_provider is None and not fallback_reason:
        fallback_reason = "embedding_provider_disabled"

    mode = "hybrid_fts5_rrf" if res.retrieval_method == HYBRID_RETRIEVAL_METHOD else "lexical"
    if fallback_reason and use_sem:
        warnings.append(f"Semantic retrieval fell back to lexical mode ({fallback_reason}).")
    if res.index_truncated:
        warnings.append("Repository index was truncated; retrieved evidence may be incomplete.")
    if not res.results:
        warnings.append("Repository retrieval returned no relevant source chunks for the submitted context.")

    selected_by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
    seen_ranges: set[tuple[str, int, int]] = set()
    candidates: list[dict[str, Any]] = []
    retrieval_capped = bool(res.truncated)

    for chunk in res.results:
        if not _is_safe_relative_path(chunk.file_path):
            continue
        rkey = (chunk.file_path, chunk.start_line, chunk.end_line)
        if rkey in seen_ranges:
            continue
        existing_for_file = selected_by_file[chunk.file_path]
        if len(existing_for_file) >= MAX_CHUNKS_PER_FILE:
            continue
        existing_ranges = [(prev["start_line"], prev["end_line"]) for prev in existing_for_file]
        if _is_heavily_overlapping(chunk.start_line, chunk.end_line, existing_ranges):
            continue

        if len(candidates) >= MAX_RETRIEVAL_CHUNKS:
            retrieval_capped = True
            break

        seen_ranges.add(rkey)
        in_submitted = bool(
            submitted_file_resolved and submitted_path and chunk.file_path == submitted_path
        )
        if in_submitted:
            reason = f"Chunk from submitted file via {mode}"
        elif submitted_path and not submitted_file_resolved:
            reason = f"Relevant repository chunk via {mode} (submitted file not resolved in repository)"
        else:
            reason = f"Relevant repository chunk via {mode}"

        item = {
            "priority": 1.5 if in_submitted else 3.0,
            "kind": "source_chunk",
            "source": "repository",
            "file_path": chunk.file_path,
            "start_line": chunk.start_line,
            "end_line": chunk.end_line,
            "content": chunk.content,
            "relevance_score": round(float(chunk.score), 4),
            "retrieval_reason": reason,
            "confidence": "supported",
            "metadata": {
                "chunk_id": chunk.chunk_id,
                "chunk_index": chunk.chunk_index,
                "language": chunk.language,
                "retrieval_method": res.retrieval_method,
                "match_signals": chunk.match_signals or {},
            },
        }
        existing_for_file.append(item)
        candidates.append(item)

    return mode, fallback_reason, semantic_calls, retrieval_capped, candidates


def _resolve_architecture_node(
    db: Session,
    index_id: int,
    submitted_path: str | None,
    initial_path_status: str,
    warnings: list[str],
) -> tuple[bool, list[RepositoryFileNode], dict[int, RepositoryFileNode], RepositoryFileNode | None, bool, int | None, str]:
    """Read materialized architecture nodes and resolve submitted_path. Zero writes."""
    all_nodes = (
        db.query(RepositoryFileNode)
        .filter(RepositoryFileNode.index_id == index_id)
        .order_by(RepositoryFileNode.file_path.asc())
        .all()
    )
    if not all_nodes:
        warnings.append("Architecture graph has not been materialized for this repository; dependency evidence skipped.")
        status = initial_path_status if initial_path_status in {"not_provided", "invalid"} else "unsupported"
        return False, [], {}, None, False, None, status

    nodes_by_id = {n.id: n for n in all_nodes if _is_safe_relative_path(n.file_path)}
    node_by_path = {n.file_path: n for n in nodes_by_id.values()}

    if initial_path_status in {"not_provided", "invalid"} or not submitted_path:
        return True, all_nodes, nodes_by_id, None, False, None, initial_path_status

    target_node = node_by_path.get(submitted_path)
    if target_node is None:
        warnings.append(
            f"Submitted file '{submitted_path}' was not found in the materialized architecture graph; dependency and test evidence skipped."
        )
        return True, all_nodes, nodes_by_id, None, False, None, "not_found"

    return True, all_nodes, nodes_by_id, target_node, True, target_node.id, "resolved"


def _collect_architecture_and_test_evidence(
    db: Session,
    index: RepositoryIndex,
    all_nodes: list[RepositoryFileNode],
    nodes_by_id: dict[int, RepositoryFileNode],
    target_node: RepositoryFileNode | None,
    warnings: list[str],
) -> list[dict[str, Any]]:
    """Collect dependencies, dependents, and candidate tests from materialized graph. Zero writes."""
    if target_node is None:
        return []

    all_edges = (
        db.query(RepositoryDependencyEdge)
        .filter(RepositoryDependencyEdge.index_id == index.id)
        .all()
    )
    forward_adj: dict[int, list[tuple[int, str, str]]] = defaultdict(list)
    reverse_adj: dict[int, list[tuple[int, str, str]]] = defaultdict(list)
    for edge in all_edges:
        if edge.source_file_id in nodes_by_id and edge.target_file_id in nodes_by_id:
            forward_adj[edge.source_file_id].append((edge.target_file_id, edge.import_raw, edge.import_kind))
            reverse_adj[edge.target_file_id].append((edge.source_file_id, edge.import_raw, edge.import_kind))

    for adj in (forward_adj, reverse_adj):
        for k in adj:
            adj[k].sort(key=lambda tup: (nodes_by_id[tup[0]].file_path, tup[0]))

    candidates: list[dict[str, Any]] = []
    # Direct outgoing dependencies (selected file imports target).
    for tgt_id, raw, imp_kind in forward_adj.get(target_node.id, ())[:MAX_DEPENDENCIES]:
        tgt = nodes_by_id[tgt_id]
        candidates.append(
            {
                "priority": 4.0,
                "kind": "dependency",
                "source": "repository",
                "file_path": tgt.file_path,
                "start_line": 1,
                "end_line": tgt.line_count or None,
                "content": f"{target_node.file_path} imports {tgt.file_path} ({imp_kind}: {raw})",
                "relevance_score": None,
                "retrieval_reason": "Direct outgoing static dependency",
                "confidence": "conservative" if target_node.parser_mode == "js_conservative" else "supported",
                "metadata": {
                    "direction": "outgoing_dependency",
                    "file_id": tgt.id,
                    "language": tgt.language,
                    "import_kind": imp_kind,
                    "import_raw": raw,
                },
            }
        )

    # Direct reverse dependents (source imports selected file).
    for src_id, raw, imp_kind in reverse_adj.get(target_node.id, ())[:MAX_DEPENDENTS]:
        src = nodes_by_id[src_id]
        candidates.append(
            {
                "priority": 5.0,
                "kind": "dependent",
                "source": "repository",
                "file_path": src.file_path,
                "start_line": 1,
                "end_line": src.line_count or None,
                "content": f"{src.file_path} directly imports {target_node.file_path} ({imp_kind}: {raw})",
                "relevance_score": None,
                "retrieval_reason": "Direct reverse static dependent (potential change impact)",
                "confidence": "conservative" if src.parser_mode == "js_conservative" else "supported",
                "metadata": {
                    "direction": "incoming_dependent",
                    "file_id": src.id,
                    "language": src.language,
                    "import_kind": imp_kind,
                    "import_raw": raw,
                },
            }
        )

    # Candidate tests (reverse BFS depth <= 2, plus clearly labeled naming candidates).
    visited: dict[int, int] = {target_node.id: 0}
    queue: deque[int] = deque([target_node.id])
    connected_test_ids: set[int] = set()
    test_count = 0
    while queue and test_count < MAX_CANDIDATE_TESTS:
        cur_id = queue.popleft()
        cur_dist = visited[cur_id]
        if cur_dist >= 2:
            continue
        for src_id, _, _ in reverse_adj.get(cur_id, ()):
            if src_id in visited:
                continue
            visited[src_id] = cur_dist + 1
            queue.append(src_id)
            src = nodes_by_id[src_id]
            if is_test_file_path(src.file_path):
                connected_test_ids.add(src_id)
                dist = cur_dist + 1
                relationship = "direct" if dist == 1 else "inferred"
                classification_reason = (
                    "Test file path pattern matched and direct static import detected"
                    if dist == 1
                    else f"Test file path pattern matched and transitive static import chain detected (distance {dist})"
                )
                test_count += 1
                candidates.append(
                    {
                        "priority": 6.0 if dist == 1 else 6.2,
                        "kind": "candidate_test",
                        "source": "repository",
                        "file_path": src.file_path,
                        "start_line": 1,
                        "end_line": src.line_count or None,
                        "content": (
                            f"Candidate test {src.file_path} ({relationship} dependency link, "
                            f"distance {dist}; not executed)"
                        ),
                        "relevance_score": None,
                        "retrieval_reason": classification_reason,
                        "confidence": "supported",
                        "metadata": {
                            "file_id": src.id,
                            "match_type": "dependency_connected",
                            "relationship": relationship,
                            "classification_reason": classification_reason,
                            "distance": dist,
                            "executed": False,
                        },
                    }
                )
                if test_count >= MAX_CANDIDATE_TESTS:
                    break

    if test_count < MAX_CANDIDATE_TESTS:
        for node in all_nodes:
            if node.id not in nodes_by_id or node.id == target_node.id or node.id in connected_test_ids:
                continue
            if is_test_file_path(node.file_path) and _matches_naming_candidate(target_node.file_path, node.file_path):
                classification_reason = "Test path naming convention match only; no static import confirmed"
                test_count += 1
                candidates.append(
                    {
                        "priority": 6.5,
                        "kind": "candidate_test",
                        "source": "repository",
                        "file_path": node.file_path,
                        "start_line": 1,
                        "end_line": node.line_count or None,
                        "content": (
                            f"Candidate test {node.file_path} (naming match only; "
                            "no static import confirmed; not executed)"
                        ),
                        "relevance_score": None,
                        "retrieval_reason": classification_reason,
                        "confidence": "heuristic",
                        "metadata": {
                            "file_id": node.id,
                            "match_type": "naming_candidate",
                            "relationship": "classification_only",
                            "classification_reason": classification_reason,
                            "distance": None,
                            "executed": False,
                        },
                    }
                )
                if test_count >= MAX_CANDIDATE_TESTS:
                    break

    partial_nodes = sum(
        1 for n in nodes_by_id.values() if n.parser_status in {"partial", "syntax_error", "error"}
    )
    if partial_nodes > 0:
        warnings.append(
            f"{partial_nodes} file{'s' if partial_nodes != 1 else ''} in the architecture graph had partial parsing or syntax errors."
        )
    if target_node.parser_mode == "js_conservative":
        warnings.append(
            "Architecture relationships for JS/TS files use conservative regex parsing and may be incomplete."
        )
    if index.truncated:
        warnings.append("Repository index was truncated; dependency and candidate-test evidence may be incomplete.")

    return candidates


def _candidate_sort_key(cand: dict[str, Any]) -> tuple[float, str, int, str]:
    return (
        float(cand["priority"]),
        cand.get("file_path") or "",
        int(cand.get("start_line") or 0),
        str(cand["kind"]),
    )


def _dedupe_candidates(raw_candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen_keys: set[tuple[str, str | None, int | None, int | None, str]] = set()
    unique: list[dict[str, Any]] = []
    for cand in sorted(raw_candidates, key=_candidate_sort_key):
        key = (
            str(cand["kind"]),
            cand.get("file_path"),
            cand.get("start_line"),
            cand.get("end_line"),
            str(cand["content"]),
        )
        if key in seen_keys:
            continue
        seen_keys.add(key)
        unique.append(cand)
    return unique


def _try_add_candidate(
    cand: dict[str, Any],
    selected: list[dict[str, Any]],
    total_chars: int,
    max_evidence_items: int,
    max_context_chars: int,
    truncation_reasons: set[str],
) -> tuple[bool, int]:
    """Attempt to fit a single candidate within item and character budgets."""
    if len(selected) >= max_evidence_items:
        truncation_reasons.add("evidence_item_limit")
        return False, total_chars

    content = str(cand["content"])
    if cand["kind"] == "submitted_code":
        cap, by_ratio = _effective_submitted_code_cap(max_context_chars)
        content, clipped = _truncate_text(content, cap)
        if clipped:
            truncation_reasons.add("character_budget" if by_ratio else "item_character_limit")
            meta = dict(cand.get("metadata") or {})
            meta["truncated"] = True
            cand = {**cand, "content": content, "metadata": meta}
    else:
        content, clipped = _truncate_text(content, MAX_ITEM_CONTENT_CHARS)
        if clipped:
            truncation_reasons.add("item_character_limit")
            meta = dict(cand.get("metadata") or {})
            meta["truncated"] = True
            cand = {**cand, "content": content, "metadata": meta}

    remaining = max_context_chars - total_chars
    if remaining <= 0:
        truncation_reasons.add("character_budget")
        return False, total_chars

    if len(content) > remaining:
        if remaining < MIN_REMAINING_NON_SUBMITTED_CHARS and cand["kind"] != "submitted_code":
            truncation_reasons.add("character_budget")
            return False, total_chars
        content = content[:remaining]
        truncation_reasons.add("character_budget")
        meta = dict(cand.get("metadata") or {})
        meta["truncated"] = True
        cand = {**cand, "content": content, "metadata": meta}
    elif cand["content"] != content:
        cand = {**cand, "content": content}

    selected.append(cand)
    return True, total_chars + len(content)


def _select_evidence_balanced(
    raw_candidates: list[dict[str, Any]],
    *,
    max_evidence_items: int,
    max_context_chars: int,
    allocations: Mapping[str, int] | None = None,
    truncation_reasons: set[str],
) -> tuple[list[EvidenceItem], int]:
    """Two-pass deterministic category-aware selection with capacity redistribution."""
    deduped = _dedupe_candidates(raw_candidates)
    if not deduped:
        return [], 0

    budget_map = dict(DEFAULT_CATEGORY_ALLOCATIONS if allocations is None else allocations)
    by_category: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for cand in deduped:
        by_category[str(cand["kind"])].append(cand)

    selected: list[dict[str, Any]] = []
    remaining_pool: list[dict[str, Any]] = []
    total_chars = 0

    # Pass 1: Balanced per-category selection (never force nonexistent or irrelevant evidence).
    ordered_cats = list(CATEGORY_ORDER) + sorted(k for k in by_category if k not in CATEGORY_ORDER)
    for cat in ordered_cats:
        cat_items = by_category.get(cat, ())
        if not cat_items:
            continue
        quota = max(0, int(budget_map.get(cat, 0)))
        taken = 0
        for cand in cat_items:
            if taken < quota and len(selected) < max_evidence_items:
                added, total_chars = _try_add_candidate(
                    cand,
                    selected,
                    total_chars,
                    max_evidence_items,
                    max_context_chars,
                    truncation_reasons,
                )
                if added:
                    taken += 1
                    continue
                if total_chars >= max_context_chars:
                    # Global char budget exhausted; stop adding more items.
                    continue
            remaining_pool.append(cand)

    # Pass 2: Capacity redistribution for unused slots from smaller/unavailable categories.
    if remaining_pool:
        remaining_pool.sort(key=_candidate_sort_key)
        for cand in remaining_pool:
            if len(selected) >= max_evidence_items:
                truncation_reasons.add("evidence_item_limit")
                break
            _, total_chars = _try_add_candidate(
                cand,
                selected,
                total_chars,
                max_evidence_items,
                max_context_chars,
                truncation_reasons,
            )

    selected.sort(key=_candidate_sort_key)
    evidence: list[EvidenceItem] = []
    for idx, cand in enumerate(selected, start=1):
        evidence.append(
            EvidenceItem(
                id=f"E{idx}",
                kind=cand["kind"],
                source=cand["source"],
                file_path=cand.get("file_path"),
                start_line=cand.get("start_line"),
                end_line=cand.get("end_line"),
                content=cand["content"],
                relevance_score=cand.get("relevance_score"),
                retrieval_reason=cand["retrieval_reason"],
                confidence=cand["confidence"],
                metadata=cand.get("metadata") or {},
            )
        )
    return evidence, total_chars


def build_review_context(
    db: Session,
    *,
    analysis_id: int | None = None,
    code: str = "",
    language: str | None = None,
    file_path: str | None = None,
    query: str | None = None,
    max_evidence_items: int = DEFAULT_MAX_EVIDENCE_ITEMS,
    max_context_chars: int = DEFAULT_MAX_CONTEXT_CHARS,
    allow_semantic: bool = False,
    embedding_provider: EmbeddingProvider | None = None,
    category_allocations: Mapping[str, int] | None = None,
) -> ReviewContextResponse:
    """Assemble a deterministic, bounded, read-only evidence package for code review."""
    warnings: list[str] = []
    truncation_reasons: set[str] = set()

    has_raw_path = bool(file_path and file_path.strip())
    submitted_path, path_warn = normalize_submitted_path(file_path)
    if path_warn:
        warnings.append(path_warn)
        initial_path_status = "invalid"
    elif has_raw_path and submitted_path:
        initial_path_status = "unsupported"
    else:
        initial_path_status = "not_provided"

    resolved_lang = _detect_language_hint(submitted_path, language)
    symbol_names, search_tokens = _extract_submitted_identifiers(code, resolved_lang, submitted_path)
    raw_candidates: list[dict[str, Any]] = []

    # A. Submitted code (always distinct from verified repository source).
    if code and code.strip():
        line_count = len(code.split("\n"))
        raw_candidates.append(
            {
                "priority": 0.0,
                "kind": "submitted_code",
                "source": "submitted_code",
                "file_path": submitted_path,
                "start_line": 1,
                "end_line": line_count,
                "content": code,
                "relevance_score": None,
                "retrieval_reason": "User-submitted code snippet (unverified against repository)",
                "confidence": "submitted",
                "metadata": {"language": resolved_lang, "truncated": False},
            }
        )

    repository_indexed = False
    symbols_available = False
    architecture_available = False
    submitted_file_resolved = False
    resolved_file_id: int | None = None
    path_resolution_status = initial_path_status
    retrieval_mode = "none"
    fallback_reason: str | None = None
    semantic_calls_made = 0
    had_source_failure = False

    if analysis_id is not None:
        analysis = db.query(ProjectAnalysis).filter(ProjectAnalysis.id == analysis_id).first()
        if not analysis:
            raise ReviewContextAnalysisNotFoundError("Project analysis not found")

        index = (
            db.query(RepositoryIndex)
            .filter(RepositoryIndex.analysis_id == analysis_id)
            .first()
        )
        if not index:
            warnings.append("Repository is not indexed; returning submitted-code context only.")
        elif index.status == "failed":
            warnings.append("Repository index failed; returning submitted-code context only.")
        else:
            repository_indexed = True

            # Resolve submitted file node first (read-only) so downstream collectors know
            # whether submitted_path genuinely exists in this repository analysis.
            all_nodes: list[RepositoryFileNode] = []
            nodes_by_id: dict[int, RepositoryFileNode] = {}
            target_node: RepositoryFileNode | None = None
            try:
                (
                    architecture_available,
                    all_nodes,
                    nodes_by_id,
                    target_node,
                    submitted_file_resolved,
                    resolved_file_id,
                    path_resolution_status,
                ) = _resolve_architecture_node(
                    db, index.id, submitted_path, initial_path_status, warnings
                )
            except Exception:
                had_source_failure = True
                logger.exception("Architecture node resolution failed for analysis_id=%s", analysis_id)
                warnings.append("Dependency and test evidence could not be loaded due to an internal error.")

            # B. Materialized symbol definitions (only treat submitted_path as exact match
            # when it isn't invalid).
            try:
                symbols_available, sym_items = _collect_symbol_evidence(
                    db,
                    analysis_id,
                    index.id,
                    submitted_path if submitted_file_resolved else None,
                    symbol_names,
                    search_tokens,
                    warnings,
                )
                raw_candidates.extend(sym_items)
            except Exception:
                had_source_failure = True
                logger.exception("Symbol evidence collection failed for analysis_id=%s", analysis_id)
                warnings.append("Symbol evidence could not be loaded due to an internal error.")

            # C. Relevant repository chunks (lexical by default; exact call accounting when opt-in).
            retrieval_query = _build_retrieval_query(query, submitted_path, search_tokens)
            try:
                retrieval_mode, fallback_reason, semantic_calls_made, ret_trunc, ret_items = (
                    _collect_retrieval_evidence(
                        db,
                        analysis_id,
                        retrieval_query,
                        submitted_path,
                        submitted_file_resolved,
                        allow_semantic,
                        embedding_provider,
                        warnings,
                    )
                )
                if ret_trunc:
                    truncation_reasons.add("retrieval_limit")
                raw_candidates.extend(ret_items)
            except ValueError:
                retrieval_mode = "none"
                fallback_reason = "unsearchable_query"
                warnings.append("Retrieval query contained no searchable terms; chunk retrieval skipped.")
            except (RepositoryIndexNotFoundError, RepositoryIndexNotReadyError) as exc:
                retrieval_mode = "unavailable"
                warnings.append(str(exc))
            except Exception:
                had_source_failure = True
                retrieval_mode = "unavailable"
                logger.exception("Retrieval evidence collection failed for analysis_id=%s", analysis_id)
                warnings.append("Repository chunk retrieval failed due to an internal error.")

            # D + E. Materialized architecture dependencies, dependents, and candidate tests
            if architecture_available and target_node is not None:
                try:
                    arch_items = _collect_architecture_and_test_evidence(
                        db, index, all_nodes, nodes_by_id, target_node, warnings
                    )
                    raw_candidates.extend(arch_items)
                except Exception:
                    had_source_failure = True
                    logger.exception("Architecture evidence collection failed for analysis_id=%s", analysis_id)
                    warnings.append("Dependency and test evidence could not be loaded due to an internal error.")

    evidence, total_chars = _select_evidence_balanced(
        raw_candidates,
        max_evidence_items=max_evidence_items,
        max_context_chars=max_context_chars,
        allocations=category_allocations,
        truncation_reasons=truncation_reasons,
    )

    ordered_reasons = [r for r in TRUNCATION_REASON_ORDER if r in truncation_reasons]
    truncated = bool(ordered_reasons)
    if truncated:
        warnings.append(
            f"Evidence package was truncated ({', '.join(ordered_reasons)}) to stay within configured context budgets."
        )
    if repository_indexed:
        warnings.append(STATIC_BOUNDARY_WARNING)

    dedup_warnings = list(dict.fromkeys(warnings))
    counts_by_kind = dict(sorted(Counter(e.kind for e in evidence).items()))

    if not evidence:
        status = "empty"
    elif not repository_indexed:
        status = "submitted_only"
    elif had_source_failure or not symbols_available or not architecture_available or retrieval_mode == "unavailable":
        status = "partial"
    else:
        status = "ready"

    summary = ReviewContextSummary(
        repository_indexed=repository_indexed,
        symbols_available=symbols_available,
        architecture_available=architecture_available,
        submitted_file_resolved=submitted_file_resolved,
        resolved_file_id=resolved_file_id,
        path_resolution_status=path_resolution_status,
        retrieval_mode=retrieval_mode,
        evidence_count=len(evidence),
        counts_by_kind=counts_by_kind,
        context_chars=total_chars,
        max_context_chars=max_context_chars,
        truncated=truncated,
        truncation_reasons=ordered_reasons,
        fallback_reason=fallback_reason,
        semantic_calls_made=semantic_calls_made,
    )

    return ReviewContextResponse(
        analysis_id=analysis_id,
        status=status,
        submitted_file=submitted_path,
        evidence=evidence,
        context_summary=summary,
        warnings=dedup_warnings,
    )
