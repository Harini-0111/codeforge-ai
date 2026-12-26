# Hybrid Repository Retrieval Architecture

This document describes CodeForge AI's optional hybrid retrieval architecture, combining the existing SQLite FTS5 lexical pipeline with opt-in dense semantic embeddings stored directly in SQLite.

## Why This Approach

Before selecting an architecture, we evaluated the practical constraints of a local developer workstation (Windows, Python 3.14, SQLite, zero external infrastructure):

- **No heavy vector database:** Adding Chroma, Pinecone, FAISS, or PyTorch/ONNX would introduce large native dependencies or paid infrastructure without benefiting small-to-medium repositories.
- **Zero new Python packages:** Reuses the already-installed `openai` SDK (against OpenRouter's `/embeddings` endpoint) plus stdlib `struct` and `math` for little-endian `float32` BLOB storage and exact cosine similarity inside SQLite.
- **Privacy by default:** `CODEFORGE_EMBEDDING_PROVIDER` defaults to `"none"`. No repository text is sent to an external embedding endpoint unless the developer explicitly opts in.
- **Resilient fallback:** If the embedding provider is disabled, unconfigured, missing vectors, or experiencing an outage, retrieval falls back cleanly to `fts5_bm25` and records `fallback_reason`.

## Architecture Before vs After

### Before (Lexical Only)
```text
Question -> Query preprocessing -> SQLite FTS5 (BM25) -> Heuristic reranking -> Context budget -> OpenRouter Q&A -> Validated Citations
```

### After (Optional Hybrid RRF with Lexical Fallback)
```text
Question
  ├── SQLite FTS5 (BM25 + exact identifier, definition, filename, path signals)
  └── Optional embedding query (OpenRouter text-embedding-3-small)
        └── Exact cosine scan over repository_chunk_embeddings (SQLite BLOB)
            ↓
  Weighted Reciprocal Rank Fusion (k=60, w_lex=1.0, w_sem=0.45, def boost=+0.006)
            ↓
  Doc damping, duplicate/overlap suppression, per-file cap, character budget
            ↓
  Existing OpenRouter Q&A + strict citation validation + chunk preview endpoint
```

If semantic retrieval is unavailable, only the lexical branch executes (`retrieval_method = "fts5_bm25"`).

## Storage Schema

Additive table `repository_chunk_embeddings` (auto-created by `Base.metadata.create_all`, no destructive migration required):

- `id`, `index_id` (FK → `repository_indexes.id`, `ON DELETE CASCADE`)
- `chunk_id` (FK → `repository_chunks.id`, `ON DELETE CASCADE`)
- `provider`, `model`, `dimensions`
- `embedding_blob` (`LargeBinary`: packed little-endian `float32` vector; `1536 * 4 = 6 KB` per chunk, ~`528 KB` for 88 chunks)
- `created_at` (naive UTC)
- Unique constraint on `(chunk_id, provider, model)`

All retrieval queries enforce repository isolation via authoritative SQL joins through `repository_chunks` and `repository_indexes`.

## Configuration (Environment Variables)

| Variable | Default | Purpose |
|---|---|---|
| `CODEFORGE_EMBEDDING_PROVIDER` | `none` | Set to `openrouter` to opt into semantic embeddings |
| `CODEFORGE_EMBEDDING_MODEL` | `openai/text-embedding-3-small` | Optional OpenRouter embedding model override |
| `OPENROUTER_API_KEY` | *(existing)* | Reused when `CODEFORGE_EMBEDDING_PROVIDER=openrouter` |

> **Privacy note:** Enabling `CODEFORGE_EMBEDDING_PROVIDER=openrouter` sends already-filtered, non-secret eligible chunk text (excluding `.env`, credentials, binaries, and runtime `storage/`) to OpenRouter's `/embeddings` API.

## API Additions

- `POST /api/projects/{analysis_id}/index/embeddings?force=false`
  - Generates and stores embeddings incrementally for a `ready` repository index (or rebuilds them when `force=true`).
  - Returns `RepositoryIndexResponse` with `semantic_status` (`disabled` | `missing` | `partial` | `ready`), `embedded_chunks_count`, `embedding_provider`, and `embedding_model`.
  - Never modifies or rolls back the FTS5 lexical index if embedding fails.
  - Status codes: `200` OK, `404` missing analysis/index, `409` index not ready, `503` provider disabled/unconfigured, `502` provider request error.
- `RepositoryRetrievalResponse` adds optional `fallback_reason`.
- `RepositoryQAResponse` adds optional `retrieval_method` and `retrieval_fallback_reason`.

## Measured Evaluation (Real `analysis_id=1`, 35 Files / 88 Chunks)

Evaluated on an **isolated copy** of `backend/codeforge.db` using real `openai/text-embedding-3-small` embeddings (`88/88` chunks embedded in `4.13s`–`7.96s`). Latency includes live HTTPS embedding calls for semantic/hybrid modes.

| Benchmark | Mode | Hit@1 | Hit@3 | Hit@5 | Recall@5 | MRR@5 | Avg Latency |
|---|---|---:|---:|---:|---:|---:|---:|
| Frozen 28 | `fts5_bm25` (baseline) | 21/28 (75.0%) | 28/28 (100.0%) | 28/28 (100.0%) | 95.9% | 0.8571 | 42.5 ms |
| Frozen 28 | `semantic_cosine` (only) | 17/28 (60.7%) | — | 26/28 (92.9%) | 87.9% | 0.7423 | 685.2 ms |
| Frozen 28 | `hybrid_fts5_rrf` (`1.0 / 1.0`) | 20/28 (71.4%) | — | 28/28 (100.0%) | 95.7% | 0.8452 | 645.1 ms |
| Frozen 28 | `hybrid_fts5_rrf` (`1.0 / 0.45` + def boost) | **22/28 (78.6%)** | 28/28 (100.0%) | 28/28 (100.0%) | 95.7% | **0.8810** | 736.7 ms |
| Paraphrase 10 | `fts5_bm25` (baseline) | **9/10 (90.0%)** | 10/10 (100.0%) | 10/10 (100.0%) | 90.0% | **0.9500** | 118.0 ms |
| Paraphrase 10 | `semantic_cosine` (only) | 7/10 (70.0%) | — | 9/10 (90.0%) | 85.0% | 0.7750 | 598.8 ms |
| Paraphrase 10 | `hybrid_fts5_rrf` (`1.0 / 0.45` + def boost) | 8/10 (80.0%) | 10/10 (100.0%) | 10/10 (100.0%) | 90.0% | 0.9000 | 944.2 ms |
| Combined 38 | `fts5_bm25` (baseline) | 30/38 (78.9%) | 38/38 (100.0%) | 38/38 (100.0%) | **94.3%** | 0.8816 | **70.2 ms** |
| Combined 38 | `hybrid_fts5_rrf` (`1.0 / 0.45` + def boost) | 30/38 (78.9%) | 38/38 (100.0%) | 38/38 (100.0%) | 94.2% | **0.8860** | 801.3 ms |

*(Note: `Hit@3` was not printed in the initial unweighted `1.0 / 1.0` run.)*

## Key Takeaways & Known Limitations

- **Equal-weight RRF hurt precision:** Giving embeddings equal vote (`1.0 / 1.0`) diluted exact-identifier and `def` matches on code search.
- **Weighted RRF recovered and improved code precision:** Favoring lexical rank (`1.0` vs `0.45`) with a small exact-definition tie-breaker improved the frozen 28-query benchmark (`Hit@1: 75.0% → 78.6%`, `MRR@5: 0.8571 → 0.8810`) and preserved zero-overlap semantic recall (verified via unit test).
- **Sample-size caveat:** 38 queries across 35 files (88 chunks) is too small to generalize broadly to large multi-thousand-file repositories.
- **Latency trade-off:** Live API embeddings add ~600–850 ms per query versus ~40–120 ms for local SQLite FTS5.
- **Exact scan scaling:** Pure-Python cosine scan over SQLite BLOBs is fast for hundreds to a few thousand chunks, but larger codebases would eventually benefit from `numpy` or an approximate nearest-neighbor index.
- **No external egress by default:** Semantic mode remains opt-in (`CODEFORGE_EMBEDDING_PROVIDER=openrouter`).
