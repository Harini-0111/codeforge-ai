from __future__ import annotations

import ast
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Sequence

from sqlalchemy.orm import Session

from models.project_analysis import ProjectAnalysis
from models.repository_architecture import (
    ARCHITECTURE_VERSION,
    ArchitectureDependenciesResponse,
    ArchitectureExplainResponse,
    ArchitectureFileDetailResponse,
    ArchitectureFileSummary,
    ArchitectureOverviewResponse,
    DependencyGraphEdge,
    DependencyGraphNode,
    DependencyRef,
    FileSourceWindowResponse,
    ImportEntry,
    ImportantModuleItem,
    RepositoryDependencyEdge,
    RepositoryFileNode,
    SymbolEntry,
)
from models.repository_index import RepositoryChunk, RepositoryIndex
from services.llm_service import MODEL_NAME, generate_grounded_qa

PYTHON_LANGUAGES = {"python"}
JS_TS_LANGUAGES = {"javascript", "typescript"}
JS_TS_EXTENSIONS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")
JS_RESOLVABLE_EXTENSIONS = JS_TS_EXTENSIONS + (".css", ".scss", ".json")
COMMON_PYTHON_ROOTS = ("", "backend", "src", "app")

MAX_GRAPH_NODES = 120
MAX_MODULE_DEFS = 30
MAX_EXPLAIN_FILES = 25

# Conservative JS/TS regex patterns (NOT a full AST parser).
JS_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
JS_LINE_COMMENT_RE = re.compile(r"(^|[^:\\])//[^\n]*", re.MULTILINE)
JS_STATIC_IMPORT_RE = re.compile(
    r"""(?:^|\n)\s*(?:import|export)\s+(?:[\s\S]*?\s+from\s+)?['"]([^'"]+)['"]""",
    re.MULTILINE,
)
JS_REQUIRE_RE = re.compile(r"""\brequire\s*\(\s*['"]([^'"]+)['"]\s*\)""")
JS_LITERAL_DYNAMIC_IMPORT_RE = re.compile(
    r"""\bimport\s*\(\s*['"]([^'"]+)['"]\s*(?:,[^)]*)?\)"""
)
JS_DYNAMIC_IMPORT_RE = re.compile(r"""\bimport\s*\(\s*([^)'"\s][^)]*)\)""")
JS_DYNAMIC_REQUIRE_RE = re.compile(r"""\brequire\s*\(\s*([^)'"\s][^)]*)\)""")

JS_CLASS_RE = re.compile(
    r"^\s*(?:export\s+(?:default\s+)?)?class\s+([A-Za-z_$][A-Za-z0-9_$]*)",
    re.MULTILINE,
)
JS_FUNC_RE = re.compile(
    r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][A-Za-z0-9_$]*)\s*\(",
    re.MULTILINE,
)
JS_ARROW_EXPORT_RE = re.compile(
    r"^\s*export\s+(?:const|let)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][A-Za-z0-9_$]*)\s*=>",
    re.MULTILINE,
)
JS_CONST_RE = re.compile(
    r"^\s*(?:export\s+)?const\s+([A-Z][A-Z0-9_]{2,})\s*=",
    re.MULTILINE,
)


class ArchitectureAnalysisNotFoundError(LookupError):
    """Raised when the requested project analysis does not exist."""


class ArchitectureIndexNotFoundError(LookupError):
    """Raised when the analysis has not been indexed yet."""


class ArchitectureFileNotFoundError(LookupError):
    """Raised when a file node does not belong to the requested analysis."""


class ArchitectureLLMUnavailableError(RuntimeError):
    """Raised when optional AI architecture explanation is unavailable."""


class ArchitectureLLMTimeoutError(TimeoutError):
    """Raised when optional AI architecture explanation times out."""


class ArchitectureLLMProviderError(RuntimeError):
    """Raised when optional AI architecture explanation fails."""


@dataclass
class ParsedFileData:
    file_path: str
    language: str
    file_role: str
    parser_mode: str
    parser_status: str
    is_entry_point: bool
    line_count: int
    classes: list[dict] = field(default_factory=list)
    functions: list[dict] = field(default_factory=list)
    module_definitions: list[dict] = field(default_factory=list)
    raw_imports: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    first_chunk_id: int | None = None


def _is_safe_relative_path(file_path: str) -> bool:
    if not file_path or file_path.startswith(("/", "\\")):
        return False
    if len(file_path) >= 2 and file_path[1] == ":" and file_path[0].isalpha():
        return False
    return ".." not in file_path.replace("\\", "/").split("/")


def detect_file_role(file_path: str, language: str) -> tuple[str, bool]:
    """Infer file role and entry-point candidacy from observable path evidence."""
    norm = file_path.replace("\\", "/").lower()
    parts = norm.split("/")
    filename = parts[-1]
    parent_set = set(parts[:-1])

    is_entry = filename in {
        "main.py",
        "app.py",
        "wsgi.py",
        "asgi.py",
        "manage.py",
        "main.jsx",
        "main.tsx",
        "main.js",
        "main.ts",
        "index.jsx",
        "index.tsx",
        "app.jsx",
        "app.tsx",
    } and (len(parts) <= 3 or "src" in parent_set or "backend" in parent_set or "app" in parent_set)

    if filename.startswith("test_") or filename.endswith(
        ("_test.py", ".test.js", ".test.jsx", ".test.ts", ".test.tsx", ".spec.js", ".spec.ts")
    ) or parent_set & {"tests", "test", "__tests__"}:
        return "test", False

    if language in {"markdown", "text"} or filename.startswith("readme"):
        return "documentation", False

    if language in {"css", "scss"}:
        return "style", False

    if language in {"yaml", "toml", "dotenv", "dockerfile", "makefile"} or filename in {
        "package.json",
        "tsconfig.json",
        "vite.config.js",
        "vite.config.ts",
        "eslint.config.js",
        "requirements.txt",
        "pyproject.toml",
    }:
        return "config", False

    if parent_set & {"routes", "routers", "api", "endpoints"}:
        return "route", is_entry
    if parent_set & {"services", "service"}:
        return "service", is_entry
    if parent_set & {"models", "model", "schemas", "schema", "entities"}:
        return "model", is_entry
    if parent_set & {"components", "pages", "views", "screens"}:
        return "component", is_entry
    if parent_set & {"utils", "helpers", "lib", "common"}:
        return "utility", is_entry
    if filename in {"database.py", "db.py", "session.py"}:
        return "database", is_entry
    if is_entry:
        return "entrypoint", True
    if language == "html":
        return "template", filename == "index.html"
    if language == "json":
        return "config", False
    return "source", False


