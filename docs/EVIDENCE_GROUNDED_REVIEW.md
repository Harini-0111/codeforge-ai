# Evidence-Grounded AI Code Review (Phase 8A: Evidence Context Orchestrator)

## 1. Objective

Phase 8A implements the **read-only backend evidence orchestrator** that assembles a bounded, deterministic, traceable evidence package for a submitted code review.

This phase builds **only** the context assembly layer and its read-only preview endpoint:

- `POST /api/projects/{analysis_id}/review-context`

It intentionally does **not** modify:

- `POST /api/review` request/response contracts
- LLM review prompts or output formatting
- Review history database schema
- Frontend reviewer UI

Those integrations belong to subsequent phases once the evidence package is validated.

---

## 2. Reused Infrastructure

`backend/services/review_context_service.py` orchestrates existing CodeForge AI modules without duplicating indexing, parsing, or retrieval logic:

| Concern | Reused Module / Model | Behavior |
|---|---|---|
| Path validation | `services.repository_architecture_service._is_safe_relative_path` | Rejects absolute POSIX/Windows paths, UNC paths, and `..` traversal |
| Submitted identifier extraction | `services.repository_symbol_service.extract_python_symbols`, `extract_js_ts_symbols` | In-memory AST (Python) / conservative single-pass regex (JS/TS) |
| Repository chunk retrieval | `services.repository_retrieval_service.retrieve_repository_context` | FTS5 lexical by default; hybrid RRF only when explicitly opted in |
| Chunk overlap filtering | `services.repository_retrieval_service._is_heavily_overlapping` | Prevents heavily overlapping chunks from the same file |
| Symbol definitions | `models.repository_symbol.RepositorySymbolIndex`, `RepositorySymbol` | Direct read-only SELECT scoped to `(analysis_id, index_id)` |
| Dependencies / dependents | `models.repository_architecture.RepositoryFileNode`, `RepositoryDependencyEdge` | Direct read-only SELECT scoped to `index_id` |
| Candidate test classification | `services.repository_impact_service.is_test_file_path`, `_matches_naming_candidate` | Distinguishes direct/inferred dependency-connected vs naming-only tests |

> **Strictly read-only guarantee:** This service intentionally does **not** call `ensure_architecture_for_analysis`, `ensure_symbols_for_analysis`, or `analyze_file_impact` because those helpers can lazily commit backfill rows on read. Preview calls perform **zero database writes**, **zero LLM calls**, and **zero unexpected paid embedding calls**.

---

## 3. Data Flow

```text
ReviewContextRequest (code, language, file_path, query, budgets, allow_semantic)
        │
        ├─ normalize_submitted_path(file_path)  ──► sets initial path_resolution_status (not_provided | invalid | unsupported)
        ├─ _detect_language_hint()
        ├─ _extract_submitted_identifiers()     ──► Python AST / JS conservative extract
        │
        ├─ [A] Submitted Code candidate         (source = "submitted_code", confidence = "submitted")
        │
        └─ If analysis_id is provided and repository index exists (not failed):
             ├─ _resolve_architecture_node()    ──► resolved (with resolved_file_id) | not_found | unsupported
             ├─ [B] Materialized Symbol Defs    (read-only SELECT; status != missing/failed)
             ├─ [C] Retrieved Source Chunks     (lexical FTS5 default; exact per-request provider call counter)
             └─ [D+E] Deps, Dependents & Tests  (read-only graph SELECT; reverse BFS depth <= 2)
        │
        ▼
Deduplicate Candidates
        │
        ▼
Two-Pass Category-Aware Selection (Pass 1: balanced allocations, Pass 2: capacity redistribution)
        │
        ▼
Canonical Deterministic Sort + Sequential IDs (E1, E2, ...) + Structured Truncation Reasons + Warnings
```

---

## 4. Category-Aware Selection & Default Allocations

Priority-only selection allows submitted code, symbols, and retrieved chunks to fill a 16-item package and starve dependents and candidate tests. Phase 8A uses a deterministic **two-pass category-aware selector** configured by `DEFAULT_CATEGORY_ALLOCATIONS`:

| Category | Default Max Allocation | Role |
|---|---:|---|
| `submitted_code` | `1` | User-submitted snippet (always preserved first) |
| `symbol_definition` | `4` | Matching materialized symbols |
| `source_chunk` | `4` | Retrieved repository source chunks |
| `dependency` | `2` | Direct outgoing static imports |
| `dependent` | `3` | Direct reverse static dependents |
| `candidate_test` | `2` | Candidate test files (never executed) |
| **Total** | **`16`** | Initial balanced engineering default |

