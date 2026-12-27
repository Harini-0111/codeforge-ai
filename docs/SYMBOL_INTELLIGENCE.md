# Symbol-Aware Code Intelligence (Phase 7A)

Deterministic symbol indexing, ranked symbol search, conservative static reference detection, and literal dynamic import resolution built directly on CodeForge AI's existing SQLite repository index.

CodeForge AI is **not** a complete compiler, language server, or IDE. All results come from bounded static parsing of stored indexed chunks (zero arbitrary filesystem reads, zero code execution, and zero mandatory AI calls).

## Supported Symbol Types by Language

| Language | Parser Mode | Confidence | Supported Symbol Kinds | Notes |
|---|---|---|---|---|
| Python (`.py`) | `python_ast` (stdlib `ast`) | `high` | `class`, `function`, `async_function`, `method`, `async_method`, nested definitions | Captures `start_line`, `end_line`, `parent_name`, `qualified_name`, and `is_exported` (respecting literal `__all__` when defined). Syntax errors return empty safely. |
| JavaScript / JSX / TypeScript / TSX | `js_conservative` (comment/string-scrubbed regex) | `conservative` | `class`, `function`, `async_function`, `arrow_function`, `async_arrow_function` | **Not a full AST parser.** Only variables assigned a function or arrow expression are extracted; plain constants/objects are excluded. `end_line` and `parent_name` are not inferred. |
| Other languages | Unsupported | — | None | No symbols are invented. |

## Symbol Indexing Lifecycle

- **Additive tables:**
  - `repository_symbol_indexes` (`analysis_id`, `index_id`, `symbol_index_version`, `status` [`ready` / `empty` / `failed`], `total_symbols`, `indexed_files`, `error_message`, `updated_at`) explicitly tracks whether symbol indexing succeeded — distinguishing a *not-yet-built* index from a *cleanly indexed zero-symbol repository* so empty repos are never repeatedly rebuilt.
  - `repository_symbols` (`analysis_id`, `index_id`, `file_id`, `file_path`, `name`, `name_lower`, `kind`, `language`, `start_line`, `end_line`, `parent_name`, `qualified_name`, `is_exported`, `confidence`, `parser_mode`, `parser_status`, `symbol_index_version`) with composite indexes on `(analysis_id, name_lower)` and `(analysis_id, language, kind)` and unique constraint `uq_repository_symbol_identity`. No raw source files or secrets are stored.
- **Eager indexing on index/reindex:** `index_repository_analysis()` removes stale symbols and rebuilds `repository_symbols` + `repository_symbol_indexes` atomically inside the same transaction as `build_architecture_for_index()`.
- **Lazy backfill for legacy indexes:** Pre-existing `ready` indexes missing a `repository_symbol_indexes` record (or with a mismatched `symbol_index_version`) are backfilled automatically from stored `repository_chunks` on first read.
- **Rollback-safe rebuild:** Explicit rebuild (`POST /api/projects/{analysis_id}/symbols/index`) rolls back cleanly on error so any previously usable symbol index remains intact.
- **Deletion cleanup:** ORM relationships on `RepositoryIndex` and `RepositoryFileNode` cascade deletes (`cascade="all, delete-orphan"`).

## API Endpoints

- `GET /api/projects/{analysis_id}/symbols/status` — index state (`ready` / `empty` / `not_built`), symbol counts by language, kind, and confidence, and parser limitations.
- `POST /api/projects/{analysis_id}/symbols/index` — explicitly rebuilds the symbol index from stored chunks (no filesystem access).
- `GET /api/projects/{analysis_id}/symbols/search?q=<term>&language=<lang>&kind=<kind>&limit=25` — deterministic repository-scoped search (`limit` bounded `1`–`100`).
- `GET /api/projects/{analysis_id}/symbols/{symbol_id}/references` — returns definition plus conservatively classified static references scoped strictly to `analysis_id`.

### Search Ranking Order

1. `exact` — exact case-sensitive name match
2. `exact_ci` — case-insensitive exact match
3. `prefix` — prefix match
4. `partial` — substring match

Deterministic tie-break: `(file_path, start_line, symbol_id)`.

## Static Reference Classification

- **Python (`support_status: "supported"`):** Scope-aware AST scan across indexed Python files, excluding the target symbol's own definition and tracking local parameters, assignments, nested defs, and exact import/alias bindings:
  - `definition` — the symbol's own defining row.
  - `exact_syntactic_reference` — unshadowed `ast.Name` match in the defining file (top-level symbol) or via an explicit `from <module> import <name>` / `as <alias>` binding from the defining file.
  - `possible_attribute_reference` — `ast.Attribute` match by name only; receiver type is not inferred statically.
  - `unresolved` — bare `ast.Name` match shadowed in an enclosing scope, brought in via wildcard `import *`, nested symbol collision, or lacking a confirmed import from the defining file.