def _scan_js_preserve_lines(source: str, *, mask_strings: bool = False, mask_non_import_strings: bool = False) -> str:
    """Single-pass JS/TS comment (and optional string) scrubber preserving exact line numbers.

    Avoids regex failures when comments contain quotes or strings contain '//' or 'import(...)'.
    """
    n = len(source)
    out: list[str] = []
    i = 0

    def _is_import_string_context(pos: int) -> bool:
        prefix = source[max(0, pos - 64):pos]
        return bool(
            re.search(r"(?:\bimport|\brequire)\s*\(\s*$", prefix)
            or re.search(r"\bfrom\s+$", prefix)
            or re.search(r"(?:^|\n|;)[ \t]*(?:import|export)\s+$", prefix)
        )

    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""

        # Line comment: // ...
        if ch == "/" and nxt == "/":
            i += 2
            while i < n and source[i] != "\n":
                i += 1
            continue

        # Block comment: /* ... */
        if ch == "/" and nxt == "*":
            i += 2
            while i < n:
                if source[i] == "*" and (i + 1 < n and source[i + 1] == "/"):
                    i += 2
                    break
                if source[i] == "\n":
                    out.append("\n")
                i += 1
            continue

        # String or template literal: '...', "...", `...`
        if ch in ("'", '"', "`"):
            quote = ch
            keep_literal = False
            if not mask_strings:
                if mask_non_import_strings:
                    keep_literal = quote in ("'", '"') and _is_import_string_context(i)
                else:
                    keep_literal = True

            if keep_literal:
                out.append(ch)
                i += 1
                while i < n:
                    c = source[i]
                    out.append(c)
                    i += 1
                    if c == "\\" and i < n:
                        out.append(source[i])
                        i += 1
                        continue
                    if c == quote:
                        break
            else:
                out.append("'" if quote != "`" else "`")
                i += 1
                while i < n:
                    c = source[i]
                    i += 1
                    if c == "\\" and i < n:
                        if source[i] == "\n":
                            out.append("\n")
                        i += 1
                        continue
                    if c == "\n":
                        out.append("\n")
                    elif c == quote:
                        break
                out.append("'" if quote != "`" else "`")
            continue

        out.append(ch)
        i += 1

    return "".join(out)


def _strip_js_comments(source: str) -> str:
    return _scan_js_preserve_lines(source, mask_strings=False, mask_non_import_strings=False)


def _scrub_js_for_imports(source: str) -> str:
    return _scan_js_preserve_lines(source, mask_strings=False, mask_non_import_strings=True)