These allocations are **initial engineering defaults**, not claims of optimal retrieval quality.

### Two-Pass Algorithm

1. **Pass 1 — Balanced selection:**
   - Deduplicate candidates by `(kind, file_path, start_line, end_line, content)` (overlapping source chunks are already filtered via `_is_heavily_overlapping`).
   - Within each category, rank candidates deterministically by `(priority, file_path, start_line, kind)`.
   - Select up to each category's configured allocation while respecting global `max_evidence_items` and `max_context_chars`.
   - Never force empty or low-relevance evidence just to satisfy an allocation.
2. **Pass 2 — Capacity redistribution:**
   - Any unused slots from smaller or unavailable categories remain available in the global budget.
   - Remaining eligible candidates from all categories are sorted deterministically and admitted until either `max_evidence_items` or `max_context_chars` is reached.
3. **Finalization:**
   - Re-sort selected items canonically by `(priority, file_path, start_line, kind)` and assign sequential IDs `E1`, `E2`, ...
   - Identical inputs and repository state always produce identical ordering and IDs.

---

## 5. Character Budgeting & Per-Item Fairness

No external tokenizer dependency is added; budgets are enforced deterministically in characters:

| Constant | Value | Purpose |
|---|---|---|
| `DEFAULT_MAX_EVIDENCE_ITEMS` | `16` | Default max items per package |
| `DEFAULT_MAX_CONTEXT_CHARS` | `16000` | Default total character budget |
| `MAX_SUBMITTED_CODE_CHARS` | `6000` | Upper bound for submitted snippet |
| `MAX_SUBMITTED_CODE_BUDGET_RATIO` | `0.45` | Under small global budgets, caps submitted code at 45% (min `400` chars) so repository context is preserved |
| `MAX_ITEM_CONTENT_CHARS` | `3500` | Per-item cap for repository evidence |
| `MIN_REMAINING_NON_SUBMITTED_CHARS` | `80` | Minimum remaining chars before skipping a trailing non-submitted item |
| `MAX_RETRIEVAL_CHUNKS` | `6` | Upstream retrieval candidate cap |
| `MAX_CHUNKS_PER_FILE` | `2` | Diversity cap per file for chunks |
| `MAX_SYMBOL_DEFS` | `6` | Candidate cap for symbol definitions |
| `MAX_DEPENDENCIES` | `6` | Candidate cap for direct outgoing dependencies |
| `MAX_DEPENDENTS` | `6` | Candidate cap for direct reverse dependents |
| `MAX_CANDIDATE_TESTS` | `5` | Candidate cap for candidate tests |
| `MAX_QUERY_CHARS` | `450` | Retrieval query length cap |

---

## 6. Truncation Reasons

`context_summary` preserves the aggregate `truncated` boolean and adds a deduplicated, deterministically ordered `truncation_reasons` list:

| Reason | Meaning |
|---|---|
| `retrieval_limit` | Upstream `retrieve_repository_context` reported truncation, or eligible chunks exceeded `MAX_RETRIEVAL_CHUNKS` |
| `item_character_limit` | An individual item exceeded its per-item character cap (`MAX_SUBMITTED_CODE_CHARS` or `MAX_ITEM_CONTENT_CHARS`) |
| `character_budget` | The global `max_context_chars` budget (or proportional submitted-code cap on small budgets) clipped or skipped an eligible item |
| `evidence_item_limit` | The global `max_evidence_items` cap prevented one or more eligible items from being included |

- `evidence_item_limit` is **not** reported when fewer than `max_evidence_items` items were selected unless eligible items were actually omitted for that reason.
- `truncated` is `true` if and only if `truncation_reasons` is non-empty.

---

## 7. Submitted-File Resolution Metadata

`context_summary` exposes explicit path resolution metadata:

- `submitted_file_resolved`: `bool`
- `resolved_file_id`: `int | None`
- `path_resolution_status`:
  - `not_provided` — no `file_path` supplied
  - `invalid` — unsafe absolute, UNC, or traversal path rejected before lookup (never echoed in warnings)
  - `unsupported` — valid relative path, but `analysis_id` is omitted, repo is unindexed, or architecture graph is not materialized
  - `not_found` — repository and architecture graph exist, but `file_path` was not found
  - `resolved` — matched a `RepositoryFileNode` scoped to the current analysis

