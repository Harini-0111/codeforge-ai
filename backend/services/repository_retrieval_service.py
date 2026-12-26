from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session

from models.project_analysis import ProjectAnalysis
from models.repository_index import (
    RepositoryChunk,
    RepositoryChunkEmbedding,
    RepositoryIndex,
)
from models.repository_retrieval import (
    RepositoryRetrievalResponse,
    RetrievedChunk,
)
from services.embedding_service import (
    EmbeddingProvider,
    EmbeddingProviderError,
    cosine_similarity,
    get_configured_embedding_provider,
    unpack_vector,
)

RETRIEVAL_METHOD = "fts5_bm25"
HYBRID_RETRIEVAL_METHOD = "hybrid_fts5_rrf"
SEMANTIC_ONLY_METHOD = "semantic_cosine"
RRF_K = 60
DEFAULT_LEXICAL_RRF_WEIGHT = 1.0
DEFAULT_SEMANTIC_RRF_WEIGHT = 0.45
FTS_TABLE_NAME = "repository_chunks_fts"

MAX_QUERY_LENGTH = 500
DEFAULT_CANDIDATE_LIMIT = 40
DEFAULT_MAX_RESULTS = 8
DEFAULT_MAX_CONTEXT_CHARS = 14_000
DEFAULT_MAX_CHUNKS_PER_FILE = 3
OVERLAP_SUPPRESSION_RATIO = 0.7

QUESTION_STOP_WORDS = {
    "a",
    "about",
    "all",
    "an",
    "and",
    "any",
    "are",
    "as",
    "at",
    "be",
    "been",
    "being",
    "but",
    "by",
    "can",
    "could",
    "define",
    "defined",
    "defines",
    "did",
    "do",
    "does",
    "done",
    "for",
    "from",
    "handle",
    "handled",
    "handles",
    "here",
    "how",
    "i",
    "if",
    "implement",
    "implemented",
    "implements",
    "in",
    "into",
    "is",
    "it",
    "its",
    "may",
    "me",
    "might",
    "my",
    "of",
    "on",
    "or",
    "our",
    "should",
    "some",
    "that",
    "the",
    "there",
    "these",
    "this",
    "those",
    "to",
    "use",
    "used",
    "uses",
    "was",
    "we",
    "were",
    "what",
    "when",
    "where",
    "which",
    "who",
    "whom",
    "why",
    "will",
    "with",
    "work",
    "working",
    "works",
    "would",
    "you",
    "your",
}

DOC_QUERY_TERMS = {
    "doc",
    "docs",
    "documentation",
    "markdown",
    "readme",
    "setup",
    "install",
    "installation",
    "license",
}

RAW_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_./-]+")
WORD_SPLIT_PATTERN = re.compile(r"[A-Za-z0-9]+")
CAMEL_SPLIT_1 = re.compile(r"([a-z0-9])([A-Z])")
CAMEL_SPLIT_2 = re.compile(r"([A-Z]+)([A-Z][a-z])")
FILENAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+\.[A-Za-z0-9]{1,10}$")


class RetrievalAnalysisNotFoundError(LookupError):
    """Raised when the requested project analysis does not exist."""


class RepositoryIndexNotFoundError(LookupError):
    """Raised when no repository index exists for the analysis."""


class RepositoryIndexNotReadyError(RuntimeError):
    """Raised when retrieval is attempted on a failed repository index."""


@dataclass(frozen=True)
class RankingWeights:
    bm25: float = 0.35
    coverage: float = 0.20
    identifier: float = 0.18
    definition: float = 0.10
    filename: float = 0.10
    path: float = 0.07
    doc_multiplier: float = 0.40


DEFAULT_RANKING_WEIGHTS = RankingWeights()


@dataclass(frozen=True)
class RetrievalConfig:
    candidate_limit: int = DEFAULT_CANDIDATE_LIMIT
    max_results: int = DEFAULT_MAX_RESULTS
    max_context_chars: int = DEFAULT_MAX_CONTEXT_CHARS
    max_chunks_per_file: int = DEFAULT_MAX_CHUNKS_PER_FILE
    weights: RankingWeights = DEFAULT_RANKING_WEIGHTS


DEFAULT_RETRIEVAL_CONFIG = RetrievalConfig()