def _line_number_at(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def parse_python_file(content: str) -> tuple[str, list[dict], list[dict], list[dict], list[dict], list[str]]:
    """Extract classes, functions, module definitions, and imports via stdlib ast."""
    warnings: list[str] = []
    try:
        tree = ast.parse(content)
    except SyntaxError as exc:
        msg = f"Python syntax error at line {exc.lineno}: {exc.msg}" if exc.lineno else f"Python syntax error: {exc.msg}"
        return "syntax_error", [], [], [], [], [msg]

    classes: list[dict] = []
    functions: list[dict] = []
    module_defs: list[dict] = []
    raw_imports: list[dict] = []

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            bases = []
            for base in node.bases:
                try:
                    bases.append(ast.unparse(base))
                except Exception:
                    continue
            methods = [
                child.name
                for child in node.body
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]
            classes.append(
                {
                    "name": node.name,
                    "line": int(node.lineno),
                    "kind": "class",
                    "bases": bases,
                    "methods": methods,
                    "is_async": False,
                }
            )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append(
                {
                    "name": node.name,
                    "line": int(node.lineno),
                    "kind": "function",
                    "is_async": isinstance(node, ast.AsyncFunctionDef),
                    "bases": [],
                    "methods": [],
                }
            )
        elif isinstance(node, ast.Assign):
            if len(module_defs) < MAX_MODULE_DEFS:
                for target in node.targets:
                    if isinstance(target, ast.Name) and not target.id.startswith("_"):
                        if target.id.isupper() or isinstance(node.value, (ast.Call, ast.Dict, ast.List, ast.Set)):
                            module_defs.append(
                                {
                                    "name": target.id,
                                    "line": int(node.lineno),
                                    "kind": "constant" if target.id.isupper() else "module_var",
                                    "is_async": False,
                                    "bases": [],
                                    "methods": [],
                                }
                            )
        elif isinstance(node, ast.AnnAssign):
            if len(module_defs) < MAX_MODULE_DEFS and isinstance(node.target, ast.Name) and not node.target.id.startswith("_"):
                module_defs.append(
                    {
                        "name": node.target.id,
                        "line": int(node.lineno),
                        "kind": "annotated_var",
                        "is_async": False,
                        "bases": [],
                        "methods": [],
                    }
                )

    importlib_aliases: set[str] = set()
    import_module_aliases: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "importlib":
                    importlib_aliases.add(alias.asname or alias.name)
                raw_imports.append(
                    {
                        "raw": alias.name,
                        "module": alias.name,
                        "level": 0,
                        "names": [],
                        "kind": "import",
                        "is_relative": False,
                        "uncertain": False,
                        "line": int(node.lineno),
                    }
                )
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            level = int(node.level or 0)
            if mod == "importlib" and level == 0:
                for alias in node.names:
                    if alias.name == "import_module":
                        import_module_aliases.add(alias.asname or alias.name)
            names = [alias.name for alias in node.names if alias.name != "*"]
            prefix = "." * level
            display = f"{prefix}{mod}" if mod else prefix
            raw_imports.append(
                {
                    "raw": display,
                    "module": mod,
                    "level": level,
                    "names": names,
                    "kind": "from_import",
                    "is_relative": level > 0,
                    "uncertain": any(a.name == "*" for a in node.names),
                    "line": int(node.lineno),
                }
            )
            if any(a.name == "*" for a in node.names):
                warnings.append(f"Wildcard import at line {node.lineno}: {display}")

    has_dynamic_unresolved = False
    if importlib_aliases or import_module_aliases:
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            is_import_mod_call = False
            if isinstance(node.func, ast.Attribute) and node.func.attr == "import_module":
                if isinstance(node.func.value, ast.Name) and node.func.value.id in importlib_aliases:
                    is_import_mod_call = True
            elif isinstance(node.func, ast.Name) and node.func.id in import_module_aliases:
                is_import_mod_call = True
            if not is_import_mod_call:
                continue

            arg0 = node.args[0] if node.args else None
            if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str) and arg0.value.strip():
                spec = arg0.value.strip()
                if spec.startswith("."):
                    # Relative literal importlib calls require a runtime package argument.
                    has_dynamic_unresolved = True
                    warnings.append(
                        f"Relative importlib.import_module('{spec}') at line {node.lineno} cannot be resolved without package context."
                    )
                else:
                    raw_imports.append(
                        {
                            "raw": spec,
                            "module": spec,
                            "level": 0,
                            "names": [],
                            "kind": "importlib_literal",
                            "is_relative": False,
                            "uncertain": False,
                            "line": int(node.lineno),
                        }
                    )
            else:
                has_dynamic_unresolved = True
                warnings.append(
                    f"Dynamic importlib.import_module at line {node.lineno} cannot be resolved statically."
                )

    status = "partial" if has_dynamic_unresolved else "ok"
    return status, classes, functions, module_defs, raw_imports, warnings


def parse_js_ts_file(content: str) -> tuple[str, list[dict], list[dict], list[dict], list[dict], list[str]]:
    """Conservative JS/JSX/TS/TSX extractor (NOT a full AST parser)."""
    cleaned = _scrub_js_for_imports(content)
    warnings: list[str] = [
        "Conservative regex/token extraction used (not a full JS/TS AST parser)."
    ]

    classes: list[dict] = []
    functions: list[dict] = []
    module_defs: list[dict] = []
    raw_imports: list[dict] = []
    seen_funcs: set[tuple[str, int]] = set()
    seen_imports: set[tuple[str, int]] = set()

    for match in JS_CLASS_RE.finditer(cleaned):
        name = match.group(1)
        line = _line_number_at(cleaned, match.start())
        classes.append({"name": name, "line": line, "kind": "class", "bases": [], "methods": [], "is_async": False})

    for regex, kind in ((JS_FUNC_RE, "function"), (JS_ARROW_EXPORT_RE, "exported_arrow")):
        for match in regex.finditer(cleaned):
            name = match.group(1)
            line = _line_number_at(cleaned, match.start())
            if (name, line) in seen_funcs:
                continue
            seen_funcs.add((name, line))
            functions.append({"name": name, "line": line, "kind": kind, "is_async": "async" in match.group(0), "bases": [], "methods": []})

    for match in JS_CONST_RE.finditer(cleaned):
        if len(module_defs) >= MAX_MODULE_DEFS:
            break
        module_defs.append(
            {
                "name": match.group(1),
                "line": _line_number_at(cleaned, match.start()),
                "kind": "constant",
                "is_async": False,
                "bases": [],
                "methods": [],
            }
        )

    for match in JS_STATIC_IMPORT_RE.finditer(cleaned):
        spec = match.group(1).strip()
        line = _line_number_at(cleaned, match.start())
        if not spec or (spec, line) in seen_imports:
            continue
        seen_imports.add((spec, line))
        raw_imports.append(
            {
                "raw": spec,
                "module": spec,
                "level": 0,
                "names": [],
                "kind": "es_import",
                "is_relative": spec.startswith("."),
                "uncertain": False,
                "line": line,
            }
        )

    for match in JS_REQUIRE_RE.finditer(cleaned):
        spec = match.group(1).strip()
        line = _line_number_at(cleaned, match.start())
        if not spec or (spec, line) in seen_imports:
            continue
        seen_imports.add((spec, line))
        raw_imports.append(
            {
                "raw": spec,
                "module": spec,
                "level": 0,
                "names": [],
                "kind": "require",
                "is_relative": spec.startswith("."),
                "uncertain": False,
                "line": line,
            }
        )

    for match in JS_LITERAL_DYNAMIC_IMPORT_RE.finditer(cleaned):
        spec = match.group(1).strip()
        line = _line_number_at(cleaned, match.start())
        if not spec or (spec, line) in seen_imports:
            continue
        seen_imports.add((spec, line))
        raw_imports.append(
            {
                "raw": spec,
                "module": spec,
                "level": 0,
                "names": [],
                "kind": "dynamic_literal_import",
                "is_relative": spec.startswith("."),
                "uncertain": False,
                "line": line,
            }
        )

    dyn_imports = list(JS_DYNAMIC_IMPORT_RE.finditer(cleaned)) + list(JS_DYNAMIC_REQUIRE_RE.finditer(cleaned))
    for match in dyn_imports:
        line = _line_number_at(cleaned, match.start())
        warnings.append(f"Dynamic import/require at line {line} cannot be resolved statically.")

    status = "partial" if dyn_imports else "ok"
    return status, classes, functions, module_defs, raw_imports, warnings


