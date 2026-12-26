import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import models  # noqa: E402,F401
from database import Base, get_db  # noqa: E402
from models.project_analysis import ProjectAnalysis  # noqa: E402
from models.repository_index import (  # noqa: E402
    RepositoryChunk,
    RepositoryChunkEmbedding,
    RepositoryIndex,
)
from routes.project import router as project_router  # noqa: E402
from services.embedding_service import (  # noqa: E402
    EmbeddingProviderError,
    cosine_similarity,
    pack_vector,
    unpack_vector,
)
from services.repository_index_service import (  # noqa: E402
    CHUNKING_VERSION,
    INDEX_VERSION,
    EmbeddingUnavailableError,
    get_repository_index,
    index_repository_embeddings,
)
from services.repository_retrieval_service import (  # noqa: E402
    HYBRID_RETRIEVAL_METHOD,
    RETRIEVAL_METHOD,
    RetrievalConfig,
    ensure_fts_table,
    insert_fts_chunks,
    retrieve_repository_context,
)


class FakeEmbeddingProvider:
    name = "fake"
    model = "fake-embed-v1"

    def __init__(self, vectors_by_substring: dict[str, list[float]], fail: bool = False):
        self.vectors_by_substring = vectors_by_substring
        self.fail = fail
        self.calls: list[list[str]] = []

    def embed_texts(self, texts):
        self.calls.append(list(texts))
        if self.fail:
            raise EmbeddingProviderError("simulated outage")
        results = []
        for text in texts:
            matched = None
            for sub, vec in self.vectors_by_substring.items():
                if sub.lower() in text.lower():
                    matched = vec
                    break
            results.append(list(matched if matched is not None else [0.0, 0.0, 0.0, 1.0]))
        return results


