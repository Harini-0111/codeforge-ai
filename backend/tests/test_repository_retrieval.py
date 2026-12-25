from __future__ import annotations

import json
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
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

import database
from models.project_analysis import ProjectAnalysis
from models.repository_index import RepositoryChunk, RepositoryIndex
from models.review import Review
from routes.project import router as project_router
from services.repository_index_service import IndexConfig, index_repository_analysis
from services.repository_retrieval_service import (
    FTS_TABLE_NAME,
    MAX_QUERY_LENGTH,
    RETRIEVAL_METHOD,
    RepositoryIndexNotFoundError,
    RepositoryIndexNotReadyError,
    RetrievalAnalysisNotFoundError,
    RetrievalConfig,
    backfill_fts_index,
    check_fts5_available,
    ensure_fts_table,
    preprocess_query,
    retrieve_repository_context,
)


def _make_temp_db(db_path: Path):
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )
    database.Base.metadata.create_all(bind=engine)
    ensure_fts_table(engine)
    return engine, sessionmaker(autocommit=False, autoflush=False, bind=engine)


def _create_analysis(db, name: str, path: Path) -> ProjectAnalysis:
    sample_map = {
        "project_name": name,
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
        project_name=name,
        project_path=str(path),
        source_type="local",
        source_locator=str(path),
        project_map=json.dumps(sample_map),
        review="{}",
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


class QueryPreprocessingTests(unittest.TestCase):
    def test_engineering_question_and_identifiers(self) -> None:
        q = preprocess_query("How does GitHub repository analysis work?")
        self.assertIn("github", q.search_terms)
        self.assertIn("repository", q.search_terms)
        self.assertIn("analysis", q.search_terms)
        self.assertNotIn("how", q.search_terms)
        self.assertNotIn("does", q.search_terms)
        self.assertNotIn("How", q.exact_identifiers)
        self.assertNotIn('"how"', q.fts_expression)
        self.assertIn("GitHub", q.exact_identifiers)
        self.assertFalse(q.asks_for_docs)

        snake = preprocess_query("resolve_scan_path")
        self.assertIn("resolve_scan_path", snake.exact_identifiers)
        self.assertEqual(snake.search_terms, ["resolve", "scan", "path"])
        self.assertIn('"resolve scan path"', snake.fts_expression)

        pascal = preprocess_query("RepositoryIndex")
        self.assertIn("RepositoryIndex", pascal.exact_identifiers)
        self.assertIn("repository", pascal.search_terms)
        self.assertIn("index", pascal.search_terms)

        camel = preprocess_query("fetchProjectAnalysis")
        self.assertIn("fetchProjectAnalysis", camel.exact_identifiers)
        self.assertIn("fetch", camel.search_terms)
        self.assertIn("analysis", camel.search_terms)

    def test_filename_path_docs_and_safety(self) -> None:
        fn = preprocess_query("project_analysis_service.py")
        self.assertIn("project_analysis_service.py", fn.filename_tokens)

        path_q = preprocess_query("backend/routes/project.py")
        self.assertIn("backend/routes/project.py", path_q.path_tokens)
        self.assertIn("project.py", path_q.filename_tokens)

        docs_q = preprocess_query("README setup installation")
        self.assertTrue(docs_q.asks_for_docs)

        # FTS syntax characters are safely neutralized (every term is double-quoted).
        tricky = preprocess_query('foo OR "bar" NOT (baz*) near:1')
        for part in tricky.fts_expression.split(" OR "):
            self.assertTrue(part.startswith('"') and part.endswith('"'), part)
        for forbidden in ("(", ")", "*", ":"):
            self.assertNotIn(forbidden, tricky.fts_expression)

        for bad in ("", "   ", "?!.,::()"):
            with self.assertRaises(ValueError):
                preprocess_query(bad)

        with self.assertRaises(ValueError):
            preprocess_query("a" * (MAX_QUERY_LENGTH + 1))


class RepositoryRetrievalIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name).resolve()
        self.db_path = self.root / "retrieval.db"
        self.engine, self.SessionLocal = _make_temp_db(self.db_path)

    def tearDown(self) -> None:
        self.engine.dispose()
        self.temp_dir.cleanup()

    def _write(self, rel_path: str, content: str) -> Path:
        full_path = self.root / rel_path
        full_path.parent.mkdir(parents=True, exist_ok=True)
        full_path.write_text(content, encoding="utf-8")
        return full_path

    def _index_cfg(self, **overrides) -> IndexConfig:
        params = {
            "allowed_base_dir": self.root,
            "runtime_storage_dir": None,
        }
        params.update(overrides)
        return IndexConfig(**params)

    def test_fts5_availability_idempotent_init_and_backfill(self) -> None:
        self.assertTrue(check_fts5_available(self.engine))
        ensure_fts_table(self.engine)
        ensure_fts_table(self.engine)

        repo = self.root / "backfill_repo"
        self._write("backfill_repo/auth.py", "def verify_token(token):\n    return bool(token)\n")

        db = self.SessionLocal()
        try:
            analysis = _create_analysis(db, "backfill_repo", repo)
            idx = index_repository_analysis(db, analysis.id, config=self._index_cfg())

            # Simulate pre-existing DB rows with empty/stale FTS table.
            with self.engine.begin() as conn:
                conn.execute(text(f"DELETE FROM {FTS_TABLE_NAME}"))
                conn.execute(
                    text(
                        f"INSERT INTO {FTS_TABLE_NAME}(rowid, content, file_path, language, index_id, analysis_id) "
                        "VALUES (999999, 'stale ghost content', 'ghost.py', 'python', 999, 999)"
                    )
                )

            stats = backfill_fts_index(self.engine)
            self.assertEqual(stats["removed"], 1)
            self.assertEqual(stats["inserted"], idx.total_chunks)

            # Second backfill is a no-op
            stats2 = backfill_fts_index(self.engine)
            self.assertEqual(stats2, {"removed": 0, "inserted": 0})

            res = retrieve_repository_context(db, analysis.id, "verify_token")
            self.assertEqual(res.total_results, 1)
            self.assertEqual(res.results[0].file_path, "auth.py")
        finally:
            db.close()

    def test_reindex_sync_stale_removal_rollback_and_restart(self) -> None:
        repo = self.root / "sync_repo"
        self._write("sync_repo/old_module.py", "def legacy_alpha():\n    return 1\n")

        db = self.SessionLocal()
        try:
            analysis = _create_analysis(db, "sync_repo", repo)
            index_repository_analysis(db, analysis.id, config=self._index_cfg())

            self.assertEqual(
                retrieve_repository_context(db, analysis.id, "legacy_alpha").total_results,
                1,
            )

            # Replace file and force reindex -> stale FTS entry must disappear.
            (repo / "old_module.py").unlink()
            self._write("sync_repo/new_module.py", "def modern_beta():\n    return 2\n")
            index_repository_analysis(db, analysis.id, force=True, config=self._index_cfg())

            self.assertEqual(
                retrieve_repository_context(db, analysis.id, "legacy_alpha").total_results,
                0,
            )
            beta = retrieve_repository_context(db, analysis.id, "modern_beta")
            self.assertEqual(beta.total_results, 1)
            self.assertEqual(beta.results[0].file_path, "new_module.py")

            # Simulate failure during FTS insert -> rollback must preserve previous index & FTS.
            self._write("sync_repo/broken_refresh.py", "def never_committed():\n    pass\n")
            with patch(
                "services.repository_index_service.insert_fts_chunks",
                side_effect=RuntimeError("boom"),
            ):
                with self.assertRaises(RuntimeError):
                    index_repository_analysis(
                        db, analysis.id, force=True, config=self._index_cfg()
                    )

            after_rollback = retrieve_repository_context(db, analysis.id, "modern_beta")
            self.assertEqual(after_rollback.total_results, 1)
            self.assertEqual(
                retrieve_repository_context(db, analysis.id, "never_committed").total_results,
                0,
            )
        finally:
            db.close()

        # Re-open SQLite file with a fresh engine to verify restart persistence.
        self.engine.dispose()
        self.engine = create_engine(
            f"sqlite:///{self.db_path}",
            connect_args={"check_same_thread": False},
        )
        self.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=self.engine)
        db2 = self.SessionLocal()
        try:
            persisted = retrieve_repository_context(db2, analysis.id, "modern_beta")
            self.assertEqual(persisted.total_results, 1)
            self.assertEqual(persisted.results[0].file_path, "new_module.py")
        finally:
            db2.close()

    def test_ranking_definition_filename_and_doc_penalty(self) -> None:
        repo = self.root / "rank_repo"
        self._write(
            "rank_repo/README.md",
            "# Demo\n\nThis project uses resolve_scan_path for scanning folders.\n",
        )
        self._write(
            "rank_repo/caller.py",
            "from scanner import resolve_scan_path\n\nresult = resolve_scan_path('.')\n",
        )
        self._write(
            "rank_repo/services/scanner.py",
            "def resolve_scan_path(root_path: str):\n    return root_path\n",
        )

        db = self.SessionLocal()
        try:
            analysis = _create_analysis(db, "rank_repo", repo)
            index_repository_analysis(db, analysis.id, config=self._index_cfg())

            res = retrieve_repository_context(db, analysis.id, "resolve_scan_path")
            self.assertEqual(res.retrieval_method, RETRIEVAL_METHOD)
            self.assertGreaterEqual(res.total_results, 2)
            # Definition must outrank caller and README mention.
            self.assertEqual(res.results[0].file_path, "services/scanner.py")
            self.assertEqual(res.results[0].match_signals["definition"], 1.0)
            self.assertNotEqual(res.results[0].file_path, "README.md")

            # Filename query prioritizes exact filename.
            fn_res = retrieve_repository_context(db, analysis.id, "scanner.py")
            self.assertEqual(fn_res.results[0].file_path, "services/scanner.py")

            # Explicit docs query allows README to rank first.
            doc_res = retrieve_repository_context(db, analysis.id, "README resolve_scan_path")
            self.assertEqual(doc_res.results[0].file_path, "README.md")
        finally:
            db.close()

    def test_context_limits_overlap_duplicates_and_deterministic_order(self) -> None:
        repo = self.root / "ctx_repo"
        # Identical content in two files -> duplicate hash suppressed.
        dup_body = "def shared_token_alpha():\n    return 'same'\n"
        self._write("ctx_repo/copy_a.py", dup_body)
        self._write("ctx_repo/copy_b.py", dup_body)
        # Multi-chunk file to test per-file cap and context budget.
        big_parts = [
            f"def alpha_fn_{i}():\n    return 'shared_token_alpha_{i}_" + ("x" * 120) + "'\n"
            for i in range(6)
        ]
        self._write("ctx_repo/multi.py", "\n".join(big_parts))

        db = self.SessionLocal()
        try:
            analysis = _create_analysis(db, "ctx_repo", repo)
            index_repository_analysis(
                db,
                analysis.id,
                config=self._index_cfg(chunk_max_chars=260, chunk_min_chars=80),
            )

            cfg = RetrievalConfig(
                max_results=3,
                max_context_chars=550,
                max_chunks_per_file=2,
            )
            r1 = retrieve_repository_context(db, analysis.id, "shared_token_alpha", config=cfg)
            r2 = retrieve_repository_context(db, analysis.id, "shared_token_alpha", config=cfg)

            self.assertEqual(
                [(c.file_path, c.chunk_index, c.score) for c in r1.results],
                [(c.file_path, c.chunk_index, c.score) for c in r2.results],
            )
            self.assertLessEqual(r1.total_results, 3)
            self.assertLessEqual(r1.context_chars, 550)
            self.assertTrue(r1.truncated)
            # Only one of copy_a.py / copy_b.py should survive duplicate suppression.
            copies = [c.file_path for c in r1.results if c.file_path in {"copy_a.py", "copy_b.py"}]
            self.assertLessEqual(len(copies), 1)
            # Per-file limit enforced.
            multi_hits = [c for c in r1.results if c.file_path == "multi.py"]
            self.assertLessEqual(len(multi_hits), 2)
        finally:
            db.close()

    def test_empty_missing_failed_and_truncated_index_states(self) -> None:
        empty_repo = self.root / "empty_repo"
        empty_repo.mkdir()
        trunc_repo = self.root / "trunc_repo"
        self._write("trunc_repo/a.py", "def needle_term(): pass\n")
        self._write("trunc_repo/b.py", "def second_file(): pass\n")
        missing_repo = self.root / "missing_repo"

        db = self.SessionLocal()
        try:
            with self.assertRaises(RetrievalAnalysisNotFoundError):
                retrieve_repository_context(db, 99999, "needle_term")

            a_empty = _create_analysis(db, "empty", empty_repo)
            with self.assertRaises(RepositoryIndexNotFoundError):
                retrieve_repository_context(db, a_empty.id, "needle_term")

            index_repository_analysis(db, a_empty.id, config=self._index_cfg())
            empty_res = retrieve_repository_context(db, a_empty.id, "needle_term")
            self.assertEqual(empty_res.index_status, "empty")
            self.assertEqual(empty_res.total_results, 0)
            self.assertFalse(empty_res.truncated)

            a_missing = _create_analysis(db, "missing", missing_repo)
            with self.assertRaises(ValueError):
                index_repository_analysis(db, a_missing.id, config=self._index_cfg())
            with self.assertRaises(RepositoryIndexNotReadyError):
                retrieve_repository_context(db, a_missing.id, "needle_term")

            a_trunc = _create_analysis(db, "trunc", trunc_repo)
            index_repository_analysis(
                db, a_trunc.id, config=self._index_cfg(max_indexed_files=1)
            )
            trunc_res = retrieve_repository_context(db, a_trunc.id, "needle_term")
            self.assertTrue(trunc_res.index_truncated)
            self.assertEqual(trunc_res.total_results, 1)
        finally:
            db.close()

    def test_repository_isolation_distinct_and_identical_files(self) -> None:
        repo1 = self.root / "iso_repo_1"
        repo2 = self.root / "iso_repo_2"
        self._write("iso_repo_1/service.py", "def unique_one():\n    return 'alpha_secret_1'\n")
        self._write("iso_repo_2/service.py", "def unique_two():\n    return 'beta_secret_2'\n")
        self._write("iso_repo_1/shared.py", "def common_helper():\n    return 'shared'\n")
        self._write("iso_repo_2/shared.py", "def common_helper():\n    return 'shared'\n")

        db = self.SessionLocal()
        try:
            a1 = _create_analysis(db, "iso1", repo1)
            a2 = _create_analysis(db, "iso2", repo2)
            idx1 = index_repository_analysis(db, a1.id, config=self._index_cfg())
            idx2 = index_repository_analysis(db, a2.id, config=self._index_cfg())

            r1 = retrieve_repository_context(db, a1.id, "unique_two")
            self.assertEqual(r1.total_results, 0)

            r2 = retrieve_repository_context(db, a2.id, "unique_one")
            self.assertEqual(r2.total_results, 0)

            shared1 = retrieve_repository_context(db, a1.id, "common_helper")
            shared2 = retrieve_repository_context(db, a2.id, "common_helper")
            self.assertEqual(shared1.total_results, 1)
            self.assertEqual(shared2.total_results, 1)
            self.assertNotEqual(shared1.results[0].chunk_id, shared2.results[0].chunk_id)

            # Tampered redundant FTS metadata must not leak repo2 chunks into repo1 queries,
            # nor cause repo1 reindexing to delete repo2's authoritative FTS rowids.
            db.execute(
                text(
                    f"UPDATE {FTS_TABLE_NAME} SET analysis_id = :target_aid, index_id = :target_iid "
                    "WHERE rowid IN (SELECT id FROM repository_chunks WHERE index_id = :src_iid)"
                ),
                {"target_aid": a1.id, "target_iid": idx1.id, "src_iid": idx2.id},
            )
            db.commit()
            tampered_res = retrieve_repository_context(db, a1.id, "unique_two")
            self.assertEqual(tampered_res.total_results, 0)

            # Reindexing repo1 must not touch repo2's FTS entries even while FTS metadata is tampered.
            (repo1 / "service.py").unlink()
            index_repository_analysis(db, a1.id, force=True, config=self._index_cfg())
            self.assertEqual(
                retrieve_repository_context(db, a2.id, "unique_two").total_results,
                1,
            )
            # Startup backfill repairs the tampered metadata cleanly.
            repair_stats = backfill_fts_index(self.engine)
            self.assertGreaterEqual(repair_stats["removed"], 1)
            self.assertGreaterEqual(repair_stats["inserted"], 1)
            r2_ids = {
                c.id
                for c in db.query(RepositoryChunk).filter_by(index_id=idx2.id).all()
            }
            fts_ids_for_a2 = {
                row[0]
                for row in db.execute(
                    text(
                        f"SELECT rowid FROM {FTS_TABLE_NAME} "
                        "WHERE CAST(analysis_id AS INTEGER) = :aid"
                    ),
                    {"aid": a2.id},
                ).fetchall()
            }
            self.assertEqual(fts_ids_for_a2, r2_ids)
            self.assertNotEqual(idx1.id, idx2.id)
        finally:
            db.close()

    def test_retrieve_api_route_and_no_llm_or_network_calls(self) -> None:
        repo = self.root / "api_ret_repo"
        self._write(
            "api_ret_repo/services/github_adapter.py",
            "def fetch_github_metadata(owner, repo):\n    return {'owner': owner}\n",
        )
        db = self.SessionLocal()
        db.add(
            Review(code="x=1", review="ok", language="python", model="m")
        )
        db.commit()
        analysis = _create_analysis(db, "api_ret_repo", repo)
        index_repository_analysis(db, analysis.id, config=self._index_cfg())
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

        with (
            patch("services.llm_service.review_code", side_effect=AssertionError("LLM must not be called")),
            patch("httpx.Client", side_effect=AssertionError("External HTTP must not be called")),
        ):
            ok = client.post(
                f"/api/projects/{analysis_id}/retrieve",
                json={"query": "fetch_github_metadata", "limit": 5, "max_context_chars": 4000},
            )
            self.assertEqual(ok.status_code, 200)
            payload = ok.json()
            self.assertEqual(payload["analysis_id"], analysis_id)
            self.assertEqual(payload["retrieval_method"], RETRIEVAL_METHOD)
            self.assertEqual(payload["total_results"], 1)
            self.assertEqual(
                payload["results"][0]["file_path"],
                "services/github_adapter.py",
            )
            self.assertNotIn("project_path", payload)

            self.assertEqual(
                client.post(
                    "/api/projects/99999/retrieve",
                    json={"query": "anything"},
                ).status_code,
                404,
            )
            self.assertEqual(
                client.post(
                    f"/api/projects/{analysis_id}/retrieve",
                    json={"query": "   "},
                ).status_code,
                400,
            )

    def test_controlled_retrieval_evaluation(self) -> None:
        fixture = self.root / "eval_fixture"
        self._write(
            "eval_fixture/backend/services/llm_service.py",
            "def call_openrouter(prompt):\n    return {'url': 'https://openrouter.ai/api/v1'}\n",
        )
        self._write(
            "eval_fixture/backend/services/project_scan_service.py",
            "def resolve_scan_path(root_path):\n    return root_path\n\n"
            "def scan_project(root_path):\n    return resolve_scan_path(root_path)\n",
        )
        self._write(
            "eval_fixture/backend/services/source_adapter_service.py",
            "def prepare_github_source(repository_url, ref=None):\n    return repository_url\n",
        )
        self._write(
            "eval_fixture/backend/services/project_analysis_service.py",
            "def save_project_analysis(db, project_map, review):\n    db.add(project_map)\n",
        )
        self._write(
            "eval_fixture/backend/routes/project.py",
            "def register_project_routes(router):\n    return router\n",
        )
        self._write(
            "eval_fixture/backend/services/review_service.py",
            "def save_review(db, code, review_text):\n    db.add(review_text)\n",
        )
        self._write(
            "eval_fixture/README.md",
            "# Sample\nSupports OpenRouter, GitHub, scanning, and saving reviews.\n",
        )

        db = self.SessionLocal()
        try:
            analysis = _create_analysis(db, "eval_fixture", fixture)
            index_repository_analysis(db, analysis.id, config=self._index_cfg())

            cases = [
                ("How are OpenRouter requests handled?", "backend/services/llm_service.py"),
                ("How are repositories scanned?", "backend/services/project_scan_service.py"),
                ("How does GitHub repository analysis work?", "backend/services/source_adapter_service.py"),
                ("How are project analyses saved?", "backend/services/project_analysis_service.py"),
                ("Where are project API endpoints defined?", "backend/routes/project.py"),
                ("How are reviews persisted?", "backend/services/review_service.py"),
                ("Where is resolve_scan_path defined?", "backend/services/project_scan_service.py"),
            ]

            top1_hits = 0
            top3_hits = 0
            for query, expected_file in cases:
                res = retrieve_repository_context(db, analysis.id, query)
                ranked_files = [item.file_path for item in res.results]
                if ranked_files and ranked_files[0] == expected_file:
                    top1_hits += 1
                if expected_file in ranked_files[:3]:
                    top3_hits += 1

            self.assertGreaterEqual(top3_hits, len(cases))
            self.assertGreaterEqual(top1_hits, len(cases) - 2)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