def _resolve_python_import(
    source_path: str,
    imp: dict,
    all_paths: set[str],
) -> str | None:
    module = (imp.get("module") or "").strip(".")
    level = int(imp.get("level") or 0)
    names = imp.get("names") or []

    base_dir = PurePosixPath(source_path).parent
    if level > 0:
        anchor = base_dir
        for _ in range(level - 1):
            anchor = anchor.parent
        candidates: list[str] = []
        if module:
            rel_mod = module.replace(".", "/")
            base_cand = (anchor / rel_mod).as_posix().lstrip("./")
            candidates.extend([f"{base_cand}.py", f"{base_cand}/__init__.py"])
            for name in names:
                sub = (anchor / rel_mod / name).as_posix().lstrip("./")
                candidates.extend([f"{sub}.py", f"{sub}/__init__.py"])
        else:
            for name in names:
                sub = (anchor / name).as_posix().lstrip("./")
                candidates.extend([f"{sub}.py", f"{sub}/__init__.py"])
        for cand in candidates:
            if cand in all_paths and cand != source_path:
                return cand
        return None

    if not module:
        return None

    rel_mod = module.replace(".", "/")
    # Prefer exact module match before checking imported submodule names.
    exact_candidates = []
    sub_candidates = []
    for root in COMMON_PYTHON_ROOTS:
        prefix = f"{root}/" if root else ""
        exact_candidates.extend([f"{prefix}{rel_mod}.py", f"{prefix}{rel_mod}/__init__.py"])
        for name in names:
            sub_candidates.extend([f"{prefix}{rel_mod}/{name}.py", f"{prefix}{rel_mod}/{name}/__init__.py"])

    for cand in exact_candidates + sub_candidates:
        if cand in all_paths and cand != source_path:
            return cand
    return None


def _resolve_js_import(
    source_path: str,
    specifier: str,
    all_paths: set[str],
) -> str | None:
    if not specifier.startswith("."):
        return None

    base_dir = PurePosixPath(source_path).parent
    raw_joined = (base_dir / specifier).as_posix()
    # Normalize '..' and '.' safely without filesystem access.
    parts: list[str] = []
    for seg in raw_joined.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if not parts:
                return None
            parts.pop()
        else:
            parts.append(seg)
    normalized = "/".join(parts)
    if not normalized:
        return None

    candidates = [normalized]
    for ext in JS_RESOLVABLE_EXTENSIONS:
        candidates.append(f"{normalized}{ext}")
    for ext in JS_TS_EXTENSIONS:
        candidates.append(f"{normalized}/index{ext}")

    for cand in candidates:
        if cand in all_paths and cand != source_path:
            return cand
    return None


def _parse_single_file(
    file_path: str,
    language: str,
    content: str,
    first_chunk_id: int | None,
) -> ParsedFileData:
    role, is_entry = detect_file_role(file_path, language)
    line_count = len(content.splitlines()) if content else 0

    if language in PYTHON_LANGUAGES:
        status, classes, functions, module_defs, raw_imports, warnings = parse_python_file(content)
        parser_mode = "python_ast"
    elif language in JS_TS_LANGUAGES:
        status, classes, functions, module_defs, raw_imports, warnings = parse_js_ts_file(content)
        parser_mode = "js_conservative"
    else:
        status, classes, functions, module_defs, raw_imports, warnings = "unsupported", [], [], [], [], []
        parser_mode = "metadata_only"

    return ParsedFileData(
        file_path=file_path,
        language=language,
        file_role=role,
        parser_mode=parser_mode,
        parser_status=status,
        is_entry_point=is_entry,
        line_count=line_count,
        classes=classes,
        functions=functions,
        module_definitions=module_defs,
        raw_imports=raw_imports,
        warnings=warnings,
        first_chunk_id=first_chunk_id,
    )


def _reassemble_files_from_chunks(
    db: Session,
    index_id: int,
) -> list[tuple[str, str, str, int | None]]:
    """Reassemble indexed file contents from authoritative RepositoryChunk rows."""
    chunks = (
        db.query(RepositoryChunk)
        .filter(RepositoryChunk.index_id == index_id)
        .order_by(RepositoryChunk.file_path.asc(), RepositoryChunk.chunk_index.asc())
        .all()
    )
    grouped: dict[str, list[RepositoryChunk]] = defaultdict(list)
    for chunk in chunks:
        if _is_safe_relative_path(chunk.file_path):
            grouped[chunk.file_path].append(chunk)

    files: list[tuple[str, str, str, int | None]] = []
    for file_path in sorted(grouped.keys()):
        file_chunks = grouped[file_path]
        language = file_chunks[0].language
        first_chunk_id = file_chunks[0].id
        # Merge overlapping chunks by start_line/end_line honestly.
        lines_by_num: dict[int, str] = {}
        max_line = 0
        has_duplicate_line_slices = False
        seen_single_lines: set[int] = set()
        for ch in file_chunks:
            chunk_lines = (ch.content or "").splitlines()
            if ch.start_line == ch.end_line and len(chunk_lines) == 1:
                if ch.start_line in seen_single_lines:
                    has_duplicate_line_slices = True
                    continue
                seen_single_lines.add(ch.start_line)
            for offset, line in enumerate(chunk_lines):
                ln = ch.start_line + offset
                if ln not in lines_by_num:
                    lines_by_num[ln] = line
                if ln > max_line:
                    max_line = ln
        if has_duplicate_line_slices:
            content = "\n".join(lines_by_num.get(i, "") for i in range(1, max_line + 1))
        else:
            content = "\n".join(lines_by_num.get(i, "") for i in range(1, max_line + 1))
        files.append((file_path, language, content, first_chunk_id))
    return files