def _make_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    ensure_fts_table(engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    app = FastAPI()
    app.include_router(project_router)

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    return engine, SessionLocal, TestClient(app)


class EmbeddingUtilsTests(unittest.TestCase):
    def test_pack_unpack_roundtrip(self):
        vec = [0.25, -0.5, 0.75, 1.0]
        blob = pack_vector(vec)
        self.assertEqual(len(blob), 16)
        unpacked = unpack_vector(blob, dimensions=4)
        for a, b in zip(vec, unpacked):
            self.assertAlmostEqual(a, b, places=5)

    def test_unpack_rejects_corrupted_or_mismatched_blobs(self):
        with self.assertRaises(ValueError):
            unpack_vector(b"123")
        with self.assertRaises(ValueError):
            unpack_vector(pack_vector([1.0, 2.0]), dimensions=4)

    def test_cosine_similarity_handles_identical_orthogonal_and_zero(self):
        self.assertAlmostEqual(cosine_similarity([1.0, 0.0], [1.0, 0.0]), 1.0)
        self.assertAlmostEqual(cosine_similarity([1.0, 0.0], [0.0, 1.0]), 0.0)
        self.assertEqual(cosine_similarity([0.0, 0.0], [1.0, 2.0]), 0.0)
        self.assertEqual(cosine_similarity([1.0], [1.0, 2.0]), 0.0)


class HybridRetrievalTests(unittest.TestCase):
    def setUp(self):
        self.engine, self.SessionLocal, self.client = _make_env()
        self.db = self.SessionLocal()

        self.analysis_a = ProjectAnalysis(
            project_name="repo-a",
            project_path="/virtual/repo-a",
            source_type="local",
            project_map="{}",
            review="{}",
        )
        self.analysis_b = ProjectAnalysis(
            project_name="repo-b",
            project_path="/virtual/repo-b",
            source_type="local",
            project_map="{}",
            review="{}",
        )
        self.db.add_all([self.analysis_a, self.analysis_b])
        self.db.flush()

        self.index_a = RepositoryIndex(
            analysis_id=self.analysis_a.id,
            source_type="local",
            status="ready",
            indexed_files_count=2,
            skipped_files_count=0,
            total_chunks=2,
            index_version=INDEX_VERSION,
            chunking_version=CHUNKING_VERSION,
            truncated=False,
        )
        self.index_b = RepositoryIndex(
            analysis_id=self.analysis_b.id,
            source_type="local",
            status="ready",
            indexed_files_count=1,
            skipped_files_count=0,
            total_chunks=1,
            index_version=INDEX_VERSION,
            chunking_version=CHUNKING_VERSION,
            truncated=False,
        )
        self.db.add_all([self.index_a, self.index_b])
        self.db.flush()

        self.chunk_auth = RepositoryChunk(
            index_id=self.index_a.id,
            file_path="backend/guard.py",
            language="python",
            chunk_index=0,
            start_line=1,
            end_line=6,
            content="def verify_bearer(token: str) -> bool:\n    return token.startswith('ok_')\n",
            content_hash="h-auth",
        )
        self.chunk_ui = RepositoryChunk(
            index_id=self.index_a.id,
            file_path="frontend/button.jsx",
            language="javascript",
            chunk_index=0,
            start_line=1,
            end_line=4,
            content="export function PrimaryButton() { return <button>Save</button>; }\n",
            content_hash="h-ui",
        )
        self.chunk_other = RepositoryChunk(
            index_id=self.index_b.id,
            file_path="other/secret.py",
            language="python",
            chunk_index=0,
            start_line=1,
            end_line=2,
            content="OTHER_REPO_TOKEN_CHECK = True\n",
            content_hash="h-other",
        )
        self.db.add_all([self.chunk_auth, self.chunk_ui, self.chunk_other])
        self.db.flush()
        insert_fts_chunks(self.db, self.analysis_a.id, self.index_a.id, [self.chunk_auth, self.chunk_ui])
        insert_fts_chunks(self.db, self.analysis_b.id, self.index_b.id, [self.chunk_other])
        self.db.commit()

        # Conceptual query "authentication login security" shares NO lexical tokens with
        # `verify_bearer`, yet maps to the same semantic direction [1, 0, 0, 0].
        self.provider = FakeEmbeddingProvider(
            {
                "verify_bearer": [1.0, 0.0, 0.0, 0.0],
                "authentication": [1.0, 0.0, 0.0, 0.0],
                "PrimaryButton": [0.0, 1.0, 0.0, 0.0],
                "OTHER_REPO_TOKEN_CHECK": [1.0, 0.0, 0.0, 0.0],
            }
        )

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_lexical_fallback_when_provider_disabled(self):
        with patch(
            "services.repository_retrieval_service.get_configured_embedding_provider",
            return_value=None,
        ):
            res = retrieve_repository_context(self.db, self.analysis_a.id, "verify_bearer")
        self.assertEqual(res.retrieval_method, RETRIEVAL_METHOD)
        self.assertEqual(res.fallback_reason, "embedding_provider_disabled")
        self.assertEqual(res.results[0].file_path, "backend/guard.py")

    def test_lexical_fallback_when_embeddings_missing(self):
        res = retrieve_repository_context(
            self.db,
            self.analysis_a.id,
            "verify_bearer",
            embedding_provider=self.provider,
        )
        self.assertEqual(res.retrieval_method, RETRIEVAL_METHOD)
        self.assertEqual(res.fallback_reason, "embeddings_missing")
        self.assertEqual(res.results[0].file_path, "backend/guard.py")

    def test_hybrid_rrf_finds_conceptual_match_and_isolates_repos(self):
        # Embed both repo-a and repo-b chunks
        idx_a_res = index_repository_embeddings(self.db, self.analysis_a.id, provider=self.provider)
        index_repository_embeddings(self.db, self.analysis_b.id, provider=self.provider)
        self.assertEqual(idx_a_res.semantic_status, "ready")
        self.assertEqual(idx_a_res.embedded_chunks_count, 2)

        # Idempotent re-call does not re-embed already-stored chunks
        prev_calls = len(self.provider.calls)
        index_repository_embeddings(self.db, self.analysis_a.id, provider=self.provider)
        self.assertEqual(len(self.provider.calls), prev_calls)

        # Pure FTS5 misses conceptual query completely
        lex_only = retrieve_repository_context(
            self.db,
            self.analysis_a.id,
            "authentication login security",
            lexical_only=True,
        )
        self.assertEqual(lex_only.total_results, 0)

        # Hybrid RRF finds backend/guard.py AND never leaks repo-b's chunk
        hybrid = retrieve_repository_context(
            self.db,
            self.analysis_a.id,
            "authentication login security",
            config=RetrievalConfig(max_results=5),
            embedding_provider=self.provider,
        )
        self.assertEqual(hybrid.retrieval_method, HYBRID_RETRIEVAL_METHOD)
        self.assertIsNone(hybrid.fallback_reason)
        self.assertEqual(hybrid.results[0].file_path, "backend/guard.py")
        self.assertTrue(all("other/" not in r.file_path for r in hybrid.results))
        self.assertIn("semantic_cosine", hybrid.results[0].match_signals)
        self.assertIn("rrf", hybrid.results[0].match_signals)

    def test_provider_failure_falls_back_gracefully_without_breaking_index(self):
        index_repository_embeddings(self.db, self.analysis_a.id, provider=self.provider)
        failing = FakeEmbeddingProvider({}, fail=True)

        res = retrieve_repository_context(
            self.db,
            self.analysis_a.id,
            "verify_bearer",
            embedding_provider=failing,
        )
        self.assertEqual(res.retrieval_method, RETRIEVAL_METHOD)
        self.assertEqual(res.fallback_reason, "embedding_provider_error")
        self.assertEqual(res.results[0].file_path, "backend/guard.py")

        # Existing ready index remains intact
        with self.assertRaises(EmbeddingProviderError):
            index_repository_embeddings(self.db, self.analysis_a.id, provider=failing, force=True)
        idx = get_repository_index(self.db, self.analysis_a.id)
        self.assertEqual(idx.status, "ready")

    def test_embeddings_endpoint_status_codes(self):
        with patch(
            "services.repository_index_service.get_configured_embedding_provider",
            return_value=None,
        ):
            r503 = self.client.post(f"/api/projects/{self.analysis_a.id}/index/embeddings")
            self.assertEqual(r503.status_code, 503)

        self.assertEqual(
            self.client.post("/api/projects/99999/index/embeddings").status_code,
            404,
        )

        with patch(
            "services.repository_index_service.get_configured_embedding_provider",
            return_value=self.provider,
        ):
            r200 = self.client.post(f"/api/projects/{self.analysis_a.id}/index/embeddings")
            self.assertEqual(r200.status_code, 200)
            self.assertEqual(r200.json()["semantic_status"], "ready")
            self.assertEqual(r200.json()["embedded_chunks_count"], 2)

        stored = (
            self.db.query(RepositoryChunkEmbedding)
            .filter(RepositoryChunkEmbedding.index_id == self.index_a.id)
            .count()
        )
        self.assertEqual(stored, 2)

        # Disabled helper raises cleanly
        with patch(
            "services.repository_index_service.get_configured_embedding_provider",
            return_value=None,
        ):
            with self.assertRaises(EmbeddingUnavailableError):
                index_repository_embeddings(self.db, self.analysis_a.id)


if __name__ == "__main__":
    unittest.main()
