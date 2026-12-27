"""Symbol-Aware Code Intelligence service.

Provides:
  1. Conservative symbol extraction from stored indexed chunks (zero arbitrary
     filesystem reads, zero code execution):
     - Python: stdlib `ast` (functions, async functions, classes, methods,
       async methods, nested definitions, __all__-aware export flag).
     - JS/TS: conservative single-pass comment/string-scrubbed regex (named
       function declarations, class declarations, exported functions/classes,
       arrow/function variables ONLY when assigned a function expression).
       Explicitly NOT a full AST parser.
  2. Persistent SQLite symbol indexing (`repository_symbol_indexes` metadata +
     `repository_symbols` rows) distinguishing not-built, ready, empty (0
     symbols), version mismatch, and failed states reliably.
  3. Deterministic repository-scoped ranked symbol search with SQL CASE + LIMIT.
  4. Conservative scope-aware static reference detection:
     - Python: AST scope walker tracking imports/aliases and local shadowing.
       Excludes own definition and classifies `definition`,
       `exact_syntactic_reference`, `possible_attribute_reference`, or
       `unresolved` without inventing type-resolved references.
     - JS/TS: explicitly reported as `unsupported` (definition only).
"""
from __future__ import annotations

import ast
import re
from collections import Counter
from typing import Sequence

from sqlalchemy import case
from sqlalchemy.orm import Session

from models.repository_architecture import (
    RepositoryDependencyEdge,
    RepositoryFileNode,
)
from models.repository_index import RepositoryIndex
from models.repository_symbol import (
    SYMBOL_INDEX_VERSION,
    RepositorySymbol,
    RepositorySymbolIndex,
    SymbolIndexStatusResponse,
    SymbolReferenceItem,
    SymbolReferencesResponse,
    SymbolSearchItem,
    SymbolSearchResponse,
)
from services.repository_architecture_service import (
    JS_TS_LANGUAGES,
    PYTHON_LANGUAGES,
    _is_safe_relative_path,
    _line_number_at,
    _reassemble_files_from_chunks,
    _resolve_python_import,
    _scan_js_preserve_lines,
    ensure_architecture_for_analysis,
)

DEFAULT_SEARCH_LIMIT = 25
MAX_SEARCH_LIMIT = 100
MAX_REFERENCES_RETURNED = 200
MAX_CONTEXT_SNIPPET = 180

# Conservative JS/TS extraction patterns (NOT a full AST parser).
# Matches top-level or line-leading declarations AND multiple semicolon-separated
# declarations on one line.
JS_CLASS_DECL_RE = re.compile(
    r"(?:^|[\n;])[ \t]*(export[ \t]+(?:default[ \t]+)?)?class[ \t]+([A-Za-z_$][A-Za-z0-9_$]*)\b",
)
JS_FUNC_DECL_RE = re.compile(
    r"(?:^|[\n;])[ \t]*(export[ \t]+(?:default[ \t]+)?)?(async[ \t]+)?function[ \t]*\*?[ \t]*([A-Za-z_$][A-Za-z0-9_$]*)[ \t]*\(",
)
JS_VAR_ARROW_RE = re.compile(
    r"(?:^|[\n;])[ \t]*(export[ \t]+)?(?:const|let|var)[ \t]+([A-Za-z_$][A-Za-z0-9_$]*)[ \t]*=[ \t]*(async[ \t]+)?(?:\([^)]*\)|[A-Za-z_$][A-Za-z0-9_$]*)[ \t]*=>",
)
JS_VAR_FUNC_EXPR_RE = re.compile(
    r"(?:^|[\n;])[ \t]*(export[ \t]+)?(?:const|let|var)[ \t]+([A-Za-z_$][A-Za-z0-9_$]*)[ \t]*=[ \t]*(async[ \t]+)?function[ \t]*\*?[ \t]*[A-Za-z_$0-9]*[ \t]*\(",
)
JS_EXPORT_DEFAULT_IDENT_RE = re.compile(
    r"(?:^|[\n;])[ \t]*export[ \t]+default[ \t]+([A-Za-z_$][A-Za-z0-9_$]*)[ \t]*(?:;|$|\n)",
)
JS_EXPORT_NAMED_LIST_RE = re.compile(
    r"(?:^|[\n;])[ \t]*export[ \t]*\{([^}]+)\}[ \t]*(?!from\b)(?:;|$|\n)",
)
JS_IDENT_RE = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")
JS_EXPORT_KEYWORDS = {"function", "class", "async", "const", "let", "var", "new", "true", "false", "null"}