def delete_architecture_for_index(db: Session, index_id: int) -> None:
    db.query(RepositoryDependencyEdge).filter(
        RepositoryDependencyEdge.index_id == index_id
    ).delete(synchronize_session=False)
    db.query(RepositoryFileNode).filter(
        RepositoryFileNode.index_id == index_id
    ).delete(synchronize_session=False)


def build_architecture_for_index(
    db: Session,
    index_record: RepositoryIndex,
    file_entries: Sequence[tuple[str, str, str, int | None]] | None = None,
) -> dict[str, int]:
    """Extract and persist file nodes and directed dependency edges for an index.

    Never duplicates raw source code. Replaces any previous architecture rows
    for index_record.id cleanly.
    """
    delete_architecture_for_index(db, index_record.id)

    if index_record.status != "ready":
        db.flush()
        return {"files": 0, "edges": 0}

    entries = (
        list(file_entries)
        if file_entries is not None
        else _reassemble_files_from_chunks(db, index_record.id)
    )
    if not entries:
        db.flush()
        return {"files": 0, "edges": 0}

    parsed_files: list[ParsedFileData] = []
    for file_path, language, content, first_chunk_id in entries:
        if not _is_safe_relative_path(file_path):
            continue
        parsed_files.append(_parse_single_file(file_path, language, content, first_chunk_id))

    all_paths = {pf.file_path for pf in parsed_files}

    # Resolve imports deterministically against the indexed repository file set.
    resolved_edges_by_pair: dict[tuple[str, str], tuple[str, str]] = {}
    incoming_counts: Counter[str] = Counter()
    outgoing_counts: Counter[str] = Counter()
    resolved_imports_by_file: dict[str, list[dict]] = {}

    for pf in parsed_files:
        import_records: list[dict] = []
        seen_targets_for_file: set[str] = set()
        for imp in pf.raw_imports:
            resolved_path: str | None = None
            if pf.language in PYTHON_LANGUAGES:
                resolved_path = _resolve_python_import(pf.file_path, imp, all_paths)
            elif pf.language in JS_TS_LANGUAGES:
                resolved_path = _resolve_js_import(pf.file_path, imp["module"], all_paths)

            import_records.append(
                {
                    "raw": imp["raw"],
                    "resolved_path": resolved_path,
                    "kind": imp["kind"],
                    "is_relative": bool(imp.get("is_relative", False)),
                    "uncertain": bool(imp.get("uncertain", False)),
                    "line": imp.get("line"),
                }
            )
            if resolved_path and resolved_path not in seen_targets_for_file:
                seen_targets_for_file.add(resolved_path)
                pair = (pf.file_path, resolved_path)
                resolved_edges_by_pair[pair] = (imp["raw"], imp["kind"])
                outgoing_counts[pf.file_path] += 1
                incoming_counts[resolved_path] += 1
            elif resolved_path:
                # Prefer a static import kind over a dynamic literal kind when both exist.
                pair = (pf.file_path, resolved_path)
                existing_kind = resolved_edges_by_pair.get(pair, ("", ""))[1]
                if existing_kind in {"dynamic_literal_import", "importlib_literal"} and imp["kind"] not in {"dynamic_literal_import", "importlib_literal"}:
                    resolved_edges_by_pair[pair] = (imp["raw"], imp["kind"])
        resolved_imports_by_file[pf.file_path] = import_records

    nodes: list[RepositoryFileNode] = []
    for pf in parsed_files:
        def_count = len(pf.classes) + len(pf.functions) + len(pf.module_definitions)
        symbols_payload = {
            "classes": pf.classes,
            "functions": pf.functions,
            "module_definitions": pf.module_definitions,
        }
        nodes.append(
            RepositoryFileNode(
                index_id=index_record.id,
                file_path=pf.file_path,
                language=pf.language,
                file_role=pf.file_role,
                parser_mode=pf.parser_mode,
                parser_status=pf.parser_status,
                is_entry_point=pf.is_entry_point,
                line_count=pf.line_count,
                definition_count=def_count,
                incoming_count=incoming_counts.get(pf.file_path, 0),
                outgoing_count=outgoing_counts.get(pf.file_path, 0),
                symbols_json=json.dumps(symbols_payload),
                imports_json=json.dumps(resolved_imports_by_file[pf.file_path]),
                warnings_json=json.dumps(pf.warnings),
                first_chunk_id=pf.first_chunk_id,
                architecture_version=ARCHITECTURE_VERSION,
            )
        )

    db.add_all(nodes)
    db.flush()

    id_by_path = {node.file_path: node.id for node in nodes}
    edges: list[RepositoryDependencyEdge] = []
    for (src_path, tgt_path), (raw, kind) in sorted(resolved_edges_by_pair.items()):
        src_id = id_by_path.get(src_path)
        tgt_id = id_by_path.get(tgt_path)
        if src_id and tgt_id and src_id != tgt_id:
            edges.append(
                RepositoryDependencyEdge(
                    index_id=index_record.id,
                    source_file_id=src_id,
                    target_file_id=tgt_id,
                    import_raw=raw[:512],
                    import_kind=kind[:32],
                )
            )
    if edges:
        db.add_all(edges)
    db.flush()
    return {"files": len(nodes), "edges": len(edges)}


