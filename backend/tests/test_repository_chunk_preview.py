import sys
import unittest
from pathlib import Path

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
from models.repository_index import RepositoryChunk, RepositoryIndex  # noqa: E402
from routes.project import router as project_router  # noqa: E402
from services.repository_index_service import (  # noqa: E402
    CHUNKING_VERSION,
    INDEX_VERSION,
    MAX_CHUNK_PREVIEW_CHARS,
    get_repository_chunk,
)


def _make_test_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    app = FastAPI()
    app.include_router(project_router)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    return engine, TestingSessionLocal, TestClient(app)


class RepositoryChunkPreviewTests(unittest.TestCase):
    def setUp(self):
        self.engine, self.SessionLocal, self.client = _make_test_env()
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
        self.analysis_unindexed = ProjectAnalysis(
            project_name="repo-unindexed",
            project_path="/virtual/repo-unindexed",
            source_type="local",
            project_map="{}",
            review="{}",
        )
        self.analysis_failed = ProjectAnalysis(
            project_name="repo-failed",
            project_path="/virtual/repo-failed",
            source_type="local",
            project_map="{}",
            review="{}",
        )
        self.db.add_all(
            [self.analysis_a, self.analysis_b, self.analysis_unindexed, self.analysis_failed]
        )
        self.db.flush()

        self.index_a = RepositoryIndex(
            analysis_id=self.analysis_a.id,
            source_type="local",
            status="ready",
            indexed_files_count=2,
            skipped_files_count=0,
            total_chunks=3,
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
        self.index_failed = RepositoryIndex(
            analysis_id=self.analysis_failed.id,
            source_type="local",
            status="failed",
            indexed_files_count=0,
            skipped_files_count=0,
            total_chunks=0,
            index_version=INDEX_VERSION,
            chunking_version=CHUNKING_VERSION,
            truncated=False,
            error_message="boom",
        )
        self.db.add_all([self.index_a, self.index_b, self.index_failed])
        self.db.flush()

        self.chunk_a = RepositoryChunk(
            index_id=self.index_a.id,
            file_path="backend/main.py",
            language="python",
            chunk_index=0,
            start_line=1,
            end_line=3,
            content="def greet():\n    return 'hello'\n",
            content_hash="hash-a",
        )
        self.chunk_empty = RepositoryChunk(
            index_id=self.index_a.id,
            file_path="backend/empty.py",
            language="python",
            chunk_index=0,
            start_line=1,
            end_line=1,
            content="",
            content_hash="hash-empty",
        )
        self.chunk_large = RepositoryChunk(
            index_id=self.index_a.id,
            file_path="backend/large.py",
            language="python",
            chunk_index=0,
            start_line=1,
            end_line=500,
            content="x" * (MAX_CHUNK_PREVIEW_CHARS + 500),
            content_hash="hash-large",
        )
        self.chunk_unsafe_path = RepositoryChunk(
            index_id=self.index_a.id,
            file_path="../secret/.env",
            language="text",
            chunk_index=0,
            start_line=1,
            end_line=1,
            content="SECRET=123",
            content_hash="hash-unsafe",
        )
        self.chunk_b = RepositoryChunk(
            index_id=self.index_b.id,
            file_path="other/module.py",
            language="python",
            chunk_index=0,
            start_line=10,
            end_line=12,
            content="SECRET_REPO_B = True",
            content_hash="hash-b",
        )
        self.db.add_all(
            [
                self.chunk_a,
                self.chunk_empty,
                self.chunk_large,
                self.chunk_unsafe_path,
                self.chunk_b,
            ]
        )
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_valid_chunk_retrieval(self):
        response = self.client.get(
            f"/api/projects/{self.analysis_a.id}/chunks/{self.chunk_a.id}"
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["chunk_id"], self.chunk_a.id)
        self.assertEqual(payload["analysis_id"], self.analysis_a.id)
        self.assertEqual(payload["index_id"], self.index_a.id)
        self.assertEqual(payload["file_path"], "backend/main.py")
        self.assertEqual(payload["language"], "python")
        self.assertEqual(payload["start_line"], 1)
        self.assertEqual(payload["end_line"], 3)
        self.assertEqual(payload["content"], "def greet():\n    return 'hello'\n")
        self.assertFalse(payload["truncated"])
        self.assertNotIn("content_hash", payload)
        self.assertNotIn("/virtual/", str(payload))

    def test_invalid_chunk_id_returns_404_or_422(self):
        self.assertEqual(
            self.client.get(f"/api/projects/{self.analysis_a.id}/chunks/99999").status_code,
            404,
        )
        self.assertEqual(
            self.client.get(f"/api/projects/{self.analysis_a.id}/chunks/0").status_code,
            422,
        )
        self.assertEqual(
            self.client.get(f"/api/projects/{self.analysis_a.id}/chunks/not-an-id").status_code,
            422,
        )

    def test_invalid_analysis_id_returns_404_or_422(self):
        self.assertEqual(
            self.client.get(f"/api/projects/99999/chunks/{self.chunk_a.id}").status_code,
            404,
        )
        self.assertEqual(
            self.client.get(f"/api/projects/0/chunks/{self.chunk_a.id}").status_code,
            422,
        )

    def test_cross_analysis_chunk_is_isolated(self):
        response = self.client.get(
            f"/api/projects/{self.analysis_a.id}/chunks/{self.chunk_b.id}"
        )
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("SECRET_REPO_B", response.text)

    def test_unindexed_and_non_ready_indexes(self):
        unindexed = self.client.get(
            f"/api/projects/{self.analysis_unindexed.id}/chunks/{self.chunk_a.id}"
        )
        self.assertEqual(unindexed.status_code, 404)

        failed = self.client.get(
            f"/api/projects/{self.analysis_failed.id}/chunks/{self.chunk_a.id}"
        )
        self.assertEqual(failed.status_code, 409)

    def test_empty_source_chunk(self):
        response = self.client.get(
            f"/api/projects/{self.analysis_a.id}/chunks/{self.chunk_empty.id}"
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["content"], "")
        self.assertFalse(payload["truncated"])

    def test_bounded_response_truncates_large_content(self):
        response = self.client.get(
            f"/api/projects/{self.analysis_a.id}/chunks/{self.chunk_large.id}"
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["truncated"])
        self.assertEqual(len(payload["content"]), MAX_CHUNK_PREVIEW_CHARS)

    def test_unsafe_relative_path_is_rejected(self):
        response = self.client.get(
            f"/api/projects/{self.analysis_a.id}/chunks/{self.chunk_unsafe_path.id}"
        )
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("SECRET=123", response.text)

    def test_service_rejects_non_positive_ids(self):
        with self.assertRaises(ValueError):
            get_repository_chunk(self.db, 0, self.chunk_a.id)
        with self.assertRaises(ValueError):
            get_repository_chunk(self.db, self.analysis_a.id, -1)


if __name__ == "__main__":
    unittest.main()