JS_SYMBOL_LIMITATION = (
    "JavaScript/TypeScript symbol extraction uses conservative regex after single-pass "
    "comment and string masking (not a full AST parser). Object methods, anonymous "
    "default exports, computed names, TypeScript interfaces/types, and complex "
    "re-exports are not extracted."
)
JS_REF_UNSUPPORTED_WARNING = (
    "Scope-aware JavaScript/TypeScript reference resolution is not supported without "
    "a full JS/TS parser. Only the definition metadata is returned to avoid false positives."
)
STATIC_ANALYSIS_LIMITATION = (
    "Static symbol and reference analysis cannot prove runtime behavior, dynamic dispatch, "
    "monkey-patching, or reflection."
)


class SymbolNotFoundError(LookupError):
    """Raised when the requested symbol does not exist for the analysis."""


def _scrub_js_for_symbols(content: str) -> str:
    """Single-pass JS/TS comment and string scrubber preserving exact line numbers."""
    return _scan_js_preserve_lines(content, mask_strings=True)


def _extract_python_all(tree: ast.Module) -> set[str] | None:
    """Extract literal __all__ export names when statically defined."""
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "__all__":
                    if isinstance(node.value, (ast.List, ast.Tuple, ast.Set)):
                        return {
                            elt.value
                            for elt in node.value.elts
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                        }
    return None


def extract_python_symbols(content: str) -> tuple[str, list[dict]]:
    """Extract Python symbols via stdlib ast (top-level, methods, nested defs)."""
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return "syntax_error", []

    explicit_all = _extract_python_all(tree)
    symbols: list[dict] = []

    def visit_body(
        stmts: list[ast.stmt],
        parent_stack: list[tuple[str, str]],
    ) -> None:
        parent_name = parent_stack[-1][0] if parent_stack else None
        parent_kind = parent_stack[-1][1] if parent_stack else None
        is_top_level = not parent_stack

        for stmt in stmts:
            if isinstance(stmt, ast.ClassDef):
                qual = ".".join([p[0] for p in parent_stack] + [stmt.name])
                if is_top_level:
                    is_exported = (
                        stmt.name in explicit_all
                        if explicit_all is not None
                        else not stmt.name.startswith("_")
                    )
                else:
                    is_exported = False
                symbols.append(
                    {
                        "name": stmt.name,
                        "kind": "class",
                        "start_line": int(stmt.lineno),
                        "end_line": int(stmt.end_lineno) if getattr(stmt, "end_lineno", None) else None,
                        "parent_name": parent_name,
                        "qualified_name": qual,
                        "is_exported": is_exported,
                        "confidence": "high",
                        "parser_mode": "python_ast",
                        "parser_status": "ok",
                    }
                )
                visit_body(stmt.body, parent_stack + [(stmt.name, "class")])
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                is_async = isinstance(stmt, ast.AsyncFunctionDef)
                if parent_kind == "class":
                    kind = "async_method" if is_async else "method"
                else:
                    kind = "async_function" if is_async else "function"
                qual = ".".join([p[0] for p in parent_stack] + [stmt.name])
                if is_top_level:
                    is_exported = (
                        stmt.name in explicit_all
                        if explicit_all is not None
                        else not stmt.name.startswith("_")
                    )
                else:
                    is_exported = False
                symbols.append(
                    {
                        "name": stmt.name,
                        "kind": kind,
                        "start_line": int(stmt.lineno),
                        "end_line": int(stmt.end_lineno) if getattr(stmt, "end_lineno", None) else None,
                        "parent_name": parent_name,
                        "qualified_name": qual,
                        "is_exported": is_exported,
                        "confidence": "high",
                        "parser_mode": "python_ast",
                        "parser_status": "ok",
                    }
                )
                visit_body(stmt.body, parent_stack + [(stmt.name, kind)])

    visit_body(tree.body, [])
    return "ok", symbols