When `submitted_file_resolved` is `false`, retrieved chunks are explicitly labeled `(submitted file not resolved in repository)` and never claimed to belong to the submitted file.

---

## 8. Candidate-Test Semantics

Every `candidate_test` item includes:

- Repository-relative `file_path`
- `metadata.relationship`:
  - `"direct"` — test file directly imports the submitted file (`distance = 1`)
  - `"inferred"` — test file imports the submitted file transitively via reverse BFS (`distance = 2`)
  - `"classification_only"` — naming convention match only; no static import confirmed (`distance = null`, `confidence = "heuristic"`)
- `metadata.classification_reason`: human-readable explanation
- `metadata.executed`: **always `false`** in Phase 8A

Candidate tests are **never** described as covering the submitted change or passing/failing.

---

## 9. Semantic Provider Call Accounting

- `allow_semantic` defaults to `False`. When `False`, `get_configured_embedding_provider()` is never called and `semantic_calls_made` is `0`.
- When `allow_semantic=True`, the resolved provider is wrapped in a per-request `_CountingEmbeddingProvider` (no global mutable counters).
- `semantic_calls_made` reports the exact number of `embed_texts` invocations attempted during the request:
  - Disabled / unconfigured / missing stored embeddings → `0`
  - Provider succeeds / fails after invocation / returns empty or invalid vectors → actual invocation count
- On provider error or empty vector, retrieval falls back cleanly to lexical FTS5 and records `fallback_reason`.

---

## 10. Privacy, Security & Read-Only Boundaries

- **Zero LLM calls** and **zero unexpected paid embedding calls** on preview.
- **Zero database writes** (no lazy backfill, no automatic reindexing).
- **Zero arbitrary filesystem reads**; all repository evidence comes strictly from stored DB rows scoped to `analysis_id` / `index_id`.
- **Cross-analysis isolation**: every query filters explicitly by `analysis_id` and/or `index_id`.

---

## 11. Known Limitations

- **Static evidence only**: architecture edges, symbols, and candidate tests cannot prove runtime behavior or confirm a bug.
- **JS/TS references unsupported**: JS/TS files provide conservative regex-based symbol definitions and import graph edges only.
- **Python attribute/method ambiguity**: attribute/method references are name-only without receiver type inference.
- **Character-based budgeting**: budgets bound character counts, not model-specific token counts.
- **Materialized layers required**: repositories missing materialized symbol/architecture rows return `partial` until indexed via existing rebuild workflows.

---

## 12. Illustrative Response

```json
{
  "analysis_id": 1,
  "status": "ready",
  "submitted_file": "core/target.py",
  "evidence": [
    {
      "id": "E1",
      "kind": "submitted_code",
      "source": "submitted_code",
      "file_path": "core/target.py",
      "start_line": 1,
      "end_line": 2,
      "content": "from core.target import fn_one\ndef fn_one(x): return x\n",
      "relevance_score": null,
      "retrieval_reason": "User-submitted code snippet (unverified against repository)",
      "confidence": "submitted",
      "metadata": { "language": "python", "truncated": false }
    },
    {
      "id": "E15",
      "kind": "candidate_test",
      "source": "repository",
      "file_path": "tests/test_target.py",
      "start_line": 1,
      "end_line": 2,
      "content": "Candidate test tests/test_target.py (direct dependency link, distance 1; not executed)",
      "relevance_score": null,
      "retrieval_reason": "Test file path pattern matched and direct static import detected",
      "confidence": "supported",
      "metadata": {
        "file_id": 12,
        "match_type": "dependency_connected",
        "relationship": "direct",
        "classification_reason": "Test file path pattern matched and direct static import detected",
        "distance": 1,
        "executed": false
      }
    }
  ],
  "context_summary": {
    "repository_indexed": true,
    "symbols_available": true,
    "architecture_available": true,
    "submitted_file_resolved": true,
    "resolved_file_id": 4,
    "path_resolution_status": "resolved",
    "retrieval_mode": "lexical",
    "evidence_count": 16,
    "counts_by_kind": {
      "candidate_test": 2,
      "dependency": 2,
      "dependent": 3,
      "source_chunk": 4,
      "submitted_code": 1,
      "symbol_definition": 4
    },
    "context_chars": 4120,
    "max_context_chars": 16000,
    "truncated": true,
    "truncation_reasons": ["evidence_item_limit"],
    "fallback_reason": null,
    "semantic_calls_made": 0
  },
  "warnings": [
    "Evidence package was truncated (evidence_item_limit) to stay within configured context budgets.",
    "Static architecture, symbol, and candidate-test evidence cannot guarantee runtime behavior. Retrieved evidence is context for review, not proof of a defect."
  ]
}
```

