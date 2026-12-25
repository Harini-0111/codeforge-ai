from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

import database
from models.project import ProjectMap, ProjectScanResponse
from models.project_analysis import ProjectAnalysis
from models.repository_index import RepositoryChunk, RepositoryIndex
from models.review import Review
from routes.project import router as project_router
from services.project_analysis_service import get_project_analysis
from services.project_pipeline_service import analyze_project
from services.repository_index_service import (
    CHUNKING_VERSION,
    INDEX_VERSION,
    AnalysisNotFoundError,
    IndexConfig,
    build_repository_chunks,
    chunk_file_content,
    get_repository_index,
    index_repository_analysis,
    is_eligible_filename,
    is_sensitive_filename,
)
from services.source_adapter_service import PreparedProjectSource, SourceMetadata


def _make_temp_session_factory(db_path: Path):
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )
    database.Base.metadata.create_all(bind=engine)
    return engine, sessionmaker(autocommit=False, autoflush=False, bind=engine)


def _create_analysis_record(
    db,
    project_name: str,
    project_path: Path,
    source_type: str = "local",
    source_commit: str | None = None,
    repository_metadata: dict | None = None,
) -> ProjectAnalysis:
    sample_map = {
        "project_name": project_name,
        "languages": ["Python"],
        "frameworks": [],
        "framework_confidence": [],
        "package_managers": [],
        "file_counts": {"total": 1},
        "important_files": [],
        "entry_points": [],
        "directory_summary": [],
        "database_signals": [],
        "file_classifications": [],
    }
    record = ProjectAnalysis(
        project_name=project_name,
        project_path=str(project_path),
        source_type=source_type,
        source_locator=str(project_path),
        source_ref="main" if source_type == "github" else None,
        source_commit=source_commit,
        repository_metadata=(
            json.dumps(repository_metadata) if repository_metadata else None
        ),
        project_map=json.dumps(sample_map),
        review="{}",
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


class RepositoryIndexUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name).resolve()
        self.db_path = self.root / "test.db"
        self.engine, self.SessionLocal = _make_temp_session_factory(self.db_path)

    def tearDown(self) -> None:
        self.engine.dispose()
        self.temp_dir.cleanup()

    def _config(self, repo_root: Path, **overrides) -> IndexConfig:
        params = {
            "allowed_base_dir": self.root,
            "runtime_storage_dir": None,
        }
        params.update(overrides)
        return IndexConfig(**params)

    def _write(self, rel_path: str, content: str) -> Path:
        full_path = self.root / rel_path
        full_path.parent.mkdir(parents=True, exist_ok=True)
        full_path.write_text(content, encoding="utf-8")
        return full_path

    def test_eligible_discovery_and_deterministic_order(self) -> None:
        repo = self.root / "repo_a"
        self._write("repo_a/z_last.py", "def z():\n    return 1\n")
        self._write("repo_a/a_first.py", "def a():\n    return 2\n")
        self._write("repo_a/sub/middle.ts", "export const value = 3;\n")
        self._write("repo_a/README.md", "# Demo\n")
        self._write("repo_a/Dockerfile", "FROM python:3.11\n")
        self._write("repo_a/requirements.txt", "fastapi>=0.100.0\n")

        result = build_repository_chunks(repo, self._config(repo))
        paths = [chunk.file_path for chunk in result.chunks]
        self.assertEqual(
            paths,
            [
                "Dockerfile",
                "README.md",
                "a_first.py",
                "requirements.txt",
                "z_last.py",
                "sub/middle.ts",
            ],
        )
        self.assertEqual(result.indexed_files_count, 6)
        self.assertFalse(result.truncated)

    def test_sensitive_files_and_env_templates(self) -> None:
        repo = self.root / "repo_secrets"
        self._write("repo_secrets/app.py", "print('safe')\n")
        self._write("repo_secrets/.env", "OPENROUTER_API_KEY=realvalue12345678901234567890\n")
        self._write("repo_secrets/.env.local", "SECRET=abc\n")
        self._write("repo_secrets/.env.production", "TOKEN=xyz\n")
        self._write("repo_secrets/server.pem", "-----BEGIN PRIVATE KEY-----\nabc\n")
        self._write("repo_secrets/private.key", "secret\n")
        self._write("repo_secrets/cert.crt", "cert\n")
        self._write("repo_secrets/store.p12", "p12\n")
        self._write("repo_secrets/credentials.json", '{"password":"secret"}\n')
        self._write("repo_secrets/secrets.json", '{"token":"secret"}\n')
        self._write("repo_secrets/id_rsa", "private\n")
        self._write("repo_secrets/id_ed25519", "private\n")
        self._write("repo_secrets/.env.example", "OPENROUTER_API_KEY=your_api_key_here\n")
        self._write("repo_secrets/.env.sample", "OPENROUTER_API_KEY=actual_unredacted_value_99\n")

        # Defense-in-depth content checks on allowed extensions
        self._write(
            "repo_secrets/leaked_key.py",
            "TOKEN = '" + "sk-" + "A" * 24 + "'\n",
        )
        self._write(
            "repo_secrets/leaked_aws.txt",
            "aws_key=" + "AKIA" + "1234567890ABCDEF" + "\n",
        )
        self._write(
            "repo_secrets/leaked_pem.md",
            "-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----\n",
        )

        self.assertTrue(is_sensitive_filename(".env"))
        self.assertTrue(is_sensitive_filename(".env.production"))
        self.assertFalse(is_sensitive_filename(".env.example"))
        self.assertFalse(is_eligible_filename("credentials.json"))

        result = build_repository_chunks(repo, self._config(repo))
        indexed_paths = {chunk.file_path for chunk in result.chunks}
        self.assertEqual(indexed_paths, {".env.example", "app.py"})
        self.assertGreaterEqual(result.skipped_files_count, 15)

    def test_binary_lockfiles_ignored_dirs_and_scanner_exclusions(self) -> None:
        repo = self.root / "repo_filters"
        # Core services excluded by project_scan_service MUST remain indexable.
        self._write("repo_filters/services/project_scan_service.py", "def scan(): pass\n")
        self._write("repo_filters/services/project_review_service.py", "def rev(): pass\n")
        self._write("repo_filters/services/llm_service.py", "def call(): pass\n")

        # Ignored directories
        self._write("repo_filters/node_modules/pkg/index.js", "module.exports = 1;\n")
        self._write("repo_filters/.git/config", "[core]\n")
        self._write("repo_filters/venv/lib/mod.py", "x = 1\n")
        self._write("repo_filters/.venv/lib/mod.py", "x = 2\n")
        self._write("repo_filters/__pycache__/mod.py", "x = 3\n")
        self._write("repo_filters/dist/app.js", "console.log(1);\n")
        self._write("repo_filters/build/out.js", "console.log(2);\n")
        self._write("repo_filters/coverage/report.html", "<html/>\n")
        self._write("repo_filters/.pytest_cache/README.md", "cache\n")
        self._write("repo_filters/.mypy_cache/info.json", "{}\n")

        # Lockfiles & minified assets & binary files
        self._write("repo_filters/package-lock.json", "{}\n")
        self._write("repo_filters/app.min.js", "var a=1;\n")
        self._write("repo_filters/app.js.map", "{}\n")
        (repo / "image.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
        (repo / "archive.zip").write_bytes(b"PK\x03\x04\x00")
        (repo / "binary.txt").write_bytes(b"hello\x00world")

        result = build_repository_chunks(repo, self._config(repo))
        indexed_paths = {chunk.file_path for chunk in result.chunks}
        self.assertEqual(
            indexed_paths,
            {
                "services/llm_service.py",
                "services/project_review_service.py",
                "services/project_scan_service.py",
            },
        )

    def test_runtime_storage_excluded_only_for_configured_runtime_dir(self) -> None:
        codeforge_like = self.root / "codeforge_root"
        runtime_storage = codeforge_like / "storage"
        self._write("codeforge_root/backend/main.py", "app = object()\n")
        self._write("codeforge_root/storage/uploads/old/extracted/app.py", "old = 1\n")

        self_result = build_repository_chunks(
            codeforge_like,
            self._config(codeforge_like, runtime_storage_dir=runtime_storage),
        )
        self.assertEqual(
            {c.file_path for c in self_result.chunks},
            {"backend/main.py"},
        )

        # Unrelated repository with a legitimate storage/ source directory IS indexed.
        unrelated = self.root / "other_repo"
        self._write("other_repo/storage/cache.py", "class Cache:\n    pass\n")
        unrelated_result = build_repository_chunks(
            unrelated,
            self._config(unrelated, runtime_storage_dir=runtime_storage),
        )
        self.assertEqual(
            {c.file_path for c in unrelated_result.chunks},
            {"storage/cache.py"},
        )

    def test_chunk_line_numbers_logical_boundaries_and_hashes(self) -> None:
        source = (
            "def first_func():\n"
            + "".join(f"    value_{i} = {i}\n" for i in range(12))
            + "\n"
            + "def second_func():\n"
            + "".join(f"    other_{i} = {i}\n" for i in range(12))
        )
        lines = source.splitlines()
        config = IndexConfig(
            chunk_max_chars=300,
            chunk_min_chars=80,
            chunk_overlap_lines=3,
        )
        chunks = chunk_file_content("mod.py", source, "python", config)
        self.assertGreaterEqual(len(chunks), 2)
        self.assertTrue(chunks[1].content.startswith("def second_func():"))

        for idx, chunk in enumerate(chunks):
            self.assertEqual(chunk.chunk_index, idx)
            self.assertGreaterEqual(chunk.start_line, 1)
            self.assertLessEqual(chunk.end_line, len(lines))
            expected_slice = "\n".join(lines[chunk.start_line - 1 : chunk.end_line])
            self.assertEqual(chunk.content, expected_slice)
            self.assertEqual(
                chunk.content_hash,
                hashlib.sha256(chunk.content.encode("utf-8")).hexdigest(),
            )

    def test_chunk_overlap_and_long_single_line(self) -> None:
        # Force mid-block split (no logical boundaries, no blank lines).
        dense = "\n".join(f"line_{i:02d} = '{'x' * 20}'" for i in range(15))
        config = IndexConfig(
            chunk_max_chars=180,
            chunk_min_chars=60,
            chunk_overlap_lines=2,
        )
        chunks = chunk_file_content("dense.txt", dense, "text", config)
        self.assertGreater(len(chunks), 1)
        # Second chunk should overlap with the end of the first chunk.
        self.assertLessEqual(chunks[1].start_line, chunks[0].end_line)
        self.assertGreater(chunks[1].start_line, chunks[0].start_line)

        # Single line longer than chunk_max_chars splits cleanly with same line number.
        huge_line = "A" * 125
        long_chunks = chunk_file_content(
            "huge.txt",
            huge_line,
            "text",
            IndexConfig(chunk_max_chars=50, chunk_min_chars=10, chunk_overlap_lines=0),
        )
        self.assertEqual(len(long_chunks), 3)
        self.assertTrue(all(c.start_line == 1 and c.end_line == 1 for c in long_chunks))
        self.assertEqual("".join(c.content for c in long_chunks), huge_line)

    def test_resource_limits_mark_truncated(self) -> None:
        repo = self.root / "repo_limits"
        self._write("repo_limits/a.py", "a = 1\n")
        self._write("repo_limits/b.py", "b = 2\n")
        self._write("repo_limits/c.py", "c = 3\n")
        self._write("repo_limits/big.py", "x = '" + "Z" * 500 + "'\n")
        self._write("repo_limits/d1/d2/deep.py", "deep = True\n")

        res_files = build_repository_chunks(
            repo, self._config(repo, max_indexed_files=1)
        )
        self.assertTrue(res_files.truncated)
        self.assertEqual(res_files.indexed_files_count, 1)

        res_size = build_repository_chunks(
            repo, self._config(repo, max_file_size_bytes=50)
        )
        self.assertTrue(res_size.truncated)
        self.assertNotIn("big.py", {c.file_path for c in res_size.chunks})

        res_total_bytes = build_repository_chunks(
            repo, self._config(repo, max_total_indexed_bytes=12)
        )
        self.assertTrue(res_total_bytes.truncated)

        res_depth = build_repository_chunks(
            repo, self._config(repo, max_traversal_depth=1)
        )
        self.assertTrue(res_depth.truncated)
        self.assertNotIn("d1/d2/deep.py", {c.file_path for c in res_depth.chunks})

        res_chunks = build_repository_chunks(
            repo, self._config(repo, max_total_chunks=1)
        )
        self.assertTrue(res_chunks.truncated)
        self.assertEqual(len(res_chunks.chunks), 1)

    def test_symlink_and_path_containment_safety(self) -> None:
        repo = self.root / "repo_safe"
        outside = self.root / "outside_dir"
        self._write("repo_safe/inside.py", "ok = True\n")
        self._write("outside_dir/secret.py", "nope = True\n")

        # Symlink test (may be skipped on Windows without developer mode/elevation)
        link_path = repo / "link.py"
        try:
            os.symlink(outside / "secret.py", link_path)
            result = build_repository_chunks(repo, self._config(repo))
            self.assertEqual({c.file_path for c in result.chunks}, {"inside.py"})
            self.assertGreaterEqual(result.skipped_files_count, 1)
        except OSError:
            pass

        # Path outside allowed base dir is rejected cleanly.
        with tempfile.TemporaryDirectory() as external_tmp:
            db = self.SessionLocal()
            try:
                analysis = _create_analysis_record(db, "ext", Path(external_tmp))
                with self.assertRaises(ValueError):
                    index_repository_analysis(db, analysis.id, config=self._config(repo))
                failed = get_repository_index(db, analysis.id)
                self.assertIsNotNone(failed)
                self.assertEqual(failed.status, "failed")
            finally:
                db.close()

    def test_empty_repo_and_missing_path_lifecycle(self) -> None:
        empty_repo = self.root / "empty_repo"
        empty_repo.mkdir()
        missing_repo = self.root / "does_not_exist"

        db = self.SessionLocal()
        try:
            empty_analysis = _create_analysis_record(db, "empty", empty_repo)
            empty_index = index_repository_analysis(
                db, empty_analysis.id, config=self._config(empty_repo)
            )
            self.assertEqual(empty_index.status, "empty")
            self.assertEqual(empty_index.total_chunks, 0)

            missing_analysis = _create_analysis_record(db, "missing", missing_repo)
            with self.assertRaises(ValueError):
                index_repository_analysis(
                    db, missing_analysis.id, config=self._config(missing_repo)
                )
            failed_index = get_repository_index(db, missing_analysis.id)
            self.assertIsNotNone(failed_index)
            self.assertEqual(failed_index.status, "failed")

            with self.assertRaises(AnalysisNotFoundError):
                index_repository_analysis(db, 99999, config=self._config(empty_repo))
        finally:
            db.close()

    def test_isolation_idempotency_force_reindex_and_atomic_preservation(self) -> None:
        repo1 = self.root / "iso_1"
        repo2 = self.root / "iso_2"
        self._write("iso_1/one.py", "ONE = 1\n")
        self._write("iso_2/two.py", "TWO = 2\n")

        db = self.SessionLocal()
        try:
            a1 = _create_analysis_record(db, "one", repo1, source_type="github", source_commit="abc1234")
            a2 = _create_analysis_record(db, "two", repo2)

            idx1 = index_repository_analysis(db, a1.id, config=self._config(repo1))
            idx2 = index_repository_analysis(db, a2.id, config=self._config(repo2))
            self.assertEqual(idx1.status, "ready")
            self.assertEqual(idx1.index_version, INDEX_VERSION)
            self.assertEqual(idx1.chunking_version, CHUNKING_VERSION)
            self.assertEqual(idx1.source_commit, "abc1234")
            self.assertNotEqual(idx1.id, idx2.id)

            chunks1 = db.query(RepositoryChunk).filter_by(index_id=idx1.id).all()
            chunks2 = db.query(RepositoryChunk).filter_by(index_id=idx2.id).all()
            self.assertEqual([c.file_path for c in chunks1], ["one.py"])
            self.assertEqual([c.file_path for c in chunks2], ["two.py"])

            # Idempotent re-call does not rewrite existing ready index.
            self._write("iso_1/added_later.py", "LATER = 3\n")
            idx1_repeat = index_repository_analysis(db, a1.id, force=False, config=self._config(repo1))
            self.assertEqual(idx1_repeat.total_chunks, 1)
            self.assertEqual(idx1_repeat.updated_at, idx1.updated_at)

            # Force reindex picks up added file and removes deleted file atomically.
            (repo1 / "one.py").unlink()
            idx1_forced = index_repository_analysis(db, a1.id, force=True, config=self._config(repo1))
            self.assertEqual(idx1_forced.id, idx1.id)
            self.assertEqual(idx1_forced.indexed_files_count, 1)
            refreshed = db.query(RepositoryChunk).filter_by(index_id=idx1.id).all()
            self.assertEqual([c.file_path for c in refreshed], ["added_later.py"])

            # Failed forced refresh after removing directory preserves previous ready index.
            (repo1 / "added_later.py").unlink()
            repo1.rmdir()
            with self.assertRaises(ValueError):
                index_repository_analysis(db, a1.id, force=True, config=self._config(repo1))
            preserved = get_repository_index(db, a1.id)
            self.assertEqual(preserved.status, "ready")
            self.assertEqual(preserved.total_chunks, 1)
        finally:
            db.close()

    def test_existing_tables_compatibility_and_phase_2b_response_contract(self) -> None:
        db = self.SessionLocal()
        try:
            review = Review(
                code="print(1)",
                review="Looks fine",
                language="python",
                model="test-model",
            )
            db.add(review)
            db.commit()

            tables = set(inspect(self.engine).get_table_names())
            self.assertTrue(
                {"reviews", "project_analyses", "repository_indexes", "repository_chunks"}.issubset(tables)
            )

            repo = self.root / "phase2b_repo"
            self._write("phase2b_repo/main.py", "print('hi')\n")
            fake_map = ProjectMap(
                project_name="phase2b_repo",
                languages=["Python"],
                frameworks=[],
                framework_confidence=[],
                package_managers=[],
                file_counts={"total": 1, ".py": 1},
                important_files=[],
                entry_points=["main.py"],
                directory_summary=[],
                database_signals=[],
                file_classifications=[],
            )
            repo_meta = {
                "repository_name": "sample",
                "owner": "octocat",
                "default_branch": "main",
                "resolved_ref": "v1.0.0",
                "commit_sha": "0123456789abcdef",
                "description": "Demo repo",
                "stars": 42,
                "forks": 7,
            }
            source = PreparedProjectSource(
                project_root=repo,
                metadata=SourceMetadata(
                    source_type="github",
                    source_locator="https://github.com/octocat/sample",
                    source_ref="v1.0.0",
                    source_commit="0123456789abcdef",
                    repository_metadata=repo_meta,
                ),
            )

            with (
                patch("services.project_pipeline_service.scan_project", return_value=fake_map),
                patch("services.project_pipeline_service.generate_project_review", return_value="{}"),
            ):
                response = analyze_project(db, source)

            self.assertIsInstance(response, ProjectScanResponse)
            self.assertIsNotNone(response.id)
            self.assertEqual(response.source_type, "github")
            self.assertEqual(response.source_locator, "https://github.com/octocat/sample")
            self.assertEqual(response.source_ref, "v1.0.0")
            self.assertEqual(response.source_commit, "0123456789abcdef")
            self.assertEqual(response.repository_metadata, repo_meta)

            reloaded = get_project_analysis(db, response.id)
            self.assertIsNotNone(reloaded)
            self.assertEqual(reloaded.repository_metadata, repo_meta)
            self.assertEqual(db.query(Review).count(), 1)
        finally:
            db.close()

    def test_index_api_routes(self) -> None:
        repo = self.root / "api_repo"
        self._write("api_repo/app.py", "def run():\n    return 'ok'\n")

        db = self.SessionLocal()
        analysis = _create_analysis_record(db, "api_repo", repo)
        analysis_id = analysis.id
        db.close()

        app = FastAPI()
        app.include_router(project_router)

        def override_get_db():
            session = self.SessionLocal()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[database.get_db] = override_get_db
        client = TestClient(app)

        # 404 before index exists
        self.assertEqual(client.get(f"/api/projects/{analysis_id}/index").status_code, 404)
        self.assertEqual(client.get("/api/projects/99999/index").status_code, 404)
        self.assertEqual(client.post("/api/projects/99999/index").status_code, 404)

        custom_cfg = self._config(repo)
        with patch(
            "routes.project.index_repository_analysis",
            side_effect=lambda session, aid, force=False: index_repository_analysis(
                session, aid, force=force, config=custom_cfg
            ),
        ):
            created = client.post(f"/api/projects/{analysis_id}/index")
            self.assertEqual(created.status_code, 200)
            payload = created.json()
            self.assertEqual(payload["analysis_id"], analysis_id)
            self.assertEqual(payload["status"], "ready")
            self.assertEqual(payload["indexed_files_count"], 1)
            self.assertEqual(payload["total_chunks"], 1)
            self.assertEqual(payload["index_version"], INDEX_VERSION)
            self.assertEqual(payload["chunking_version"], CHUNKING_VERSION)
            self.assertNotIn("project_path", payload)

            fetched = client.get(f"/api/projects/{analysis_id}/index")
            self.assertEqual(fetched.status_code, 200)
            self.assertEqual(fetched.json()["id"], payload["id"])

            forced = client.post(f"/api/projects/{analysis_id}/index?force=true")
            self.assertEqual(forced.status_code, 200)
            self.assertEqual(forced.json()["id"], payload["id"])

    def test_requirements_declares_python_dotenv(self) -> None:
        requirements = (BACKEND_DIR / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("python-dotenv", requirements.lower())


if __name__ == "__main__":
    unittest.main()