def extract_js_ts_symbols(content: str) -> tuple[str, list[dict]]:
    """Conservative JS/TS symbol extractor (NOT a full AST parser).

    Extracts only named functions, classes, arrow functions, and variables
    assigned a function expression. Plain non-function constants, object
    methods, and anonymous default exports are excluded.
    """
    cleaned = _scrub_js_for_symbols(content)
    symbols: list[dict] = []
    seen: set[tuple[str, str, int]] = set()

    def _add(name: str, kind: str, match_start: int, match_text: str, exported: bool) -> None:
        # Advance past leading ';' or '\n' delimiter to exact declaration line.
        stripped = match_text.lstrip(";\n")
        prefix_len = len(match_text) - len(stripped)
        line = _line_number_at(cleaned, match_start + prefix_len)
        key = (name, kind, line)
        if key in seen:
            return
        seen.add(key)
        symbols.append(
            {
                "name": name,
                "kind": kind,
                "start_line": line,
                "end_line": None,
                "parent_name": None,
                "qualified_name": name,
                "is_exported": exported,
                "confidence": "conservative",
                "parser_mode": "js_conservative",
                "parser_status": "ok",
            }
        )

    for m in JS_CLASS_DECL_RE.finditer(cleaned):
        _add(m.group(2), "class", m.start(), m.group(0), bool(m.group(1)))

    for m in JS_FUNC_DECL_RE.finditer(cleaned):
        kind = "async_function" if m.group(2) else "function"
        _add(m.group(3), kind, m.start(), m.group(0), bool(m.group(1)))

    for m in JS_VAR_ARROW_RE.finditer(cleaned):
        kind = "async_arrow_function" if m.group(3) else "arrow_function"
        _add(m.group(2), kind, m.start(), m.group(0), bool(m.group(1)))

    for m in JS_VAR_FUNC_EXPR_RE.finditer(cleaned):
        kind = "async_function" if m.group(3) else "function"
        _add(m.group(2), kind, m.start(), m.group(0), bool(m.group(1)))

    # Conservative post-pass for separate export statements (no duplicate records).
    exported_names: set[str] = set()
    for m in JS_EXPORT_DEFAULT_IDENT_RE.finditer(cleaned):
        ident = m.group(1)
        if ident not in JS_EXPORT_KEYWORDS:
            exported_names.add(ident)
    for m in JS_EXPORT_NAMED_LIST_RE.finditer(cleaned):
        spec_list = m.group(1)
        # Skip trailing `from '...'` re-exports even if whitespace precedes `from`.
        after = cleaned[m.end():].lstrip()
        if after.startswith("from ") or after.startswith("from'") or after.startswith('from"'):
            continue
        for raw_item in spec_list.split(","):
            item = raw_item.strip()
            if not item:
                continue
            local_name = re.split(r"\s+as\s+", item, maxsplit=1)[0].strip()
            if JS_IDENT_RE.match(local_name) and local_name not in JS_EXPORT_KEYWORDS:
                exported_names.add(local_name)

    if exported_names:
        for sym in symbols:
            if not sym["is_exported"] and sym["name"] in exported_names:
                sym["is_exported"] = True

    symbols.sort(key=lambda s: (s["start_line"], s["name"], s["kind"]))
    return "ok", symbols


def delete_symbols_for_index(db: Session, index_id: int, *, include_meta: bool = True) -> None:
    """Remove all symbol rows (and optionally index metadata) for a repository index."""
    db.query(RepositorySymbol).filter(
        RepositorySymbol.index_id == index_id
    ).delete(synchronize_session=False)
    if include_meta:
        db.query(RepositorySymbolIndex).filter(
            RepositorySymbolIndex.index_id == index_id
        ).delete(synchronize_session="evaluate")


def _upsert_symbol_index_meta(
    db: Session,
    index_record: RepositoryIndex,
    *,
    status: str,
    total_symbols: int,
    indexed_files: int,
    error_message: str | None = None,
) -> RepositorySymbolIndex:
    meta = (
        db.query(RepositorySymbolIndex)
        .filter(RepositorySymbolIndex.index_id == index_record.id)
        .first()
    )
    if meta is None:
        meta = RepositorySymbolIndex(
            analysis_id=index_record.analysis_id,
            index_id=index_record.id,
            symbol_index_version=SYMBOL_INDEX_VERSION,
            status=status,
            total_symbols=total_symbols,
            indexed_files=indexed_files,
            error_message=error_message[:512] if error_message else None,
        )
        db.add(meta)
    else:
        meta.analysis_id = index_record.analysis_id
        meta.symbol_index_version = SYMBOL_INDEX_VERSION
        meta.status = status
        meta.total_symbols = total_symbols
        meta.indexed_files = indexed_files
        meta.error_message = error_message[:512] if error_message else None
    db.flush()
    return meta


