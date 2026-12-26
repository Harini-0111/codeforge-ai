# Repository Intelligence & Architecture Explorer

This document describes CodeForge AI's deterministic architecture analysis, dependency graph, API endpoints, and optional grounded AI explanation.

## Parsing Capabilities

| Language | Mode (`parser_mode`) | Extracted Information | Honest Limitations |
|---|---|---|---|
| Python (`.py`) | `python_ast` (stdlib `ast`) | Classes (bases, methods, line numbers), sync/async functions, module-level constants/annotated vars, `import` & `from ... import` | Syntax errors reported cleanly (`parser_status: "syntax_error"`); wildcard imports flagged |
| JavaScript / JSX / TypeScript / TSX | `js_conservative` | Comments stripped (`//`, `/* */`), static ES `import`/`export ... from`, literal `require('...')`, top-level exported classes/functions/arrow fns/constants | **Not a full AST parser.** Dynamic `import(expr)`/`require(expr)` marked `partial` with warnings; complex re-exports or tsconfig path aliases are not resolved |
| Other languages (Markdown, CSS, JSON, YAML, SQL, etc.) | `metadata_only` | Language, line count, evidence-based repository role (`config`, `documentation`, `style`, etc.) | No symbols or dependencies are invented |

## Dependency Resolution Rules

- **Python:**
  - Relative imports (`from .foo import bar`, `from ..pkg.mod import baz`) resolve relative to the importing file's directory against indexed repo files (checking `.py` and `/__init__.py`).
  - Absolute imports resolve against repo root and common source roots (`""`, `"backend"`, `"src"`, `"app"`), preferring exact module matches before submodule names.
- **JavaScript / TypeScript:**
  - Relative specifiers (`./...`, `../...`) normalize `.` / `..` segments without filesystem access and probe exact path, `.js`, `.jsx`, `.ts`, `.tsx`, `.mjs`, `.cjs`, `.css`, `.scss`, `.json`, and `/index.{js,jsx,ts,tsx}`.
- **Unresolved imports:** Bare external packages (`fastapi`, `react`, `axios`) or unresolvable paths remain explicitly listed in `unresolved_imports` rather than guessed.

## Data Model (Additive SQLite Tables)

- `repository_file_nodes`: one row per indexed file (`index_id`, `file_path`, `language`, `file_role`, `parser_mode`, `parser_status`, `is_entry_point`, `line_count`, `definition_count`, `incoming_count`, `outgoing_count`, `symbols_json`, `imports_json`, `warnings_json`, `first_chunk_id`, `architecture_version`). **No raw source code is duplicated.**
- `repository_dependency_edges`: directed internal import edges (`index_id`, `source_file_id`, `target_file_id`, `import_raw`, `import_kind`).
- Re-indexing deletes previous architecture rows atomically for that `index_id`.
- Existing `ready` indexes without architecture rows are backfilled automatically on first read from `repository_chunks`.

## API Contracts

- `GET /api/projects/{analysis_id}/architecture` — overview metrics, language/role counts, directories, framework indicators, entry points, transparent notable modules (with explicit `reasons`), and file summaries.
- `GET /api/projects/{analysis_id}/architecture/files/{file_id}` — extracted classes, functions, module vars, imports, clickable `resolved_dependencies`, `imported_by`, `unresolved_imports`, parser warnings, and `first_chunk_id`.
- `GET /api/projects/{analysis_id}/architecture/dependencies` — directed graph nodes & edges (capped at `120` highest-degree nodes with `truncated: true` if exceeded).
- `POST /api/projects/{analysis_id}/architecture/explain` — optional LLM explanation strictly fed extracted nodes/edges/indicators. Returns `503` if unconfigured; explorer works fully without it.

All endpoints enforce repository isolation via authoritative `RepositoryIndex.analysis_id == analysis_id` joins and never expose absolute local filesystem paths.

## Performance & Security

- Zero heavyweight parsing or graph-rendering libraries added (pure Python `ast` + conservative JS/TS regex on backend; deterministic layered SVG graph on frontend).
- Never reads arbitrary filesystem paths during API queries; source preview reuses `GET /api/projects/{analysis_id}/chunks/{chunk_id}`.
- Large repositories are bounded cleanly at `120` graph nodes while keeping the full searchable file list accessible.

## Limitations

- JS/TS extraction uses conservative regex rather than a full compiler AST (tsconfig aliases, barrel re-export chains, and computed dynamic imports are unsupported).
- Python conditional/runtime imports (`importlib.import_module`) are not statically resolved.
- Architecture backfill from overlapping indexed chunks reconstructs lines strictly by line number and skips duplicate slices of single overly long lines.
- Optional AI explanation (`POST /api/projects/{analysis_id}/architecture/explain`) is verified via unit tests and returns `503` when no LLM provider is configured; it was not exercised against a live OpenRouter call in this phase.

## Real-Repository Validation (Isolated Temp SQLite)

Measured locally using temporary SQLite databases (leaving `backend/codeforge.db` unchanged):

| Target | Files | Resolved Edges | Definitions | Unresolved Imports | Index + Extract Time |
|---|---:|---:|---:|---:|---:|
| `backend/` (Python / FastAPI) | 35 | 99 | 326 | 129 | 551.3 ms |
| `frontend/` (React / JSX / Vite) | 35 | 34 | 86 | 59 | 1,048.9 ms |
| Repository root (Mixed) | 73 | 133 | 412 | 188 | 1,237.7 ms |

All 33 Python files parsed cleanly via `python_ast` (`0` warnings); all 25 JS/JSX files parsed via `js_conservative` with explicit conservative-extraction warnings; remaining CSS/JSON/Markdown/HTML/text files used `metadata_only`. Backfill from the pre-existing `codeforge-ai` index (`analysis_id=1`, `35` files, `88` chunks) also succeeded automatically on first read (`35` nodes, `47` edges, `140` definitions).
