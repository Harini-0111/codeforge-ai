# Change Impact Analysis

Deterministic reverse-dependency impact analysis built directly on CodeForge AI's stored architecture graph (`repository_file_nodes` and `repository_dependency_edges`).

## Purpose

When a developer selects a repository file in the Architecture Explorer and clicks **Analyze impact**, CodeForge AI computes which other modules and tests might be affected by changes to that file — without requiring OpenRouter, embeddings, or internet access.

## Dependency Edge Direction

In `repository_dependency_edges`, a directed edge `(source_file_id -> target_file_id)` means **`source` imports `target`**.

Change Impact Analysis therefore traverses **reverse edges** (`target_file_id -> source_file_id`):
- **Direct dependents (`distance = 1`):** files that directly import the selected file.
- **Indirect dependents (`distance >= 2`):** files that transitively depend on the selected file via one or more intermediate modules.

Files that the selected file *imports* are its outgoing dependencies, not its dependents, and are never counted as impacted.

## Traversal Algorithm (BFS)

- Loads the **complete** stored node and edge tables for the index in two batched SQL queries (no N+1 queries, and **never** restricted to the 120-node UI graph cap).
- Builds a deterministic reverse adjacency map sorted by `(file_path, file_id)`.
- Performs Breadth-First Search (BFS) bounded by `depth` (default `3`, allowed `1`–`5`):
  - Guarantees shortest discovered distance per impacted file.
  - Deduplicates visited files and terminates cleanly on circular dependencies.
  - Counts directed back-edges reaching BFS ancestors as `cycles_encountered`.
  - Sets `has_more_beyond_depth = true` if unvisited reverse dependents exist past `depth`.
  - Truncates the response cleanly at `200` impacted files (`truncated: true`) with an explicit warning.

## Test Discovery Rules

Tests are recognized via directory conventions (`tests/`, `test/`, `__tests__/`) and filename patterns (`test_*.py`, `*_test.py`, `*.test.{js,jsx,ts,tsx}`, `*.spec.{js,jsx,ts,tsx}`), and split honestly into two distinct categories:
- **`dependency_connected`:** test files reached by reverse BFS within the requested depth, with exact distance and shortest path.
- **`naming_candidate`:** unconnected test files whose basename matches the selected module's stem (excluding generic stems like `index`, `main`, `app`, `utils`, `config`). Always labeled as naming match only — never presented as confirmed affected tests.

## API Contract

```text
GET /api/projects/{analysis_id}/architecture/files/{file_id}/impact?depth=3
```

Query parameters:
- `depth` (`int`, default `3`, range `1`–`5`; out-of-range returns `422`).

Error responses:
- `404` — missing analysis, unindexed analysis, invalid `file_id`, or `file_id` belonging to another analysis.
- `422` — invalid `depth` query parameter.

Representative response shape:

```json
{
  "analysis_id": 1,
  "selected_file": { "file_id": 1, "file_path": "services/core.py", "distance": 0, "classification": "selected" },
  "requested_depth": 3,
  "direct_dependents": [],
  "indirect_dependents": [],
  "related_tests": [],
  "dependency_paths": [],
  "impact_edges": [],
  "summary": {
    "direct_dependents_count": 1,
    "indirect_dependents_count": 2,
    "total_dependents_count": 3,
    "dependency_connected_tests_count": 1,
    "naming_candidate_tests_count": 1,
    "max_observed_depth": 2,
    "cycles_encountered": 0,
    "has_more_beyond_depth": false,
    "graph_total_files": 4,
    "graph_total_edges": 3
  },
  "coverage": {
    "python_ast_files": 3,
    "js_conservative_files": 1,
    "metadata_only_files": 0,
    "partial_or_error_files": 1,
    "total_unresolved_imports": 2,
    "index_truncated": false
  },
  "warnings": [
    "Static import analysis does not guarantee runtime behavior. ..."
  ],
  "truncated": false
}
```

## Graph & Frontend Behavior

- Selected file is highlighted with the monochrome primary outline; direct dependents (`d=1`) use amber; indirect dependents (`d>=2`) use steel blue; dependency-connected tests add an emerald dot and dashed border; unrelated nodes/edges dim.
- Only edges belonging to shortest impact paths (`impact_edges`) are highlighted.
- Clicking any impacted file navigates to inspect its symbols and source preview while clearing stale impact state.
- Changing `depth` cancels any prior in-flight request via `AbortController` and uses keyed state (`analysisId:fileId:depth`) to prevent stale overwrites.
- Switching repositories resets impact state cleanly.
- **Back to graph view** / **Exit impact view** returns to normal Architecture Explorer mode.

## Security & Isolation

- Enforces authoritative `RepositoryIndex.analysis_id == analysis_id` scoping on every request.
- Never reads arbitrary filesystem paths or returns absolute local paths.
- Introduces zero new database tables, zero duplicated source code, and zero external dependencies.

## Limitations & Interpretation Guidelines

- Static imports do **not** guarantee runtime behavior or execution paths.
- **Absence of dependents does not mean a change is safe.**
- Dynamic imports (`import(expr)`, `importlib.import_module`), configuration files, environment bindings, reflection, and external consumers may be invisible.
- JS/JSX/TS/TSX uses conservative regex extraction (not a full AST parser); complex re-exports and tsconfig path aliases may be missed.
- Unresolved imports and truncated repository indexes are surfaced explicitly in `coverage` and `warnings`.

## Real-Repository Validation (Isolated Temp SQLite)

Measured locally against the full CodeForge AI repository root (`78` indexed files: `35` Python AST, `27` conservative JS/TS, `16` metadata-only, `0` partial/error, `208` unresolved/external imports) plus a controlled 3-node cycle fixture:

| Case | Selected File | Direct | Indirect | Cycles | Connected Tests | Naming Matches | Time |
|---|---|---:|---:|---:|---:|---:|---:|
| A1 | `backend/database.py` | 12 | 11 | 2 | 5 | 0 | 12.17 ms |
| A2 | `backend/services/repository_index_service.py` | 6 | 1 | 0 | 5 | 0 | 9.17 ms |
| B1 | `frontend/src/components/Icons.jsx` | 9 | 6 | 0 | 3 | 0 | 8.67 ms |
| B2 | `frontend/src/components/RepositoryAssistant.jsx` | 3 | 0 | 0 | 1 | 0 | 8.55 ms |
| C | `README.md` | 0 | 0 | 0 | 0 | 0 | 7.24 ms |
| D | `mod_a.py` (3-node cycle fixture) | 1 | 1 | 1 | 0 | 0 | 9.05 ms |
| E | `backend/services/repository_retrieval_service.py` | 6 | 15 | 3 | 5 | 0 | 8.29 ms |

Observed limitation confirmed in Phase 6 and updated in Phase 7A: literal `React.lazy(() => import('./...'))` calls in `frontend/src/components/CodeReviewer.jsx` are now resolved as `dynamic_literal_import` edges, so `CodeReviewer.jsx` (d=2) and `App.jsx` (d=3) appear as indirect dependents of `RepositoryAssistant.jsx`. Computed dynamic imports remain unresolved.

## Optional AI Impact Explanation (Deferred)

An AI impact-explanation endpoint (`.../impact/explain`) was intentionally deferred in this phase because the deterministic shortest paths, direct/indirect grouping, test classification, and coverage warnings already explain *why* each module appears, and the Architecture Explorer already offers optional grounded repo-level explanation via `POST /api/projects/{analysis_id}/architecture/explain`. Keeping impact analysis purely deterministic avoids redundant LLM calls and works fully offline.