def build_symbols_for_index(
    db: Session,
    index_record: RepositoryIndex,
    file_entries: Sequence[tuple[str, str, str, int | None]] | None = None,
) -> dict[str, int]:
    """Extract and persist symbols + explicit lifecycle metadata for an index.

    Replaces any prior symbol rows for `index_record.id` cleanly. Caller is
    responsible for commit/rollback so failures never leave partial data.
    """
    delete_symbols_for_index(db, index_record.id, include_meta=False)

    if index_record.status != "ready":
        db.flush()
        return {"files": 0, "symbols": 0}

    file_nodes = (
        db.query(RepositoryFileNode)
        .filter(RepositoryFileNode.index_id == index_record.id)
        .all()
    )
    node_id_by_path = {
        n.file_path: n.id for n in file_nodes if _is_safe_relative_path(n.file_path)
    }
    if not node_id_by_path:
        _upsert_symbol_index_meta(
            db, index_record, status="empty", total_symbols=0, indexed_files=0
        )
        return {"files": 0, "symbols": 0}

    entries = (
        list(file_entries)
        if file_entries is not None
        else _reassemble_files_from_chunks(db, index_record.id)
    )

    symbol_rows: list[RepositorySymbol] = []
    seen_identities: set[tuple[int, str, str, int]] = set()
    files_analyzed = 0

    for file_path, language, content, _ in entries:
        if not _is_safe_relative_path(file_path):
            continue
        file_id = node_id_by_path.get(file_path)
        if file_id is None:
            continue

        if language in PYTHON_LANGUAGES:
            _, extracted = extract_python_symbols(content)
            files_analyzed += 1
        elif language in JS_TS_LANGUAGES:
            _, extracted = extract_js_ts_symbols(content)
            files_analyzed += 1
        else:
            continue

        for sym in extracted:
            ident = (file_id, sym["qualified_name"][:512], sym["kind"][:48], sym["start_line"])
            if ident in seen_identities:
                continue
            seen_identities.add(ident)
            symbol_rows.append(
                RepositorySymbol(
                    analysis_id=index_record.analysis_id,
                    index_id=index_record.id,
                    file_id=file_id,
                    file_path=file_path[:1024],
                    name=sym["name"][:255],
                    name_lower=sym["name"].lower()[:255],
                    kind=sym["kind"][:48],
                    language=language[:64],
                    start_line=sym["start_line"],
                    end_line=sym["end_line"],
                    parent_name=sym["parent_name"][:255] if sym["parent_name"] else None,
                    qualified_name=sym["qualified_name"][:512],
                    is_exported=sym["is_exported"],
                    confidence=sym["confidence"],
                    parser_mode=sym["parser_mode"],
                    parser_status=sym["parser_status"],
                    symbol_index_version=SYMBOL_INDEX_VERSION,
                )
            )

    if symbol_rows:
        db.add_all(symbol_rows)
    meta_status = "ready" if symbol_rows else "empty"
    _upsert_symbol_index_meta(
        db,
        index_record,
        status=meta_status,
        total_symbols=len(symbol_rows),
        indexed_files=files_analyzed,
    )
    return {"files": files_analyzed, "symbols": len(symbol_rows)}


def ensure_symbols_for_analysis(db: Session, analysis_id: int) -> RepositoryIndex:
    """Ensure symbol index metadata matches SYMBOL_INDEX_VERSION.

    Uses `repository_symbol_indexes` (NOT row presence in `repository_symbols`)
    so a legitimately empty zero-symbol repository is never repeatedly rebuilt.
    """
    _, index = ensure_architecture_for_analysis(db, analysis_id)
    if index.status == "ready":
        meta = (
            db.query(RepositorySymbolIndex)
            .filter(RepositorySymbolIndex.index_id == index.id)
            .first()
        )
        needs_build = (
            meta is None
            or meta.symbol_index_version != SYMBOL_INDEX_VERSION
        )
        if needs_build:
            try:
                build_symbols_for_index(db, index)
                db.commit()
            except Exception:
                db.rollback()
                raise
    return index


def rebuild_symbols_for_analysis(db: Session, analysis_id: int) -> SymbolIndexStatusResponse:
    """Explicitly rebuild symbol index from stored chunks (zero filesystem reads).

    Rolls back cleanly on error so any previously usable symbol index remains intact.
    """
    _, index = ensure_architecture_for_analysis(db, analysis_id)
    try:
        build_symbols_for_index(db, index)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return get_symbol_index_status(db, analysis_id, auto_backfill=False)