@dataclass(frozen=True)
class ProcessedQuery:
    original: str
    search_terms: list[str]
    exact_identifiers: list[str]
    filename_tokens: list[str]
    path_tokens: list[str]
    phrases: list[str]
    asks_for_docs: bool
    fts_expression: str


def check_fts5_available(connection_or_engine: Connection | Engine) -> bool:
    if isinstance(connection_or_engine, Engine):
        with connection_or_engine.connect() as conn:
            return _check_fts5_on_connection(conn)
    return _check_fts5_on_connection(connection_or_engine)


def _check_fts5_on_connection(conn: Connection) -> bool:
    try:
        conn.execute(
            text(
                "CREATE VIRTUAL TABLE IF NOT EXISTS _fts5_probe "
                "USING fts5(x)"
            )
        )
        conn.execute(text("DROP TABLE IF EXISTS _fts5_probe"))
        return True
    except Exception:
        return False


def ensure_fts_table(target: Engine | Connection) -> None:
    """Create the FTS5 virtual table idempotently if it does not exist."""
    ddl = text(
        f"""
        CREATE VIRTUAL TABLE IF NOT EXISTS {FTS_TABLE_NAME} USING fts5(
            content,
            file_path,
            language,
            index_id UNINDEXED,
            analysis_id UNINDEXED,
            tokenize='porter unicode61'
        )
        """
    )
    if isinstance(target, Engine):
        with target.begin() as conn:
            conn.execute(ddl)
    else:
        target.execute(ddl)


def backfill_fts_index(target: Engine | Connection) -> dict[str, int]:
    """Synchronize existing repository_chunks rows into repository_chunks_fts."""
    if isinstance(target, Engine):
        with target.begin() as conn:
            return _backfill_on_connection(conn)
    return _backfill_on_connection(target)


def _backfill_on_connection(conn: Connection) -> dict[str, int]:
    ensure_fts_table(conn)
    tables = {
        row[0]
        for row in conn.execute(
            text("SELECT name FROM sqlite_master WHERE type='table'")
        ).fetchall()
    }
    if "repository_chunks" not in tables or "repository_indexes" not in tables:
        return {"removed": 0, "inserted": 0}

    # Remove stale or mismatched FTS rows whose authoritative chunk no longer matches.
    removed = conn.execute(
        text(
            f"""
            DELETE FROM {FTS_TABLE_NAME}
            WHERE rowid NOT IN (SELECT id FROM repository_chunks)
               OR EXISTS (
                   SELECT 1
                   FROM repository_chunks c
                   JOIN repository_indexes ri ON ri.id = c.index_id
                   WHERE c.id = {FTS_TABLE_NAME}.rowid
                     AND (
                         CAST({FTS_TABLE_NAME}.index_id AS INTEGER) != c.index_id
                         OR CAST({FTS_TABLE_NAME}.analysis_id AS INTEGER) != ri.analysis_id
                     )
               )
            """
        )
    ).rowcount or 0

    inserted = conn.execute(
        text(
            f"""
            INSERT INTO {FTS_TABLE_NAME}(rowid, content, file_path, language, index_id, analysis_id)
            SELECT c.id, c.content, c.file_path, c.language, c.index_id, ri.analysis_id
            FROM repository_chunks c
            JOIN repository_indexes ri ON ri.id = c.index_id
            WHERE c.id NOT IN (SELECT rowid FROM {FTS_TABLE_NAME})
            """
        )
    ).rowcount or 0

    return {"removed": int(removed), "inserted": int(inserted)}


def delete_fts_for_index(db: Session, index_id: int) -> None:
    """Remove all FTS rows for a repository index using authoritative chunk IDs."""
    db.execute(
        text(
            f"DELETE FROM {FTS_TABLE_NAME} "
            "WHERE rowid IN (SELECT id FROM repository_chunks WHERE index_id = :index_id)"
        ),
        {"index_id": index_id},
    )


def insert_fts_chunks(
    db: Session,
    analysis_id: int,
    index_id: int,
    chunks: Sequence[RepositoryChunk],
) -> None:
    """Insert chunk rows into FTS5 within the caller's transaction."""
    if not chunks:
        return
    stmt = text(
        f"""
        INSERT INTO {FTS_TABLE_NAME}(rowid, content, file_path, language, index_id, analysis_id)
        VALUES (:rowid, :content, :file_path, :language, :index_id, :analysis_id)
        """
    )
    payload = [
        {
            "rowid": chunk.id,
            "content": chunk.content,
            "file_path": chunk.file_path,
            "language": chunk.language,
            "index_id": index_id,
            "analysis_id": analysis_id,
        }
        for chunk in chunks
    ]
    db.execute(stmt, payload)