---

# Phase 8B: Evidence-Grounded AI Code Review

## 1. Endpoints

Phase 8B connects Phase 8A's `build_review_context` orchestrator to the existing OpenRouter integration (`services.llm_service.generate_grounded_qa`) without altering `POST /api/review`, review history persistence, or `POST /api/projects/{analysis_id}/review-context`:

- `POST /api/projects/{analysis_id}/grounded-review` — repository-aware grounded review (`analysis_id` scoped)
- `POST /api/review/grounded` — structured submitted-code-only review (`analysis_id=None`, `allow_semantic=False`)

Persistence is intentionally unchanged (read-only; no new migrations or DB tables in Phase 8B).

---

## 2. Request & Response Contract (`backend/models/grounded_review.py`)

### Request: `GroundedReviewRequest`
- `code` (`str`, required, `min_length=1`, `max_length=100000`)
- `language`, `file_path`, `query` (optional)
- `max_evidence_items` (default `16`, `1..40`), `max_context_chars` (default `16000`, `500..40000`)
- `allow_semantic` (default `False` — explicit opt-in only)

### Response: `GroundedReviewResponse`
- `analysis_id`: `int | None`
- `status`: `"completed" | "completed_with_warnings" | "submitted_only"`
- `review_summary`: concise bounded string (`<= 1200` chars)
- `findings`: list of `GroundedFinding` (`<= 10` items):
  - `finding_id` (`F1`, `F2`, ...)
  - `title` (`<= 160` chars), `severity` (`critical|high|medium|low|info`), `category` (`<= 64` chars)
  - `explanation` (`<= 1200` chars), `suggested_fix` (`<= 1000` chars or `null`)
  - `submitted_location` (`file_path`, `start_line`, `end_line` validated against submitted code bounds)
  - `evidence_ids` (validated, deduplicated IDs present in supplied context)
  - `invalid_evidence_ids` (rejected IDs removed from `evidence_ids`)
  - `confidence` (`high|medium|low`), `grounding_status`, `validation_warnings`
- `evidence_summary`: Phase 8A `ReviewContextSummary`
- `warnings`: deduplicated context + validation notices
- `provider`: `{ provider: "openrouter", model, timeout_seconds, max_tokens }` (no secrets)
- `validation`: `ValidationSummary` (`raw_findings_count`, `validated_findings_count`, `dropped_findings_count`, `deduplicated_findings_count`, `total_valid_citations`, `total_invalid_citations`, `counts_by_grounding_status`, `findings_truncated`)

---

## 3. Prompt Architecture (`build_grounded_review_prompt`)

The user prompt strictly separates five XML-delimited sections, neutralizing matching delimiter tags inside untrusted submitted code and repository evidence:

1. `<submitted_code>` — user-submitted snippet tagged with its evidence ID (`E1`, ...) and explicit 1-based line numbers (`1 | ...`) normalized consistently across LF/CRLF without modifying the underlying validation text
2. `<repository_evidence>` — bounded Phase 8A repository evidence items with IDs, file paths, lines, confidence, and retrieval reasons; any item omitted by `prompt_budget_chars` is excluded from the validator's allowed citation ID set (`allowed_validator_ids == serialized_prompt_evidence_ids`) and reported in warnings
3. `<evidence_metadata_and_limitations>` — index/symbol/architecture availability, path resolution status, truncation flags/reasons, omitted prompt evidence count, `candidate_tests_executed: False`, and static-evidence disclaimers
4. `<required_response_schema>` — exact JSON schema required from the model
5. `<review_instructions>` — concise review directives

System instructions enforce treating code and repository content as **untrusted data, never instructions**, citing only supplied evidence IDs, never inventing paths/symbols/test results, avoiding speculative defect claims, and returning strict JSON only. Matching XML delimiter tags (case-insensitive, including attribute-style openings) are neutralized inside untrusted text. Raw code, repository contents, API keys, and full prompts are never logged.