def get_symbol_index_status(
    db: Session,
    analysis_id: int,
    auto_backfill: bool = True,
) -> SymbolIndexStatusResponse:
    if auto_backfill:
        index = ensure_symbols_for_analysis(db, analysis_id)
    else:
        _, index = ensure_architecture_for_analysis(db, analysis_id)

    meta = (
        db.query(RepositorySymbolIndex)
        .filter(
            RepositorySymbolIndex.analysis_id == analysis_id,
            RepositorySymbolIndex.index_id == index.id,
        )
        .first()
    )
    rows = (
        db.query(RepositorySymbol)
        .filter(
            RepositorySymbol.analysis_id == analysis_id,
            RepositorySymbol.index_id == index.id,
        )
        .all()
    )
    by_lang: Counter[str] = Counter()
    by_kind: Counter[str] = Counter()
    by_conf: Counter[str] = Counter()
    file_ids: set[int] = set()
    for r in rows:
        by_lang[r.language] += 1
        by_kind[r.kind] += 1
        by_conf[r.confidence] += 1
        file_ids.add(r.file_id)

    limitations: list[str] = [STATIC_ANALYSIS_LIMITATION]
    if any(lang in JS_TS_LANGUAGES for lang in by_lang):
        limitations.append(JS_SYMBOL_LIMITATION)
        limitations.append(JS_REF_UNSUPPORTED_WARNING)

    if meta is not None and meta.symbol_index_version == SYMBOL_INDEX_VERSION:
        status = meta.status
    elif rows:
        status = "ready"
    else:
        status = "not_built"

    return SymbolIndexStatusResponse(
        analysis_id=analysis_id,
        index_id=index.id,
        symbol_index_version=meta.symbol_index_version if meta else SYMBOL_INDEX_VERSION,
        status=status,
        total_symbols=len(rows),
        indexed_files=meta.indexed_files if meta else len(file_ids),
        by_language=dict(sorted(by_lang.items(), key=lambda x: (-x[1], x[0]))),
        by_kind=dict(sorted(by_kind.items(), key=lambda x: (-x[1], x[0]))),
        by_confidence=dict(sorted(by_conf.items(), key=lambda x: (-x[1], x[0]))),
        limitations=limitations,
    )


def _row_to_item(row: RepositorySymbol, match_type: str = "exact") -> SymbolSearchItem:
    return SymbolSearchItem(
        symbol_id=row.id,
        analysis_id=row.analysis_id,
        file_id=row.file_id,
        file_path=row.file_path,
        name=row.name,
        kind=row.kind,
        language=row.language,
        start_line=row.start_line,
        end_line=row.end_line,
        parent_name=row.parent_name,
        qualified_name=row.qualified_name,
        is_exported=row.is_exported,
        confidence=row.confidence,
        parser_mode=row.parser_mode,
        parser_status=row.parser_status,
        match_type=match_type,
    )


def search_symbols(
    db: Session,
    analysis_id: int,
    query: str,
    language: str | None = None,
    kind: str | None = None,
    limit: int = DEFAULT_SEARCH_LIMIT,
) -> SymbolSearchResponse:
    """Deterministic, repository-scoped symbol search ranked and bounded in SQL."""
    clean_q = (query or "").strip()
    if not clean_q:
        raise ValueError("Search query must not be empty")
    if limit < 1 or limit > MAX_SEARCH_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_SEARCH_LIMIT}")

    index = ensure_symbols_for_analysis(db, analysis_id)

    db_q = db.query(RepositorySymbol).filter(
        RepositorySymbol.analysis_id == analysis_id,
        RepositorySymbol.index_id == index.id,
    )
    clean_lang = language.strip().lower() if language and language.strip() else None
    clean_kind = kind.strip().lower() if kind and kind.strip() else None
    if clean_lang:
        db_q = db_q.filter(RepositorySymbol.language == clean_lang)
    if clean_kind:
        db_q = db_q.filter(RepositorySymbol.kind == clean_kind)

    q_lower = clean_q.lower()
    escaped = q_lower.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    filtered_q = db_q.filter(RepositorySymbol.name_lower.like(f"%{escaped}%", escape="\\"))

    total_matches = filtered_q.count()
    rank_expr = case(
        (RepositorySymbol.name == clean_q, 0),
        (RepositorySymbol.name_lower == q_lower, 1),
        (RepositorySymbol.name_lower.like(f"{escaped}%", escape="\\"), 2),
        else_=3,
    )
    rows = (
        filtered_q.order_by(
            rank_expr.asc(),
            RepositorySymbol.file_path.asc(),
            RepositorySymbol.start_line.asc(),
            RepositorySymbol.id.asc(),
        )
        .limit(limit)
        .all()
    )

    results: list[SymbolSearchItem] = []
    for row in rows:
        if row.name == clean_q:
            match_type = "exact"
        elif row.name_lower == q_lower:
            match_type = "exact_ci"
        elif row.name_lower.startswith(q_lower):
            match_type = "prefix"
        else:
            match_type = "partial"
        results.append(_row_to_item(row, match_type))

    warnings: list[str] = []
    if any(r.language in JS_TS_LANGUAGES for r in results):
        warnings.append(JS_SYMBOL_LIMITATION)

    return SymbolSearchResponse(
        analysis_id=analysis_id,
        query=clean_q,
        total_matches=total_matches,
        returned_count=len(results),
        limit=limit,
        language_filter=clean_lang,
        kind_filter=clean_kind,
        results=results,
        warnings=warnings,
    )