def _get_analysis_and_index(db: Session, analysis_id: int) -> tuple[ProjectAnalysis, RepositoryIndex]:
    analysis = (
        db.query(ProjectAnalysis).filter(ProjectAnalysis.id == analysis_id).first()
    )
    if not analysis:
        raise ArchitectureAnalysisNotFoundError("Project analysis not found")

    index = (
        db.query(RepositoryIndex)
        .filter(RepositoryIndex.analysis_id == analysis_id)
        .first()
    )
    if not index:
        raise ArchitectureIndexNotFoundError("Repository index not found")

    return analysis, index


def ensure_architecture_for_analysis(db: Session, analysis_id: int) -> tuple[ProjectAnalysis, RepositoryIndex]:
    """Ensure architecture rows exist for a ready index (backfills legacy indexes)."""
    analysis, index = _get_analysis_and_index(db, analysis_id)
    if index.status == "ready" and index.total_chunks > 0:
        has_nodes = (
            db.query(RepositoryFileNode.id)
            .filter(
                RepositoryFileNode.index_id == index.id,
                RepositoryFileNode.architecture_version == ARCHITECTURE_VERSION,
            )
            .first()
        )
        if has_nodes is None:
            build_architecture_for_index(db, index)
            db.commit()
    return analysis, index


def _node_to_summary(node: RepositoryFileNode) -> ArchitectureFileSummary:
    return ArchitectureFileSummary(
        file_id=node.id,
        file_path=node.file_path,
        language=node.language,
        file_role=node.file_role,
        parser_mode=node.parser_mode,
        parser_status=node.parser_status,
        is_entry_point=bool(node.is_entry_point),
        line_count=node.line_count,
        definition_count=node.definition_count,
        incoming_count=node.incoming_count,
        outgoing_count=node.outgoing_count,
        first_chunk_id=node.first_chunk_id,
    )


def get_architecture_overview(db: Session, analysis_id: int) -> ArchitectureOverviewResponse:
    analysis, index = ensure_architecture_for_analysis(db, analysis_id)

    nodes = (
        db.query(RepositoryFileNode)
        .filter(RepositoryFileNode.index_id == index.id)
        .order_by(RepositoryFileNode.file_path.asc())
        .all()
    )
    edge_count = (
        db.query(RepositoryDependencyEdge)
        .filter(RepositoryDependencyEdge.index_id == index.id)
        .count()
    )

    languages: Counter[str] = Counter()
    roles: Counter[str] = Counter()
    dirs: Counter[str] = Counter()
    total_unresolved = 0
    total_definitions = 0
    warnings_count = 0

    for node in nodes:
        languages[node.language] += 1
        roles[node.file_role] += 1
        parent = str(PurePosixPath(node.file_path).parent)
        dirs["." if parent == "" else parent] += 1
        total_definitions += node.definition_count
        try:
            imports = json.loads(node.imports_json or "[]")
            total_unresolved += sum(1 for item in imports if not item.get("resolved_path"))
        except json.JSONDecodeError:
            pass
        try:
            warns = json.loads(node.warnings_json or "[]")
            warnings_count += len(warns)
        except json.JSONDecodeError:
            pass

    framework_indicators: list[dict[str, object]] = []
    try:
        pmap = json.loads(analysis.project_map or "{}")
        raw_fw = pmap.get("framework_confidence") or []
        if isinstance(raw_fw, list):
            framework_indicators = [
                {
                    "name": item.get("name"),
                    "confidence": item.get("confidence"),
                    "evidence": item.get("evidence", []),
                }
                for item in raw_fw
                if isinstance(item, dict) and item.get("name")
            ]
    except json.JSONDecodeError:
        framework_indicators = []

    important_dirs = [
        {"directory": d, "file_count": c}
        for d, c in sorted(dirs.items(), key=lambda x: (-x[1], x[0]))[:10]
    ]

    entry_points = [_node_to_summary(n) for n in nodes if n.is_entry_point]

    ranked_modules = sorted(
        nodes,
        key=lambda n: (
            -(1 if n.is_entry_point else 0),
            -n.incoming_count,
            -n.outgoing_count,
            -n.definition_count,
            n.file_path,
        ),
    )
    important_modules: list[ImportantModuleItem] = []
    for node in ranked_modules:
        reasons: list[str] = []
        if node.is_entry_point:
            reasons.append("entry point candidate")
        if node.incoming_count > 0:
            reasons.append(f"imported by {node.incoming_count} file{'s' if node.incoming_count != 1 else ''}")
        if node.outgoing_count > 0:
            reasons.append(f"imports {node.outgoing_count} internal file{'s' if node.outgoing_count != 1 else ''}")
        if node.definition_count > 0:
            reasons.append(f"{node.definition_count} definition{'s' if node.definition_count != 1 else ''}")
        if not reasons:
            continue
        important_modules.append(
            ImportantModuleItem(
                file_id=node.id,
                file_path=node.file_path,
                language=node.language,
                file_role=node.file_role,
                incoming_count=node.incoming_count,
                outgoing_count=node.outgoing_count,
                definition_count=node.definition_count,
                is_entry_point=bool(node.is_entry_point),
                reasons=reasons,
            )
        )
        if len(important_modules) >= 12:
            break

    return ArchitectureOverviewResponse(
        analysis_id=analysis_id,
        index_id=index.id,
        project_name=analysis.project_name,
        architecture_version=ARCHITECTURE_VERSION,
        index_truncated=bool(index.truncated),
        total_files=len(nodes),
        total_dependencies=edge_count,
        total_unresolved_imports=total_unresolved,
        total_definitions=total_definitions,
        languages=dict(sorted(languages.items(), key=lambda x: (-x[1], x[0]))),
        roles=dict(sorted(roles.items(), key=lambda x: (-x[1], x[0]))),
        important_directories=important_dirs,
        framework_indicators=framework_indicators,
        entry_points=entry_points,
        important_modules=important_modules,
        files=[_node_to_summary(n) for n in nodes],
        parser_warnings_count=warnings_count,
    )