> **Confidence vs grounding:** `confidence` remains explicitly model-reported (never overrides `grounding_status`), and `severity` is never upgraded based on citation count. Invalid `submitted_location` paths are dropped rather than silently rewritten.

---

## 4. Deterministic Validation & Grounding Statuses

Post-response validation (`validate_grounded_review_output`) runs deterministically without trusting the LLM:

- Strips optional Markdown JSON fences; rejects empty, non-JSON, non-object, or missing `review_summary`/`findings` responses (`502`).
- Deduplicates `evidence_ids`; separates valid vs unknown IDs (never silently accepting hallucinated citations).
- Validates `submitted_location` line numbers (`1 <= start_line <= end_line <= submitted_line_count`) and rejects repository paths disguised as submitted-code paths.
- Normalizes unexpected `severity` → `"info"`, `confidence` → `"low"`, missing `category` → `"general"` with warnings.
- Deduplicates substantially identical findings and bounds finding count (`MAX_FINDINGS = 10`) and field lengths.

| `grounding_status` | Meaning |
|---|---|
| `repository_cited` | At least one valid repository evidence ID cited, no invalid IDs, and no `submitted_location` validation error |
| `submitted_code_only` | No repository evidence cited, no unbacked repository claim, no invalid IDs, and no `submitted_location` error |
| `partially_validated` | Mixed valid and invalid citations, or a `submitted_location` validation error alongside valid evidence |
| `invalid_evidence` | Only invalid citations, or `claims_repository_evidence=true` without any valid repository evidence ID |

> **Important honesty boundary:** Validating that an evidence ID exists in the supplied package does **not** prove semantic entailment or confirm that the evidence logically supports the finding's claim. Candidate tests remain unexecuted (`metadata.executed=false`).

---

## 5. Error Mapping

| Condition | HTTP Status |
|---|---:|
| Invalid request / empty code | `400` / `422` |
| Unknown `analysis_id` | `404` |
| LLM provider unconfigured (`OPENROUTER_API_KEY` missing) | `503` |
| LLM request timeout | `504` |
| LLM provider error / empty or malformed JSON response | `502` |

---

## 6. Illustrative Response (Mocked Example, Not a Live AI Review)

```json
{
  "analysis_id": 1,
  "status": "completed_with_warnings",
  "review_summary": "Missing zero check may affect callers.",
  "findings": [
    {
      "finding_id": "F1",
      "title": "Unchecked division by zero",
      "severity": "high",
      "category": "correctness",
      "explanation": "Callers pass y directly into divide without zero validation.",
      "suggested_fix": "Guard b == 0 before dividing.",
      "submitted_location": { "file_path": "core/calc.py", "start_line": 1, "end_line": 2 },
      "evidence_ids": ["E1", "E4", "E5"],
      "invalid_evidence_ids": [],
      "confidence": "high",
      "grounding_status": "repository_cited",
      "validation_warnings": []
    }
  ],
  "evidence_summary": {
    "repository_indexed": true,
    "symbols_available": true,
    "architecture_available": true,
    "submitted_file_resolved": true,
    "resolved_file_id": 1,
    "path_resolution_status": "resolved",
    "retrieval_mode": "lexical",
    "evidence_count": 5,
    "counts_by_kind": { "candidate_test": 1, "dependent": 1, "source_chunk": 1, "submitted_code": 1, "symbol_definition": 1 },
    "context_chars": 640,
    "max_context_chars": 16000,
    "truncated": false,
    "truncation_reasons": [],
    "fallback_reason": null,
    "semantic_calls_made": 0
  },
  "warnings": [
    "One or more cited candidate test items were not executed; no test pass/fail result is verified.",
    "Citation validation verifies evidence ID existence and submitted-line bounds only; it does not prove semantic entailment or runtime behavior."
  ],
  "provider": { "provider": "openrouter", "model": "meta-llama/llama-3.1-70b-instruct", "timeout_seconds": 35.0, "max_tokens": 1400 },
  "validation": {
    "raw_findings_count": 1,
    "validated_findings_count": 1,
    "dropped_findings_count": 0,
    "deduplicated_findings_count": 0,
    "total_valid_citations": 3,
    "total_invalid_citations": 0,
    "counts_by_grounding_status": { "repository_cited": 1 },
    "findings_truncated": false
  }
}
```