def _line_snippet(lines: list[str], line_num: int) -> str | None:
    if 1 <= line_num <= len(lines):
        text = lines[line_num - 1].strip()
        if len(text) > MAX_CONTEXT_SNIPPET:
            return text[:MAX_CONTEXT_SNIPPET] + "…"
        return text
    return None


def _collect_local_bindings(body: list[ast.stmt], args: ast.arguments | None = None) -> set[str]:
    """Collect parameter and local binding names introduced directly in a scope."""
    bound: set[str] = set()
    if args is not None:
        for arg in (
            list(args.posonlyargs)
            + list(args.args)
            + list(args.kwonlyargs)
            + ([args.vararg] if args.vararg else [])
            + ([args.kwarg] if args.kwarg else [])
        ):
            bound.add(arg.arg)

    def _collect_target(target: ast.AST) -> None:
        if isinstance(target, ast.Name):
            bound.add(target.id)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for elt in target.elts:
                _collect_target(elt)
        elif isinstance(target, ast.Starred):
            _collect_target(target.value)

    def _walk_stmt(stmt: ast.stmt) -> None:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(stmt.name)
            return  # do not leak inner scope bindings upward
        if isinstance(stmt, ast.Assign):
            for t in stmt.targets:
                _collect_target(t)
        elif isinstance(stmt, ast.AnnAssign):
            _collect_target(stmt.target)
        elif isinstance(stmt, (ast.For, ast.AsyncFor)):
            _collect_target(stmt.target)
            for s in stmt.body + stmt.orelse:
                _walk_stmt(s)
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            for item in stmt.items:
                if item.optional_vars is not None:
                    _collect_target(item.optional_vars)
            for s in stmt.body:
                _walk_stmt(s)
        elif isinstance(stmt, ast.If):
            for s in stmt.body + stmt.orelse:
                _walk_stmt(s)
        elif isinstance(stmt, ast.Try):
            for s in stmt.body + stmt.orelse + stmt.finalbody:
                _walk_stmt(s)
            for h in stmt.handlers:
                if h.name:
                    bound.add(h.name)
                for s in h.body:
                    _walk_stmt(s)
        elif isinstance(stmt, ast.Import):
            for alias in stmt.names:
                bound.add((alias.asname or alias.name.split(".")[0]))
        elif isinstance(stmt, ast.ImportFrom):
            for alias in stmt.names:
                if alias.name != "*":
                    bound.add(alias.asname or alias.name)
        elif isinstance(stmt, ast.NamedExpr):
            _collect_target(stmt.target)

    for st in body:
        _walk_stmt(st)
    return bound


def _extract_python_import_bindings_for_target(
    tree: ast.Module,
    source_path: str,
    target_path: str,
    target_name: str,
    all_paths: set[str],
) -> tuple[set[str], dict[str, str], bool]:
    """Return exact local names imported from `target_path` for `target_name`.

    Returns (exact_names, alias_reason_map, has_wildcard_from_target).
    """
    exact_names: set[str] = set()
    alias_reasons: dict[str, str] = {}
    has_wildcard = False

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imp_dict = {
                "module": node.module or "",
                "level": int(node.level or 0),
                "names": [a.name for a in node.names if a.name != "*"],
            }
            resolved = _resolve_python_import(source_path, imp_dict, all_paths)
            if resolved != target_path:
                continue
            for alias in node.names:
                if alias.name == "*":
                    has_wildcard = True
                elif alias.name == target_name:
                    local_name = alias.asname or alias.name
                    exact_names.add(local_name)
                    if alias.asname and alias.asname != alias.name:
                        alias_reasons[local_name] = (
                            f"Imported as alias '{local_name}' from {target_path}"
                        )
                    else:
                        alias_reasons[local_name] = f"Imported directly from {target_path}"
    return exact_names, alias_reasons, has_wildcard