def _split_camel_and_snake(token: str) -> list[str]:
    spaced = token.replace("_", " ").replace("-", " ").replace("/", " ").replace(".", " ")
    spaced = CAMEL_SPLIT_1.sub(r"\1 \2", spaced)
    spaced = CAMEL_SPLIT_2.sub(r"\1 \2", spaced)
    return [part.lower() for part in WORD_SPLIT_PATTERN.findall(spaced) if part]


def _lite_stem(word: str) -> str:
    """Lightweight generic suffix normalization for lexical scoring."""
    w = word.lower()
    if len(w) <= 3:
        return w
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith(("ses", "xes", "zes")) and len(w) > 4:
        return w[:-2]
    if w.endswith(("sis", "ses")) and len(w) > 4:
        return w[:-2]
    if w.endswith("ing") and len(w) > 5:
        base = w[:-3]
        if len(base) >= 2 and base[-1] == base[-2]:
            base = base[:-1]
        return base
    if w.endswith("ed") and len(w) > 4:
        base = w[:-2]
        if len(base) >= 2 and base[-1] == base[-2]:
            base = base[:-1]
        return base[:-1] if base.endswith("e") and len(base) > 3 else base
    if w.endswith("e") and len(w) > 4:
        return w[:-1]
    if w.endswith("s") and not w.endswith("ss") and len(w) > 3:
        return w[:-1]
    return w


def _term_matches_text(term: str, raw_text: str, text_stems: set[str]) -> bool:
    if term in raw_text:
        return True
    stem = _lite_stem(term)
    if stem in text_stems:
        return True
    if len(stem) >= 5 and any(s.startswith(stem) or stem.startswith(s) for s in text_stems if len(s) >= 5):
        return True
    return False


def _quote_fts_token(value: str) -> str:
    escaped = value.replace('"', '""')
    return f'"{escaped}"'