def get_architecture_file_detail(
    db: Session,
    analysis_id: int,
    file_id: int,
) -> ArchitectureFileDetailResponse:
    _, index = ensure_architecture_for_analysis(db, analysis_id)

    node = (
        db.query(RepositoryFileNode)
        .join(RepositoryIndex, RepositoryFileNode.index_id == RepositoryIndex.id)
        .filter(
            RepositoryFileNode.id == file_id,
            RepositoryIndex.id == index.id,
            RepositoryIndex.analysis_id == analysis_id,
        )
        .first()
    )
    if not node or not _is_safe_relative_path(node.file_path):
        raise ArchitectureFileNotFoundError("Architecture file node not found")

    outgoing_rows = (
        db.query(RepositoryDependencyEdge, RepositoryFileNode)
        .join(RepositoryFileNode, RepositoryDependencyEdge.target_file_id == RepositoryFileNode.id)
        .filter(
            RepositoryDependencyEdge.index_id == index.id,
            RepositoryDependencyEdge.source_file_id == node.id,
        )
        .order_by(RepositoryFileNode.file_path.asc())
        .all()
    )
    incoming_rows = (
        db.query(RepositoryDependencyEdge, RepositoryFileNode)
        .join(RepositoryFileNode, RepositoryDependencyEdge.source_file_id == RepositoryFileNode.id)
        .filter(
            RepositoryDependencyEdge.index_id == index.id,
            RepositoryDependencyEdge.target_file_id == node.id,
        )
        .order_by(RepositoryFileNode.file_path.asc())
        .all()
    )

    symbols = json.loads(node.symbols_json or "{}")
    imports_raw = json.loads(node.imports_json or "[]")
    warnings = json.loads(node.warnings_json or "[]")

    imports = [ImportEntry(**item) for item in imports_raw]
    unresolved = [item for item in imports if not item.resolved_path]

    return ArchitectureFileDetailResponse(
        analysis_id=analysis_id,
        file_id=node.id,
        file_path=node.file_path,
        language=node.language,
        file_role=node.file_role,
        parser_mode=node.parser_mode,
        parser_status=node.parser_status,
        is_entry_point=bool(node.is_entry_point),
        line_count=node.line_count,
        definition_count=node.definition_count,
        incoming_count=node.incoming_count,
        outgoing_count=node.outgoing_count,
        first_chunk_id=node.first_chunk_id,
        classes=[SymbolEntry(**c) for c in symbols.get("classes", [])],
        functions=[SymbolEntry(**f) for f in symbols.get("functions", [])],
        module_definitions=[SymbolEntry(**m) for m in symbols.get("module_definitions", [])],
        imports=imports,
        resolved_dependencies=[
            DependencyRef(
                file_id=target.id,
                file_path=target.file_path,
                language=target.language,
                file_role=target.file_role,
                import_raw=edge.import_raw,
            )
            for edge, target in outgoing_rows
        ],
        imported_by=[
            DependencyRef(
                file_id=source.id,
                file_path=source.file_path,
                language=source.language,
                file_role=source.file_role,
                import_raw=edge.import_raw,
            )
            for edge, source in incoming_rows
        ],
        unresolved_imports=unresolved,
        warnings=warnings,
    )


def get_architecture_dependencies(
    db: Session,
    analysis_id: int,
    max_nodes: int = MAX_GRAPH_NODES,
) -> ArchitectureDependenciesResponse:
    _, index = ensure_architecture_for_analysis(db, analysis_id)

    all_nodes = (
        db.query(RepositoryFileNode)
        .filter(RepositoryFileNode.index_id == index.id)
        .all()
    )
    all_edges = (
        db.query(RepositoryDependencyEdge)
        .filter(RepositoryDependencyEdge.index_id == index.id)
        .all()
    )

    truncated = len(all_nodes) > max_nodes
    if truncated:
        selected_nodes = sorted(
            all_nodes,
            key=lambda n: (
                -(1 if n.is_entry_point else 0),
                -(n.incoming_count + n.outgoing_count),
                -n.definition_count,
                n.file_path,
            ),
        )[:max_nodes]
    else:
        selected_nodes = sorted(all_nodes, key=lambda n: n.file_path)

    selected_ids = {n.id for n in selected_nodes}
    filtered_edges = [
        e for e in all_edges if e.source_file_id in selected_ids and e.target_file_id in selected_ids
    ]

    return ArchitectureDependenciesResponse(
        analysis_id=analysis_id,
        total_nodes=len(selected_nodes),
        total_edges=len(filtered_edges),
        nodes=[
            DependencyGraphNode(
                id=n.id,
                file_path=n.file_path,
                label=PurePosixPath(n.file_path).name,
                directory="." if str(PurePosixPath(n.file_path).parent) == "" else str(PurePosixPath(n.file_path).parent),
                language=n.language,
                file_role=n.file_role,
                is_entry_point=bool(n.is_entry_point),
                incoming_count=n.incoming_count,
                outgoing_count=n.outgoing_count,
                definition_count=n.definition_count,
            )
            for n in selected_nodes
        ],
        edges=[
            DependencyGraphEdge(
                id=e.id,
                source=e.source_file_id,
                target=e.target_file_id,
                import_raw=e.import_raw,
                import_kind=e.import_kind,
            )
            for e in filtered_edges
        ],
        truncated=truncated,
    )