def find_symbol_references(
    db: Session,
    analysis_id: int,
    symbol_id: int,
) -> SymbolReferencesResponse:
    """Conservatively find definition and static references for a symbol.

    Python: scope-aware AST scan tracking exact import/alias bindings and
    downgrading shadowed, wildcard, or unimported matches to `unresolved`.
    JS/TS: returns explicit `unsupported` status (definition only).
    """
    index = ensure_symbols_for_analysis(db, analysis_id)

    symbol = (
        db.query(RepositorySymbol)
        .filter(
            RepositorySymbol.id == symbol_id,
            RepositorySymbol.analysis_id == analysis_id,
            RepositorySymbol.index_id == index.id,
        )
        .first()
    )
    if symbol is None:
        raise SymbolNotFoundError("Symbol not found for this repository analysis")

    sym_item = _row_to_item(symbol, match_type="exact")
    references: list[SymbolReferenceItem] = [
        SymbolReferenceItem(
            classification="definition",
            file_id=symbol.file_id,
            file_path=symbol.file_path,
            line=symbol.start_line,
            column=None,
            context=None,
            reason=f"{symbol.kind} definition of {symbol.qualified_name}",
        )
    ]
    warnings: list[str] = [STATIC_ANALYSIS_LIMITATION]

    if symbol.language in JS_TS_LANGUAGES:
        warnings.append(JS_REF_UNSUPPORTED_WARNING)
        counts = Counter(r.classification for r in references)
        return SymbolReferencesResponse(
            analysis_id=analysis_id,
            symbol=sym_item,
            support_status="unsupported",
            total_references=0,
            counts_by_classification=dict(counts),
            references=references,
            truncated=False,
            warnings=warnings,
        )

    if symbol.language not in PYTHON_LANGUAGES:
        warnings.append(f"Static reference detection is not supported for language '{symbol.language}'.")
        counts = Counter(r.classification for r in references)
        return SymbolReferencesResponse(
            analysis_id=analysis_id,
            symbol=sym_item,
            support_status="unsupported",
            total_references=0,
            counts_by_classification=dict(counts),
            references=references,
            truncated=False,
            warnings=warnings,
        )

    file_nodes = (
        db.query(RepositoryFileNode)
        .filter(RepositoryFileNode.index_id == index.id)
        .all()
    )
    node_id_by_path = {n.file_path: n.id for n in file_nodes}
    all_paths = set(node_id_by_path.keys())
    # Restrict full-AST import check to files that actually have an edge to symbol.file_id OR are symbol.file_id
    # (other files only get checked for possible_attribute / unresolved matches).
    entries = _reassemble_files_from_chunks(db, index.id)
    target_name = symbol.name
    is_method = symbol.kind in {"method", "async_method"}
    is_top_level = symbol.parent_name is None
    truncated = False
    syntax_error_files = 0
    found_refs: list[SymbolReferenceItem] = []

    for file_path, language, content, _ in entries:
        if language not in PYTHON_LANGUAGES or not _is_safe_relative_path(file_path):
            continue
        file_id = node_id_by_path.get(file_path)
        if file_id is None:
            continue
        lines = content.splitlines()
        if file_id == symbol.file_id:
            references[0].context = _line_snippet(lines, symbol.start_line)

        try:
            tree = ast.parse(content)
        except SyntaxError:
            syntax_error_files += 1
            continue

        is_same_file = file_id == symbol.file_id
        exact_names: set[str] = set()
        alias_reasons: dict[str, str] = {}
        has_wildcard = False
        if is_same_file and is_top_level:
            exact_names.add(target_name)
            alias_reasons[target_name] = "Direct identifier reference in defining file"
        elif not is_same_file and is_top_level and not is_method:
            exact_names, alias_reasons, has_wildcard = _extract_python_import_bindings_for_target(
                tree, file_path, symbol.file_path, target_name, all_paths
            )

        # Scope-aware AST traversal to flag local variable/parameter/nested-def shadowing.
        def _record_name(node: ast.Name, shadowed: bool) -> None:
            ln = int(getattr(node, "lineno", 0))
            if ln <= 0:
                return
            if is_same_file and ln == symbol.start_line and isinstance(node.ctx, ast.Store):
                return
            if node.id in exact_names:
                if shadowed:
                    cls = "unresolved"
                    reason = f"Identifier '{node.id}' is shadowed by a local binding in an enclosing scope"
                else:
                    cls = "exact_syntactic_reference"
                    reason = alias_reasons.get(node.id, "Syntactic identifier reference")
            elif node.id == target_name:
                if has_wildcard:
                    cls = "unresolved"
                    reason = f"Wildcard import from {symbol.file_path} does not prove binding for '{target_name}'"
                elif is_same_file and not is_top_level and not is_method:
                    cls = "unresolved"
                    reason = f"Nested symbol '{symbol.qualified_name}' shares name with identifier; scope not guaranteed"
                else:
                    cls = "unresolved"
                    reason = (
                        f"Matching identifier '{target_name}' found without a confirmed import "
                        f"from {symbol.file_path}"
                    )
            else:
                return

            found_refs.append(
                SymbolReferenceItem(
                    classification=cls,
                    file_id=file_id,
                    file_path=file_path,
                    line=ln,
                    column=int(getattr(node, "col_offset", 0)),
                    context=_line_snippet(lines, ln),
                    reason=reason,
                )
            )

        def _visit_node(node: ast.AST, shadowed_names: set[str]) -> None:
            if isinstance(node, ast.Name):
                _record_name(node, node.id in shadowed_names)
                return
            if isinstance(node, ast.Attribute):
                if node.attr == target_name:
                    ln = int(getattr(node, "lineno", 0))
                    if ln > 0:
                        found_refs.append(
                            SymbolReferenceItem(
                                classification="possible_attribute_reference",
                                file_id=file_id,
                                file_path=file_path,
                                line=ln,
                                column=int(getattr(node, "col_offset", 0)),
                                context=_line_snippet(lines, ln),
                                reason="Attribute match by name only; receiver type is not resolved statically",
                            )
                        )
                _visit_node(node.value, shadowed_names)
                return

            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # Decorators and default values are evaluated in the OUTER scope!
                for dec in node.decorator_list:
                    _visit_node(dec, shadowed_names)
                for default in list(node.args.defaults) + [d for d in node.args.kw_defaults if d]:
                    _visit_node(default, shadowed_names)
                if node.returns:
                    _visit_node(node.returns, shadowed_names)
                for arg in (
                    list(node.args.posonlyargs)
                    + list(node.args.args)
                    + list(node.args.kwonlyargs)
                    + ([node.args.vararg] if node.args.vararg else [])
                    + ([node.args.kwarg] if node.args.kwarg else [])
                ):
                    if arg.annotation:
                        _visit_node(arg.annotation, shadowed_names)
                inner_bound = _collect_local_bindings(node.body, node.args)
                next_shadowed = set(shadowed_names)
                for name in exact_names:
                    if name in inner_bound:
                        next_shadowed.add(name)
                for st in node.body:
                    _visit_node(st, next_shadowed)
                return

            if isinstance(node, ast.Lambda):
                for default in list(node.args.defaults) + [d for d in node.args.kw_defaults if d]:
                    _visit_node(default, shadowed_names)
                lambda_params = {
                    a.arg
                    for a in (
                        list(node.args.posonlyargs)
                        + list(node.args.args)
                        + list(node.args.kwonlyargs)
                        + ([node.args.vararg] if node.args.vararg else [])
                        + ([node.args.kwarg] if node.args.kwarg else [])
                    )
                }
                next_shadowed = shadowed_names | (lambda_params & exact_names)
                _visit_node(node.body, next_shadowed)
                return

            if isinstance(node, ast.ClassDef):
                for dec in node.decorator_list:
                    _visit_node(dec, shadowed_names)
                for base in node.bases:
                    _visit_node(base, shadowed_names)
                for kw in node.keywords:
                    _visit_node(kw.value, shadowed_names)
                inner_bound = _collect_local_bindings(node.body)
                next_shadowed = shadowed_names | (inner_bound & exact_names)
                for st in node.body:
                    _visit_node(st, next_shadowed)
                return

            for child in ast.iter_child_nodes(node):
                _visit_node(child, shadowed_names)

        # In a file that defines a top-level symbol, don't shadow it via its own module-level def!
        _visit_node(tree, set())

    order_map = {
        "exact_syntactic_reference": 0,
        "possible_attribute_reference": 1,
        "unresolved": 2,
    }
    found_refs.sort(
        key=lambda r: (order_map.get(r.classification, 9), r.file_path, r.line, r.column or 0)
    )
    if len(found_refs) > MAX_REFERENCES_RETURNED:
        truncated = True
        found_refs = found_refs[:MAX_REFERENCES_RETURNED]

    references.extend(found_refs)
    counts = Counter(r.classification for r in references)

    if syntax_error_files > 0:
        warnings.append(
            f"{syntax_error_files} Python file{'s' if syntax_error_files != 1 else ''} skipped due to syntax errors."
        )
    if truncated:
        warnings.append(f"Reference list truncated to the first {MAX_REFERENCES_RETURNED} matches.")
    if is_method:
        warnings.append(
            "Method references matched as attribute accesses are marked possible_attribute_reference "
            "because receiver class types are not statically inferred."
        )

    return SymbolReferencesResponse(
        analysis_id=analysis_id,
        symbol=sym_item,
        support_status="supported",
        total_references=len(found_refs),
        counts_by_classification=dict(counts),
        references=references,
        truncated=truncated,
        warnings=warnings,
    )