def _unique_preserve_order(items: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def preprocess_query(query: str) -> ProcessedQuery:
    if not isinstance(query, str):
        raise ValueError("Query must be a string")

    cleaned = query.strip()
    if not cleaned:
        raise ValueError("Query must not be empty")
    if len(cleaned) > MAX_QUERY_LENGTH:
        raise ValueError(f"Query exceeds maximum length of {MAX_QUERY_LENGTH} characters")

    raw_tokens = RAW_TOKEN_PATTERN.findall(cleaned)
    if not raw_tokens:
        raise ValueError("Query must contain at least one searchable term")

    exact_identifiers: list[str] = []
    filename_tokens: list[str] = []
    path_tokens: list[str] = []
    phrases: list[str] = []
    raw_sub_tokens: list[str] = []

    for token in raw_tokens:
        stripped = token.strip(".,;:/-")
        if not stripped:
            continue

        is_stop_word = stripped.lower() in QUESTION_STOP_WORDS
        is_path = "/" in stripped
        is_filename = bool(FILENAME_PATTERN.match(stripped.split("/")[-1]))
        has_underscore = "_" in stripped
        # Real camelCase / PascalCase has an uppercase letter after index 0
        # (so sentence-initial capitalized words like "How" or "Where" are not treated as identifiers).
        has_internal_upper = len(stripped) > 1 and any(ch.isupper() for ch in stripped[1:])
        has_mixed_case = (
            any(ch.islower() for ch in stripped)
            and has_internal_upper
            and not is_stop_word
        )
        is_acronym = stripped.isupper() and len(stripped) >= 2 and not is_stop_word

        if is_path:
            path_tokens.append(stripped.lower())
            filename_part = stripped.split("/")[-1].lower()
            if FILENAME_PATTERN.match(filename_part):
                filename_tokens.append(filename_part)
            phrases.append(" ".join(_split_camel_and_snake(stripped)))
        elif is_filename:
            filename_tokens.append(stripped.lower())
            phrases.append(" ".join(_split_camel_and_snake(stripped)))
        elif has_underscore or has_mixed_case or is_acronym:
            exact_identifiers.append(stripped)
            if has_underscore or (has_mixed_case and len(raw_tokens) == 1):
                parts = _split_camel_and_snake(stripped)
                if len(parts) > 1:
                    phrases.append(" ".join(parts))

        if has_mixed_case and not has_underscore and not is_path and not is_filename:
            # Preserve joined form (e.g. GitHub -> github, OpenRouter -> openrouter).
            # Only expand split CamelCase words for standalone identifier queries so
            # natural-language questions aren't polluted by accidental substrings like "router".
            joined = stripped.lower()
            raw_sub_tokens.append(joined)
            if len(raw_tokens) == 1:
                split_parts = _split_camel_and_snake(stripped)
                if len(split_parts) > 1:
                    raw_sub_tokens.extend(split_parts)
        else:
            raw_sub_tokens.extend(_split_camel_and_snake(stripped))

    filtered_terms = [
        term
        for term in raw_sub_tokens
        if term not in QUESTION_STOP_WORDS and len(term) >= 2
    ]
    if not filtered_terms:
        filtered_terms = [term for term in raw_sub_tokens if term]

    search_terms = _unique_preserve_order(filtered_terms)
    if not search_terms:
        raise ValueError("Query must contain at least one searchable term")

    exact_identifiers = _unique_preserve_order(exact_identifiers)
    filename_tokens = _unique_preserve_order(filename_tokens)
    path_tokens = _unique_preserve_order(path_tokens)
    phrases = _unique_preserve_order([p for p in phrases if p])

    asks_for_docs = any(term in DOC_QUERY_TERMS for term in search_terms)

    # When the query is strictly an exact identifier (e.g. `resolve_scan_path`),
    # search the exact phrase in FTS5 to avoid matching unrelated partial tokens.
    only_exact_ident = (
        len(raw_tokens) == 1
        and len(exact_identifiers) == 1
        and not filename_tokens
        and not path_tokens
    )
    if only_exact_ident:
        ident = exact_identifiers[0]
        if "_" in ident:
            fts_parts = [_quote_fts_token(" ".join(_split_camel_and_snake(ident)))]
        else:
            fts_parts = [_quote_fts_token(ident.lower())]
    else:
        fts_parts = [_quote_fts_token(term) for term in search_terms]
        for ident in exact_identifiers:
            if "_" not in ident:
                fts_parts.append(_quote_fts_token(ident.lower()))
        for phrase in phrases:
            fts_parts.append(_quote_fts_token(phrase))

    fts_expression = " OR ".join(_unique_preserve_order(fts_parts))

    return ProcessedQuery(
        original=cleaned,
        search_terms=search_terms,
        exact_identifiers=exact_identifiers,
        filename_tokens=filename_tokens,
        path_tokens=path_tokens,
        phrases=phrases,
        asks_for_docs=asks_for_docs,
        fts_expression=fts_expression,
    )


def _contains_definition(content: str, identifier: str) -> bool:
    escaped = re.escape(identifier)
    patterns = (
        rf"^\s*(?:async\s+)?def\s+{escaped}\b",
        rf"^\s*class\s+{escaped}\b",
        rf"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?function\s+{escaped}\b",
        rf"^\s*(?:export\s+(?:default\s+)?)?(?:interface|type|const|let)\s+{escaped}\b",
        rf"^\s*(?:pub\s+)?(?:async\s+)?(?:fn|struct|enum|trait|impl)\s+{escaped}\b",
        rf"^\s*func\s+(?:\([^)]+\)\s*)?{escaped}\b",
    )
    for pattern in patterns:
        if re.search(pattern, content, flags=re.MULTILINE):
            return True
    return False


def _score_candidate(
    processed: ProcessedQuery,
    file_path: str,
    language: str,
    content: str,
    bm25_norm: float,
    weights: RankingWeights,
) -> tuple[float, dict[str, float]]:
    path_lower = file_path.lower()
    filename_lower = path_lower.rsplit("/", 1)[-1]
    stem_lower = filename_lower.rsplit(".", 1)[0]
    stem_tokens = _split_camel_and_snake(stem_lower)
    stem_stems = {_lite_stem(t) for t in stem_tokens}
    path_tokens_list = _split_camel_and_snake(path_lower)
    path_stems = {_lite_stem(t) for t in path_tokens_list}
    content_lower = content.lower()
    combined_lower = f"{path_lower}\n{content_lower}"
    combined_stems = {_lite_stem(t) for t in _split_camel_and_snake(combined_lower)}

    # 1. Coverage of normalized query terms across path + content (stem-aware).
    term_hits = sum(
        1 for term in processed.search_terms if _term_matches_text(term, combined_lower, combined_stems)
    )
    coverage_score = term_hits / len(processed.search_terms)

    # 2. Exact identifier matching.
    identifier_score = 0.0
    definition_score = 0.0
    if processed.exact_identifiers:
        exact_hits = 0
        def_hit = False
        for ident in processed.exact_identifiers:
            if re.search(rf"\b{re.escape(ident)}\b", content):
                exact_hits += 1
            elif re.search(rf"\b{re.escape(ident)}\b", content, flags=re.IGNORECASE):
                exact_hits += 0.75
            if _contains_definition(content, ident):
                def_hit = True
        identifier_score = min(1.0, exact_hits / len(processed.exact_identifiers))
        definition_score = 1.0 if def_hit else 0.0
    else:
        # Also reward definitions matching key non-stop query terms (e.g., "scan" or "review").
        def_hits = sum(
            1 for term in processed.search_terms if len(term) >= 4 and _contains_definition(content, term)
        )
        definition_score = 1.0 if def_hits > 0 else 0.0

    # 3. Filename relevance (stem-aware).
    filename_score = 0.0
    if processed.filename_tokens:
        if any(fn == filename_lower for fn in processed.filename_tokens):
            filename_score = 1.0
        elif any(fn in path_lower for fn in processed.filename_tokens):
            filename_score = 0.85
    if filename_score == 0.0 and processed.search_terms:
        fn_hits = sum(
            1 for term in processed.search_terms if _term_matches_text(term, filename_lower, stem_stems)
        )
        filename_score = min(1.0, fn_hits / len(processed.search_terms))

    # 4. Path relevance (stem-aware).
    path_score = 0.0
    if processed.path_tokens and any(pt in path_lower for pt in processed.path_tokens):
        path_score = 1.0
    elif processed.search_terms:
        p_hits = sum(
            1 for term in processed.search_terms if _term_matches_text(term, path_lower, path_stems)
        )
        path_score = min(1.0, p_hits / len(processed.search_terms))

    raw_score = (
        weights.bm25 * bm25_norm
        + weights.coverage * coverage_score
        + weights.identifier * identifier_score
        + weights.definition * definition_score
        + weights.filename * filename_score
        + weights.path * path_score
    )

    # 5. Damp documentation files for code-oriented queries (avoids short-README BM25 bias).
    doc_factor = 1.0
    if not processed.asks_for_docs and language in {"markdown", "text"}:
        doc_factor = weights.doc_multiplier
        raw_score *= doc_factor

    final_score = round(min(1.0, max(0.0, raw_score)), 4)

    signals = {
        "bm25": round(bm25_norm, 4),
        "coverage": round(coverage_score, 4),
        "identifier": round(identifier_score, 4),
        "definition": round(definition_score, 4),
        "filename": round(filename_score, 4),
        "path": round(path_score, 4),
        "doc_factor": round(doc_factor, 4),
    }
    return final_score, signals


def _is_heavily_overlapping(
    start_line: int,
    end_line: int,
    selected_ranges: list[tuple[int, int]],
) -> bool:
    span = max(1, end_line - start_line + 1)
    for other_start, other_end in selected_ranges:
        overlap_start = max(start_line, other_start)
        overlap_end = min(end_line, other_end)
        if overlap_end < overlap_start:
            continue
        overlap_lines = overlap_end - overlap_start + 1
        other_span = max(1, other_end - other_start + 1)
        if (overlap_lines / min(span, other_span)) >= OVERLAP_SUPPRESSION_RATIO:
            return True
    return False


def _retrieve_semantic_candidates(
    db: Session,
    index_id: int,
    analysis_id: int,
    query_vector: Sequence[float],
    provider_name: str,
    model_name: str,
    limit: int,
) -> list[tuple[float, dict]]:
    """Score repository-scoped packed float32 embeddings with exact cosine similarity."""
    rows = (
        db.query(
            RepositoryChunk.id.label("chunk_id"),
            RepositoryChunk.file_path.label("file_path"),
            RepositoryChunk.language.label("language"),
            RepositoryChunk.chunk_index.label("chunk_index"),
            RepositoryChunk.start_line.label("start_line"),
            RepositoryChunk.end_line.label("end_line"),
            RepositoryChunk.content.label("content"),
            RepositoryChunk.content_hash.label("content_hash"),
            RepositoryChunkEmbedding.dimensions.label("dimensions"),
            RepositoryChunkEmbedding.embedding_blob.label("embedding_blob"),
        )
        .join(RepositoryIndex, RepositoryChunk.index_id == RepositoryIndex.id)
        .join(
            RepositoryChunkEmbedding,
            RepositoryChunkEmbedding.chunk_id == RepositoryChunk.id,
        )
        .filter(
            RepositoryIndex.id == index_id,
            RepositoryIndex.analysis_id == analysis_id,
            RepositoryChunkEmbedding.index_id == index_id,
            RepositoryChunkEmbedding.provider == provider_name,
            RepositoryChunkEmbedding.model == model_name,
        )
        .all()
    )
    if not rows:
        return []

    scored: list[tuple[float, dict]] = []
    for row in rows:
        try:
            vec = unpack_vector(row.embedding_blob, dimensions=int(row.dimensions))
        except ValueError:
            continue
        sim = cosine_similarity(query_vector, vec)
        if sim <= 0.0:
            continue
        scored.append(
            (
                sim,
                {
                    "chunk_id": int(row.chunk_id),
                    "file_path": row.file_path,
                    "language": row.language,
                    "chunk_index": int(row.chunk_index),
                    "start_line": int(row.start_line),
                    "end_line": int(row.end_line),
                    "content": row.content,
                    "content_hash": row.content_hash,
                },
            )
        )

    scored.sort(
        key=lambda item: (
            -item[0],
            item[1]["file_path"],
            item[1]["chunk_index"],
            item[1]["chunk_id"],
        )
    )
    return scored[:limit]


def retrieve_repository_context(
    db: Session,
    analysis_id: int,
    query: str,
    config: RetrievalConfig = DEFAULT_RETRIEVAL_CONFIG,
    embedding_provider: EmbeddingProvider | None = None,
    use_semantic: bool = True,
    lexical_only: bool = False,
    semantic_only: bool = False,
) -> RepositoryRetrievalResponse:
    processed = preprocess_query(query)

    analysis = (
        db.query(ProjectAnalysis).filter(ProjectAnalysis.id == analysis_id).first()
    )
    if not analysis:
        raise RetrievalAnalysisNotFoundError("Project analysis not found")

    index = (
        db.query(RepositoryIndex)
        .filter(RepositoryIndex.analysis_id == analysis_id)
        .first()
    )
    if not index:
        raise RepositoryIndexNotFoundError("Repository index not found")

    if index.status == "failed":
        raise RepositoryIndexNotReadyError("Repository index failed and cannot be queried")

    if index.status == "empty" or index.total_chunks == 0:
        return RepositoryRetrievalResponse(
            analysis_id=analysis_id,
            query=processed.original,
            retrieval_method=RETRIEVAL_METHOD,
            index_status=index.status,
            index_truncated=bool(index.truncated),
            results=[],
            total_results=0,
            context_chars=0,
            truncated=False,
        )

    # 1. Lexical FTS5 candidate retrieval (skipped only for explicit semantic_only eval mode).
    lexical_rows: list[dict] = []
    if not semantic_only:
        sql = text(
            f"""
            SELECT
                c.id AS chunk_id,
                c.file_path AS file_path,
                c.language AS language,
                c.chunk_index AS chunk_index,
                c.start_line AS start_line,
                c.end_line AS end_line,
                c.content AS content,
                c.content_hash AS content_hash,
                bm25({FTS_TABLE_NAME}, 1.0, 1.2, 0.3, 0.0, 0.0) AS raw_bm25
            FROM {FTS_TABLE_NAME}
            JOIN repository_chunks c ON c.id = {FTS_TABLE_NAME}.rowid
            JOIN repository_indexes ri ON ri.id = c.index_id
            WHERE {FTS_TABLE_NAME} MATCH :match_expr
              AND ri.id = :index_id
              AND ri.analysis_id = :analysis_id
            ORDER BY raw_bm25 ASC, c.file_path ASC, c.chunk_index ASC
            LIMIT :candidate_limit
            """
        )
        lexical_rows = [
            dict(r)
            for r in db.execute(
                sql,
                {
                    "match_expr": processed.fts_expression,
                    "index_id": index.id,
                    "analysis_id": analysis_id,
                    "candidate_limit": config.candidate_limit,
                },
            ).mappings().all()
        ]

    # 2. Optional semantic candidate retrieval with strict graceful fallback.
    semantic_candidates: list[tuple[float, dict]] = []
    fallback_reason: str | None = None
    should_try_semantic = (use_semantic and not lexical_only) or semantic_only

    if should_try_semantic:
        resolved_provider = (
            embedding_provider
            if embedding_provider is not None
            else get_configured_embedding_provider()
        )
        if resolved_provider is None:
            fallback_reason = "embedding_provider_disabled"
        else:
            stored_count = (
                db.query(RepositoryChunkEmbedding)
                .filter(
                    RepositoryChunkEmbedding.index_id == index.id,
                    RepositoryChunkEmbedding.provider == resolved_provider.name,
                    RepositoryChunkEmbedding.model == resolved_provider.model,
                )
                .count()
            )
            if stored_count == 0:
                fallback_reason = "embeddings_missing"
            else:
                try:
                    query_vecs = resolved_provider.embed_texts([processed.original])
                    if query_vecs and query_vecs[0]:
                        semantic_candidates = _retrieve_semantic_candidates(
                            db=db,
                            index_id=index.id,
                            analysis_id=analysis_id,
                            query_vector=query_vecs[0],
                            provider_name=resolved_provider.name,
                            model_name=resolved_provider.model,
                            limit=config.candidate_limit,
                        )
                        if not semantic_candidates:
                            fallback_reason = "semantic_empty"
                    else:
                        fallback_reason = "embedding_provider_error"
                except EmbeddingProviderError:
                    fallback_reason = "embedding_provider_error"

    if not lexical_rows and not semantic_candidates:
        return RepositoryRetrievalResponse(
            analysis_id=analysis_id,
            query=processed.original,
            retrieval_method=SEMANTIC_ONLY_METHOD if semantic_only else RETRIEVAL_METHOD,
            index_status=index.status,
            index_truncated=bool(index.truncated),
            results=[],
            total_results=0,
            context_chars=0,
            truncated=False,
            fallback_reason=fallback_reason,
        )

    # 3. Compute lexical scores for FTS5 candidates.
    lexical_scored: list[tuple[float, dict, dict[str, float]]] = []
    if lexical_rows:
        positive_bm25_scores = [max(0.0, -float(row["raw_bm25"])) for row in lexical_rows]
        max_bm25 = max(positive_bm25_scores) if positive_bm25_scores else 0.0
        for row, pos_bm25 in zip(lexical_rows, positive_bm25_scores):
            bm25_norm = (pos_bm25 / max_bm25) if max_bm25 > 0 else 0.0
            score, signals = _score_candidate(
                processed=processed,
                file_path=row["file_path"],
                language=row["language"],
                content=row["content"],
                bm25_norm=bm25_norm,
                weights=config.weights,
            )
            lexical_scored.append((score, row, signals))
        lexical_scored.sort(
            key=lambda item: (
                -item[0],
                item[1]["file_path"],
                item[1]["chunk_index"],
                item[1]["chunk_id"],
            )
        )

    # 4. Select final ranked list: Hybrid RRF when semantic candidates are available.
    if semantic_only:
        retrieval_method = SEMANTIC_ONLY_METHOD
        scored_candidates: list[tuple[float, dict, dict[str, float]]] = [
            (
                round(sim, 4),
                row,
                {"semantic_cosine": round(sim, 4), "semantic_rank": float(rank)},
            )
            for rank, (sim, row) in enumerate(semantic_candidates, start=1)
        ]
    elif semantic_candidates:
        retrieval_method = HYBRID_RETRIEVAL_METHOD
        fallback_reason = None
        lex_by_id = {
            int(row["chunk_id"]): (rank, score, row, signals)
            for rank, (score, row, signals) in enumerate(lexical_scored, start=1)
        }
        sem_by_id = {
            int(row["chunk_id"]): (rank, sim, row)
            for rank, (sim, row) in enumerate(semantic_candidates, start=1)
        }
        all_ids = set(lex_by_id.keys()) | set(sem_by_id.keys())
        max_rrf = (
            DEFAULT_LEXICAL_RRF_WEIGHT / (RRF_K + 1)
            + DEFAULT_SEMANTIC_RRF_WEIGHT / (RRF_K + 1)
        )
        fused: list[tuple[float, dict, dict[str, float]]] = []
        for cid in all_ids:
            lex_entry = lex_by_id.get(cid)
            sem_entry = sem_by_id.get(cid)
            row = lex_entry[2] if lex_entry else sem_entry[2]  # type: ignore[index]
            rrf_raw = 0.0
            signals: dict[str, float] = {}
            lex_def_boost = 0.0
            if lex_entry:
                lex_rank, lex_score, _, lex_signals = lex_entry
                rrf_raw += DEFAULT_LEXICAL_RRF_WEIGHT / (RRF_K + lex_rank)
                signals.update(lex_signals)
                signals["lexical_score"] = round(lex_score, 4)
                signals["lexical_rank"] = float(lex_rank)
                if processed.exact_identifiers and lex_signals.get("definition", 0.0) >= 1.0:
                    lex_def_boost = 0.006
            if sem_entry:
                sem_rank, sem_sim, _ = sem_entry
                rrf_raw += DEFAULT_SEMANTIC_RRF_WEIGHT / (RRF_K + sem_rank)
                signals["semantic_cosine"] = round(sem_sim, 4)
                signals["semantic_rank"] = float(sem_rank)
            rrf_raw += lex_def_boost
            rrf_norm = rrf_raw / max_rrf if max_rrf > 0 else 0.0
            # Mild doc damping for code-oriented queries keeps short READMEs from crowding code.
            doc_factor = 1.0
            if not processed.asks_for_docs and row["language"] in {"markdown", "text"}:
                doc_factor = config.weights.doc_multiplier
                rrf_norm *= doc_factor
            signals["rrf"] = round(rrf_raw, 5)
            signals["doc_factor"] = round(doc_factor, 4)
            fused.append((round(min(1.0, max(0.0, rrf_norm)), 4), row, signals))
        fused.sort(
            key=lambda item: (
                -item[0],
                item[1]["file_path"],
                item[1]["chunk_index"],
                item[1]["chunk_id"],
            )
        )
        scored_candidates = fused
    else:
        retrieval_method = RETRIEVAL_METHOD
        scored_candidates = lexical_scored

    selected: list[RetrievedChunk] = []
    seen_hashes: set[str] = set()
    file_counts: dict[str, int] = {}
    file_ranges: dict[str, list[tuple[int, int]]] = {}
    context_chars = 0
    truncated = len(lexical_rows) >= config.candidate_limit or len(semantic_candidates) >= config.candidate_limit

    for score, row, signals in scored_candidates:
        if len(selected) >= config.max_results:
            truncated = True
            break

        content_hash = row["content_hash"]
        if content_hash in seen_hashes:
            continue

        file_path = row["file_path"]
        current_file_count = file_counts.get(file_path, 0)
        if current_file_count >= config.max_chunks_per_file:
            truncated = True
            continue

        start_line = int(row["start_line"])
        end_line = int(row["end_line"])
        if _is_heavily_overlapping(
            start_line,
            end_line,
            file_ranges.get(file_path, []),
        ):
            continue

        chunk_len = len(row["content"])
        if selected and context_chars + chunk_len > config.max_context_chars:
            truncated = True
            continue
        if not selected and chunk_len > config.max_context_chars:
            truncated = True
            continue

        selected.append(
            RetrievedChunk(
                chunk_id=int(row["chunk_id"]),
                file_path=file_path,
                language=row["language"],
                chunk_index=int(row["chunk_index"]),
                start_line=start_line,
                end_line=end_line,
                score=score,
                content=row["content"],
                match_signals=signals,
            )
        )
        seen_hashes.add(content_hash)
        file_counts[file_path] = current_file_count + 1
        file_ranges.setdefault(file_path, []).append((start_line, end_line))
        context_chars += chunk_len

    return RepositoryRetrievalResponse(
        analysis_id=analysis_id,
        query=processed.original,
        retrieval_method=retrieval_method,
        index_status=index.status,
        index_truncated=bool(index.truncated),
        results=selected,
        total_results=len(selected),
        context_chars=context_chars,
        truncated=truncated,
        fallback_reason=fallback_reason,
    )