def explain_repository_architecture(
    db: Session,
    analysis_id: int,
) -> ArchitectureExplainResponse:
    """Optional grounded AI architecture explanation strictly from extracted facts."""
    overview = get_architecture_overview(db, analysis_id)
    deps = get_architecture_dependencies(db, analysis_id, max_nodes=MAX_EXPLAIN_FILES)

    file_lines = [
        f"- {f.file_path} (lang={f.language}, role={f.file_role}, in={f.incoming_count}, out={f.outgoing_count}, defs={f.definition_count}, entry={f.is_entry_point})"
        for f in overview.files[:MAX_EXPLAIN_FILES]
    ]
    id_to_path = {n.id: n.file_path for n in deps.nodes}
    edge_lines = [
        f"- {id_to_path[e.source]} -> {id_to_path[e.target]} ({e.import_raw})"
        for e in deps.edges[:40]
        if e.source in id_to_path and e.target in id_to_path
    ]
    fw_lines = [f"{fw['name']} ({fw.get('confidence')})" for fw in overview.framework_indicators]

    system_prompt = (
        "You are CodeForge AI explaining software architecture strictly from deterministic static analysis facts.\n"
        "Rules:\n"
        "1. Reference ONLY files and relationships explicitly present in the provided data.\n"
        "2. Distinguish confirmed structural facts (imports, definitions, file counts) from inferred roles.\n"
        "3. Do NOT invent architecture patterns, services, databases, or layers not shown.\n"
        "4. Write a concise, well-structured Markdown explanation with sections: Overview, Key Modules, Request/Dependency Flow, and Observed Limitations."
    )
    user_prompt = (
        f"Repository: {overview.project_name}\n"
        f"Total files: {overview.total_files}, Internal dependencies: {overview.total_dependencies}, Unresolved imports: {overview.total_unresolved_imports}\n"
        f"Languages: {overview.languages}\n"
        f"Framework indicators: {fw_lines}\n\n"
        f"Files (up to {MAX_EXPLAIN_FILES}):\n" + "\n".join(file_lines) + "\n\n"
        f"Resolved dependency edges:\n" + ("\n".join(edge_lines) if edge_lines else "- None resolved")
    )

    try:
        explanation = generate_grounded_qa(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            timeout_seconds=30.0,
            max_tokens=800,
        )
    except ValueError as exc:
        raise ArchitectureLLMUnavailableError("LLM provider is not configured") from exc
    except Exception as exc:
        if isinstance(exc, TimeoutError) or "timeout" in type(exc).__name__.lower():
            raise ArchitectureLLMTimeoutError("Architecture explanation request timed out") from exc
        raise ArchitectureLLMProviderError("Architecture explanation request failed") from exc

    referenced = [
        f.file_path for f in overview.files if f.file_path in explanation
    ]

    return ArchitectureExplainResponse(
        analysis_id=analysis_id,
        explanation=explanation.strip(),
        referenced_files=referenced,
        model_used=MODEL_NAME,
    )


MAX_SOURCE_WINDOW_RADIUS = 40
MAX_SOURCE_WINDOW_CHARS = 12000


def get_file_source_window(
    db: Session,
    analysis_id: int,
    file_id: int,
    line: int = 1,
    radius: int = 12,
) -> FileSourceWindowResponse:
    """Return a bounded, read-only line window strictly from stored repository chunks.

    Never accesses the local filesystem. Scoped strictly to `analysis_id` + `file_id`.
    """
    if line < 1:
        raise ValueError("line must be >= 1")
    if radius < 0 or radius > MAX_SOURCE_WINDOW_RADIUS:
        raise ValueError(f"radius must be between 0 and {MAX_SOURCE_WINDOW_RADIUS}")

    _, index = ensure_architecture_for_analysis(db, analysis_id)
    node = (
        db.query(RepositoryFileNode)
        .join(RepositoryIndex, RepositoryFileNode.index_id == RepositoryIndex.id)
        .filter(
            RepositoryFileNode.id == file_id,
            RepositoryIndex.id == index.id,
            RepositoryIndex.analysis_id == analysis_id,
        )
        .first()
    )
    if not node or not _is_safe_relative_path(node.file_path):
        raise ArchitectureFileNotFoundError("Architecture file node not found")

    file_chunks = (
        db.query(RepositoryChunk)
        .filter(
            RepositoryChunk.index_id == index.id,
            RepositoryChunk.file_path == node.file_path,
        )
        .order_by(RepositoryChunk.chunk_index.asc())
        .all()
    )
    if not file_chunks:
        return FileSourceWindowResponse(
            analysis_id=analysis_id,
            file_id=node.id,
            file_path=node.file_path,
            language=node.language,
            start_line=1,
            end_line=0,
            highlight_line=None,
            total_lines=0,
            content="",
            truncated=False,
        )

    lines_by_num: dict[int, str] = {}
    max_line = 0
    seen_single_lines: set[int] = set()
    has_sliced_long_line = False
    for ch in file_chunks:
        chunk_lines = (ch.content or "").splitlines()
        if ch.start_line == ch.end_line and len(chunk_lines) == 1:
            if ch.start_line in seen_single_lines:
                has_sliced_long_line = True
                continue
            seen_single_lines.add(ch.start_line)
        for offset, text_line in enumerate(chunk_lines):
            ln = ch.start_line + offset
            if ln not in lines_by_num:
                lines_by_num[ln] = text_line
            if ln > max_line:
                max_line = ln

    clamped_target = min(max(1, line), max_line) if max_line > 0 else 1
    start_line = max(1, clamped_target - radius)
    end_line = min(max_line, clamped_target + radius)
    snippet = "\n".join(lines_by_num.get(i, "") for i in range(start_line, end_line + 1))
    truncated = has_sliced_long_line
    if len(snippet) > MAX_SOURCE_WINDOW_CHARS:
        snippet = snippet[:MAX_SOURCE_WINDOW_CHARS]
        truncated = True

    return FileSourceWindowResponse(
        analysis_id=analysis_id,
        file_id=node.id,
        file_path=node.file_path,
        language=node.language,
        start_line=start_line,
        end_line=end_line,
        highlight_line=clamped_target if max_line > 0 else None,
        total_lines=max_line,
        content=snippet,
        truncated=truncated,
    )