- **JavaScript / TypeScript (`support_status: "unsupported"`):** Returns definition metadata only with explicit warnings rather than inventing unreliable textual references.

## Dynamic Literal Imports

The architecture parser now resolves statically literal dynamic imports while keeping computed expressions unresolved:
- **JavaScript / TypeScript:** `import('./Component')` and `React.lazy(() => import('./Component'))` create dependency edges with `import_kind = "dynamic_literal_import"`. Computed `import(expr)` / `require(expr)` remain unresolved with `partial` warnings.
- **Python:** `importlib.import_module('pkg.mod')` (including aliased `importlib` / `from importlib import import_module`) creates dependency edges with `import_kind = "importlib_literal"`. Variable/computed/relative literal calls remain unresolved with `partial` warnings.
- **Duplicate edge prevention:** Existing `uq_repository_dep_edge` uniqueness is preserved; when both a static import and a literal dynamic import exist between the same pair of files, the static `import_kind` is retained.

## Real-Repository Measurements (Isolated Temp SQLite)

Measured locally on CodeForge AI itself (after Phase 7A audit refinements):
- Full index + architecture + symbols: `1,003.4 ms` (`450` symbols across `65` files: `353` Python `high`, `97` JavaScript `conservative`).
- Search latency (SQL `CASE` ranking + `LIMIT`): `5.82–9.65 ms`.
- Python reference lookup (`build_architecture_for_index`): `195.32 ms` (`1` definition + `2` exact syntactic references).
- Newly detected `dynamic_literal_import` edges: `11` (`React.lazy` chunks including `CodeReviewer.jsx → AssistantWorkspace.jsx`), enabling Change Impact Analysis on `RepositoryAssistant.jsx` to now surface `CodeReviewer.jsx` (d=2) and `App.jsx` (d=3) as indirect dependents.

## Symbols Workspace (Phase 7B)

Open **Symbols** from the sidebar navigation (between **Architecture** and **Repository Assistant**) or press `Ctrl+K` / `Cmd+K` and choose **Open Symbols Workspace**.

- **Search & filters:** Debounced (`250ms`), whitespace-safe repository-scoped search with `AbortController` cancellation and out-of-order response protection. Language and symbol kind filters reflect actual counts returned by `/symbols/status`.
- **Definitions & source preview:** Selecting a symbol loads metadata and a bounded, syntax-highlighted source window around the definition line (`GET /api/projects/{analysis_id}/architecture/files/{file_id}/source?line=<n>&radius=12`), highlighting the active line in both dark (`oneDark`) and light (`oneLight`) themes.
- **References:** Displays counts by classification (`definition`, `exact_syntactic_reference`, `possible_attribute_reference`, `unresolved`). Clicking any reference opens its containing file's source preview directly at that line. For JavaScript/TypeScript (`support_status: "unsupported"`), the UI explicitly states that reference analysis is unavailable instead of showing "No references".
- **Cross-feature navigation:** **Open in Architecture** selects the containing file in Architecture Explorer; **Analyze impact** opens Architecture Explorer and runs Change Impact Analysis on that exact `file_id` (even when the file is outside the 120-node UI graph cap).
- **Index management:** Handles `ready`, `empty`, `not_built`, `failed`, and unindexed `404` states cleanly, with an explicit **Rebuild symbols** button (`POST /symbols/index`).

## Access Control Note

CodeForge AI is currently a local single-user application with no authentication or user-ownership middleware. Repository scoping enforces `analysis_id` isolation across projects, but API auth is intentionally outside Phase 7A scope.

## Limitations

- Static analysis cannot prove runtime behavior, dynamic dispatch, monkey-patching, reflection, or configuration-driven loading.
- JS/TS symbol extraction is conservative regex (object methods, computed names, TypeScript interfaces/types, and re-exports like `export { Foo } from './other'` are not extracted or resolved). Separate trailing `export default Identifier;`, `export { Identifier };`, `export { Identifier as default };`, and `export { A, B };` statements *are* recognized conservatively when updating existing extracted symbol records (no duplicates created).
- JS/TS reference resolution is explicitly unsupported without a full parser/typechecker.
- Python `ast.Attribute` matches are name-only and ambiguous when multiple classes share a method/attribute name.
- Python conditional or computed `importlib.import_module(expr)` calls are not resolved.
