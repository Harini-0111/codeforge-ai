import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import models  # noqa: E402,F401
from database import Base, get_db  # noqa: E402
from models.project_analysis import ProjectAnalysis  # noqa: E402
from models.repository_architecture import (  # noqa: E402
    RepositoryDependencyEdge,
    RepositoryFileNode,
)
from models.repository_index import (  # noqa: E402
    RepositoryChunk,
    RepositoryChunkEmbedding,
    RepositoryIndex,
)
from models.repository_symbol import RepositorySymbol, RepositorySymbolIndex  # noqa: E402
from routes.project import router as project_router  # noqa: E402
from routes.review import router as review_router  # noqa: E402
from services.embedding_service import EmbeddingProviderError, pack_vector  # noqa: E402
from services.repository_architecture_service import (  # noqa: E402
    ensure_architecture_for_analysis,
)
from services.repository_index_service import IndexConfig, index_repository_analysis  # noqa: E402
from services.repository_symbol_service import ensure_symbols_for_analysis  # noqa: E402
from services.review_context_service import (  # noqa: E402
    DEFAULT_CATEGORY_ALLOCATIONS,
    MAX_ITEM_CONTENT_CHARS,
    MAX_SUBMITTED_CODE_CHARS,
    ReviewContextAnalysisNotFoundError,
    build_review_context,
    normalize_submitted_path,
)


class _DeterministicEmbeddingProvider:
    name = "mock"
    model = "mock-embed-v1"

    def __init__(
        self,
        query_vector: list[float] | None = None,
        *,
        should_fail: bool = False,
        return_override: list[list[float]] | None = None,
    ):
        self.query_vector = query_vector if query_vector is not None else [1.0, 0.0, 0.0]
        self.should_fail = should_fail
        self.return_override = return_override
        self.calls: list[list[str]] = []

    def embed_texts(self, texts):
        self.calls.append(list(texts))
        if self.should_fail:
            raise EmbeddingProviderError("simulated failure")
        if self.return_override is not None:
            return self.return_override
        return [list(self.query_vector) for _ in texts]


def _make_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    app = FastAPI()
    app.include_router(project_router)
    app.include_router(review_router)

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    return engine, SessionLocal, TestClient(app)


def _table_row_counts(db) -> dict[str, int]:
    inspector = inspect(db.bind)
    counts: dict[str, int] = {}
    for table_name in sorted(inspector.get_table_names()):
        if table_name.startswith("repository_chunks_fts"):
            continue
        counts[table_name] = int(
            db.execute(text(f'SELECT COUNT(*) FROM "{table_name}"')).scalar_one()
        )
    return counts


class ReviewContextTests(unittest.TestCase):
    def setUp(self):
        self.engine, self.SessionLocal, self.client = _make_env()
        self.db = self.SessionLocal()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()
        self.tmp.cleanup()

    def _create_repo(
        self,
        name: str,
        files: dict[str, str],
        *,
        do_index: bool = True,
        do_arch: bool = True,
        do_symbols: bool = True,
    ) -> int:
        repo_dir = self.root / name
        repo_dir.mkdir(parents=True, exist_ok=True)
        for rel, content in files.items():
            target = repo_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")

        analysis = ProjectAnalysis(
            project_name=name,
            project_path=str(repo_dir),
            source_type="local",
            source_locator=name,
            project_map=json.dumps({"project_name": name, "framework_confidence": []}),
            review="{}",
        )
        self.db.add(analysis)
        self.db.commit()
        self.db.refresh(analysis)

        if do_index:
            index_repository_analysis(
                self.db,
                analysis.id,
                config=IndexConfig(
                    chunk_max_chars=1200,
                    chunk_min_chars=250,
                    chunk_overlap_lines=5,
                    allowed_base_dir=self.root,
                ),
            )
            idx_row = (
                self.db.query(RepositoryIndex)
                .filter(RepositoryIndex.analysis_id == analysis.id)
                .first()
            )
            if do_arch:
                ensure_architecture_for_analysis(self.db, analysis.id)

            if do_symbols:
                ensure_symbols_for_analysis(self.db, analysis.id)
            else:
                self.db.query(RepositorySymbol).filter(
                    RepositorySymbol.index_id == idx_row.id
                ).delete()
                self.db.query(RepositorySymbolIndex).filter(
                    RepositorySymbolIndex.index_id == idx_row.id
                ).delete()
                self.db.commit()

            if not do_arch:
                self.db.query(RepositoryDependencyEdge).filter(
                    RepositoryDependencyEdge.index_id == idx_row.id
                ).delete()
                self.db.query(RepositoryFileNode).filter(
                    RepositoryFileNode.index_id == idx_row.id
                ).delete()
                self.db.commit()
        return analysis.id

    def _add_mock_embeddings(self, aid: int) -> None:
        index = self.db.query(RepositoryIndex).filter(RepositoryIndex.analysis_id == aid).first()
        chunks = self.db.query(RepositoryChunk).filter(RepositoryChunk.index_id == index.id).all()
        self.assertTrue(chunks)
        for idx, ch in enumerate(chunks):
            vec = [1.0, 0.0, 0.0] if "service.py" in ch.file_path else [0.1, 0.9, float(idx) * 0.01]
            self.db.add(
                RepositoryChunkEmbedding(
                    chunk_id=ch.id,
                    index_id=index.id,
                    provider="mock",
                    model="mock-embed-v1",
                    dimensions=3,
                    embedding_blob=pack_vector(vec),
                )
            )
        self.db.commit()

    def _sample_python_files(self) -> dict[str, str]:
        return {
            "app/math_utils.py": (
                "def normalize_score(value: float) -> float:\n"
                "    return max(0.0, min(1.0, value))\n\n"
                "class ScoreEngine:\n"
                "    def execute(self, raw: float) -> float:\n"
                "        return normalize_score(raw)\n"
            ),
            "app/service.py": (
                "from app.math_utils import ScoreEngine, normalize_score\n\n"
                "def compute_rating(raw: float) -> float:\n"
                "    engine = ScoreEngine()\n"
                "    return engine.execute(raw) + normalize_score(raw)\n"
            ),
            "app/api.py": (
                "from app.service import compute_rating\n\n"
                "def handle_request(raw: float) -> dict:\n"
                "    return {'rating': compute_rating(raw)}\n"
            ),
            "tests/test_service.py": (
                "from app.service import compute_rating\n\n"
                "def test_compute_rating():\n"
                "    assert compute_rating(0.5) >= 0.0\n"
            ),
            "tests/test_api.py": (
                "def test_api_smoke():\n"
                "    assert True\n"
            ),
        }

    def _crowded_repo_files(self) -> dict[str, str]:
        """Repo with >= 6 symbols, >= 6 chunks, >= 3 deps, >= 4 dependents, >= 2 tests."""
        files = {
            "core/dep_a.py": "def helper_a():\n    return 1\n",
            "core/dep_b.py": "def helper_b():\n    return 2\n",
            "core/dep_c.py": "def helper_c():\n    return 3\n",
            "core/target.py": (
                "from core.dep_a import helper_a\n"
                "from core.dep_b import helper_b\n"
                "from core.dep_c import helper_c\n\n"
                "def fn_one(x): return helper_a() + x\n"
                "def fn_two(x): return helper_b() + x\n"
                "def fn_three(x): return helper_c() + x\n"
                "def fn_four(x): return fn_one(x)\n"
                "def fn_five(x): return fn_two(x)\n"
                "def fn_six(x): return fn_three(x)\n"
                "def fn_seven(x): return fn_four(x) + fn_five(x)\n"
            ),
            "consumers/c1.py": "from core.target import fn_one\ndef run1(): return fn_one(1)\n",
            "consumers/c2.py": "from core.target import fn_two\ndef run2(): return fn_two(2)\n",
            "consumers/c3.py": "from core.target import fn_three\ndef run3(): return fn_three(3)\n",
            "consumers/c4.py": "from core.target import fn_four\ndef run4(): return fn_four(4)\n",
            "consumers/c5.py": "from core.target import fn_five\ndef run5(): return fn_five(5)\n",
            "tests/test_target.py": "from core.target import fn_one\ndef test_direct(): assert fn_one(1) == 2\n",
            "tests/test_consumer.py": "from consumers.c1 import run1\ndef test_indirect(): assert run1() == 2\n",
            "tests/test_target_extra.py": "def test_naming_only(): assert True\n",
        }
        return files

    # Sanity check default allocation constant sums to 16.
    def test_default_allocations_sum_to_sixteen(self):
        self.assertEqual(sum(DEFAULT_CATEGORY_ALLOCATIONS.values()), 16)
        self.assertEqual(DEFAULT_CATEGORY_ALLOCATIONS["submitted_code"], 1)
        self.assertEqual(DEFAULT_CATEGORY_ALLOCATIONS["symbol_definition"], 4)
        self.assertEqual(DEFAULT_CATEGORY_ALLOCATIONS["source_chunk"], 4)
        self.assertEqual(DEFAULT_CATEGORY_ALLOCATIONS["dependency"], 2)
        self.assertEqual(DEFAULT_CATEGORY_ALLOCATIONS["dependent"], 3)
        self.assertEqual(DEFAULT_CATEGORY_ALLOCATIONS["candidate_test"], 2)

    # 1 & 2. Candidate tests and dependents survive balanced selection even when crowded
    def test_balanced_selection_prevents_category_starvation(self):
        aid = self._create_repo("crowded", self._crowded_repo_files())
        res = build_review_context(
            self.db,
            analysis_id=aid,
            code="from core.target import fn_one\ndef fn_one(x): return x\n",
            language="python",
            file_path="core/target.py",
            max_evidence_items=16,
        )
        self.assertEqual(res.status, "ready")
        self.assertTrue(res.context_summary.submitted_file_resolved)
        self.assertIsNotNone(res.context_summary.resolved_file_id)
        self.assertEqual(res.context_summary.path_resolution_status, "resolved")

        counts = res.context_summary.counts_by_kind
        self.assertEqual(counts.get("submitted_code"), 1)
        self.assertGreaterEqual(counts.get("dependency", 0), 2)
        self.assertGreaterEqual(counts.get("dependent", 0), 3)
        self.assertGreaterEqual(counts.get("candidate_test", 0), 2)

        tests = [e for e in res.evidence if e.kind == "candidate_test"]
        rels = {t.file_path: t.metadata.get("relationship") for t in tests}
        self.assertEqual(rels.get("tests/test_target.py"), "direct")
        self.assertEqual(rels.get("tests/test_consumer.py"), "inferred")
        for t in tests:
            self.assertIs(t.metadata.get("executed"), False)
            self.assertTrue(t.metadata.get("classification_reason"))

    # 3. Redistribution when candidate tests are unavailable
    def test_redistribution_when_candidate_tests_unavailable(self):
        files = {
            k: v for k, v in self._crowded_repo_files().items() if not k.startswith("tests/")
        }
        aid = self._create_repo("no_tests", files)
        res = build_review_context(
            self.db,
            analysis_id=aid,
            code="from core.target import fn_one\ndef fn_one(x): return x\n",
            language="python",
            file_path="core/target.py",
            max_evidence_items=16,
        )
        counts = res.context_summary.counts_by_kind
        self.assertEqual(counts.get("candidate_test", 0), 0)
        # Unused test slots must be redistributed to remaining eligible categories.
        self.assertEqual(len(res.evidence), 16)
        self.assertTrue(
            counts.get("symbol_definition", 0) > 4
            or counts.get("source_chunk", 0) > 4
            or counts.get("dependent", 0) > 3
            or counts.get("dependency", 0) > 2
        )

    # 4. Redistribution when architecture is unavailable
    def test_redistribution_when_architecture_unavailable(self):
        aid = self._create_repo(
            "no_arch_redist",
            self._crowded_repo_files(),
            do_arch=False,
            do_symbols=True,
        )
        res = build_review_context(
            self.db,
            analysis_id=aid,
            code="def fn_one(x): return x\n",
            language="python",
            file_path="core/target.py",
            max_evidence_items=12,
        )
        self.assertEqual(res.status, "partial")
        self.assertFalse(res.context_summary.architecture_available)
        self.assertEqual(res.context_summary.path_resolution_status, "unsupported")
        self.assertFalse(res.context_summary.submitted_file_resolved)
        self.assertIsNone(res.context_summary.resolved_file_id)
        counts = res.context_summary.counts_by_kind
        self.assertEqual(counts.get("dependency", 0), 0)
        self.assertEqual(counts.get("dependent", 0), 0)
        self.assertEqual(counts.get("candidate_test", 0), 0)
        self.assertGreater(counts.get("symbol_definition", 0) + counts.get("source_chunk", 0), 4)

    # 5. No low-relevance evidence forced into a category & naming-only semantics
    def test_naming_only_candidate_test_and_no_forced_evidence(self):
        aid = self._create_repo(
            "naming_test",
            {
                "app/billing.py": "def charge(amount):\n    return amount\n",
                "tests/test_billing.py": "def test_charge_placeholder():\n    assert True\n",
                "app/unrelated.py": "def unrelated_fn():\n    return 'zzz'\n",
            },
        )
        res = build_review_context(
            self.db,
            analysis_id=aid,
            code="def charge(amount):\n    return amount * 1.1\n",
            language="python",
            file_path="app/billing.py",
        )
        tests = [e for e in res.evidence if e.kind == "candidate_test"]
        self.assertEqual(len(tests), 1)
        self.assertEqual(tests[0].file_path, "tests/test_billing.py")
        self.assertEqual(tests[0].confidence, "heuristic")
        self.assertEqual(tests[0].metadata.get("match_type"), "naming_candidate")
        self.assertEqual(tests[0].metadata.get("relationship"), "classification_only")
        self.assertIs(tests[0].metadata.get("executed"), False)
        # Fewer than 16 eligible items -> must NOT claim evidence_item_limit!
        self.assertNotIn("evidence_item_limit", res.context_summary.truncation_reasons)

    # 6 & 7. Stable evidence IDs and ordering across repeated identical requests
    def test_deterministic_ordering_and_sequential_ids(self):
        aid = self._create_repo("det_order", self._crowded_repo_files())
        r1 = build_review_context(
            self.db,
            analysis_id=aid,
            code="def fn_one(x): return x\n",
            language="python",
            file_path="core/target.py",
        )
        r2 = build_review_context(
            self.db,
            analysis_id=aid,
            code="def fn_one(x): return x\n",
            language="python",
            file_path="core/target.py",
        )
        expected_ids = [f"E{i}" for i in range(1, len(r1.evidence) + 1)]
        self.assertEqual([e.id for e in r1.evidence], expected_ids)
        self.assertEqual(
            [(e.id, e.kind, e.file_path, e.start_line, e.content) for e in r1.evidence],
            [(e.id, e.kind, e.file_path, e.start_line, e.content) for e in r2.evidence],
        )

    # 8. Duplicate and overlapping chunks removed
    def test_overlapping_chunks_deduplicated(self):
        large_lines = [
            f"def func_{i}(alpha_token_{i}):\n    return alpha_token_{i} + {i}\n"
            for i in range(1, 55)
        ]
        aid = self._create_repo("overlap_repo", {"app/big.py": "\n".join(large_lines)})
        res = build_review_context(
            self.db,
            analysis_id=aid,
            code="def check():\n    return func_1(1) + func_2(2)\n",
            language="python",
            file_path="app/big.py",
            query="func_1 func_2 alpha_token_1 alpha_token_2",
        )
        chunks = [e for e in res.evidence if e.kind == "source_chunk"]
        ranges = [(c.file_path, c.start_line, c.end_line) for c in chunks]
        self.assertEqual(len(ranges), len(set(ranges)))
        self.assertLessEqual(len(chunks), 2)

    # 9 & 10. Character budget fairness and oversized submitted code
    def test_character_budget_and_oversized_submitted_code_fairness(self):
        aid = self._create_repo("budget_repo", self._crowded_repo_files())
        big_code = "def big_fn():\n" + ("    x = 1234567890\n" * 600)

        # Item limit cap
        res_items = build_review_context(
            self.db,
            analysis_id=aid,
            code=big_code,
            language="python",
            file_path="core/target.py",
            max_evidence_items=2,
            max_context_chars=20000,
        )
        self.assertLessEqual(len(res_items.evidence), 2)
        self.assertTrue(res_items.context_summary.truncated)
        self.assertIn("evidence_item_limit", res_items.context_summary.truncation_reasons)
        self.assertIn("item_character_limit", res_items.context_summary.truncation_reasons)
        self.assertLessEqual(len(res_items.evidence[0].content), MAX_SUBMITTED_CODE_CHARS)

        # Small global char budget: submitted code is proportionally capped so repository
        # evidence still fits instead of being starved out!
        res_chars = build_review_context(
            self.db,
            analysis_id=aid,
            code=big_code,
            language="python",
            file_path="core/target.py",
            max_evidence_items=16,
            max_context_chars=1200,
        )
        self.assertTrue(res_chars.context_summary.truncated)
        self.assertIn("character_budget", res_chars.context_summary.truncation_reasons)
        self.assertLessEqual(res_chars.context_summary.context_chars, 1200)
        self.assertGreater(len(res_chars.evidence), 1)
        for ev in res_chars.evidence:
            self.assertLessEqual(len(ev.content), MAX_ITEM_CONTENT_CHARS)

    # 11. Separate truncation reasons (upstream retrieval_limit vs orchestrator evidence_item_limit)
    def test_separate_truncation_reasons_no_false_item_limit(self):
        aid = self._create_repo("trunc_reasons", self._sample_python_files())
        fake_retrieval = type(
            "FakeRet",
            (),
            {
                "retrieval_method": "fts5_bm25_lexical",
                "fallback_reason": None,
                "index_truncated": False,
                "truncated": True,
                "results": [],
            },
        )()
        with patch(
            "services.review_context_service.retrieve_repository_context",
            return_value=fake_retrieval,
        ):
            res = build_review_context(
                self.db,
                analysis_id=aid,
                code="def orphan():\n    return 1\n",
                language="python",
                file_path="nonexistent/missing.py",
                max_evidence_items=16,
            )
        self.assertTrue(res.context_summary.truncated)
        self.assertEqual(res.context_summary.truncation_reasons, ["retrieval_limit"])
        self.assertNotIn("evidence_item_limit", res.context_summary.truncation_reasons)

    # 12. Unknown path with lexical evidence
    def test_unknown_path_with_lexical_evidence(self):
        aid = self._create_repo("unknown_lex", self._sample_python_files())
        res = build_review_context(
            self.db,
            analysis_id=aid,
            code="def inspect_rating():\n    return compute_rating(0.5)\n",
            language="python",
            file_path="nonexistent/missing.py",
        )
        self.assertEqual(res.context_summary.path_resolution_status, "not_found")
        self.assertFalse(res.context_summary.submitted_file_resolved)
        self.assertIsNone(res.context_summary.resolved_file_id)
        chunks = [e for e in res.evidence if e.kind == "source_chunk"]
        self.assertTrue(chunks)
        for ch in chunks:
            self.assertNotIn("Chunk from submitted file", ch.retrieval_reason)
            self.assertIn("not resolved", ch.retrieval_reason.lower())
        self.assertEqual(
            [e for e in res.evidence if e.kind in {"dependency", "dependent", "candidate_test"}],
            [],
        )

    # 13. Unknown path with no lexical evidence (and unsearchable query)
    def test_unknown_path_with_no_lexical_evidence(self):
        aid = self._create_repo("unknown_empty", self._sample_python_files())
        res = build_review_context(
            self.db,
            analysis_id=aid,
            code="def zqxwv_unique_999():\n    return 999\n",
            language="python",
            file_path="nonexistent/zqxwv_missing_999.py",
        )
        self.assertEqual(res.context_summary.path_resolution_status, "not_found")
        self.assertFalse(res.context_summary.submitted_file_resolved)
        self.assertEqual(res.context_summary.retrieval_mode, "lexical")
        self.assertEqual([e.kind for e in res.evidence], ["submitted_code"])

        res_unsearchable = build_review_context(
            self.db,
            analysis_id=aid,
            code="",
            language=None,
            file_path=None,
            query="!!! ???",
        )
        self.assertEqual(res_unsearchable.status, "empty")
        self.assertEqual(res_unsearchable.context_summary.retrieval_mode, "none")
        self.assertEqual(res_unsearchable.context_summary.fallback_reason, "unsearchable_query")

    # 14. No repository context
    def test_submitted_code_only_without_analysis(self):
        res = build_review_context(
            self.db,
            analysis_id=None,
            code="def greet(name):\n    return f'hi {name}'\n",
            language="python",
            file_path="src/greet.py",
        )
        self.assertIsNone(res.analysis_id)
        self.assertEqual(res.status, "submitted_only")
        self.assertEqual(res.submitted_file, "src/greet.py")
        self.assertEqual(res.context_summary.path_resolution_status, "unsupported")
        self.assertFalse(res.context_summary.submitted_file_resolved)
        self.assertFalse(res.context_summary.repository_indexed)
        self.assertEqual(res.context_summary.retrieval_mode, "none")
        self.assertEqual(res.context_summary.semantic_calls_made, 0)
        self.assertEqual([e.id for e in res.evidence], ["E1"])
        self.assertEqual(res.evidence[0].kind, "submitted_code")

        res_no_path = build_review_context(
            self.db, analysis_id=None, code="x = 1\n", language="python", file_path=None
        )
        self.assertEqual(res_no_path.context_summary.path_resolution_status, "not_provided")

    # 15 & 16. Missing materialized symbol / architecture data without backfill writes
    def test_missing_symbol_and_architecture_indexes_without_backfill(self):
        aid_no_sym = self._create_repo("no_sym", self._sample_python_files(), do_symbols=False)
        before = _table_row_counts(self.db)
        res_sym = build_review_context(
            self.db,
            analysis_id=aid_no_sym,
            code="def compute_rating(raw):\n    return raw\n",
            language="python",
            file_path="app/service.py",
        )
        self.assertEqual(before, _table_row_counts(self.db))
        self.assertEqual(res_sym.status, "partial")
        self.assertFalse(res_sym.context_summary.symbols_available)
        self.assertTrue(res_sym.context_summary.architecture_available)

        aid_no_arch = self._create_repo(
            "no_arch", self._sample_python_files(), do_arch=False, do_symbols=False
        )
        before2 = _table_row_counts(self.db)
        res_arch = build_review_context(
            self.db,
            analysis_id=aid_no_arch,
            code="def compute_rating(raw):\n    return raw\n",
            language="python",
            file_path="app/service.py",
        )
        self.assertEqual(before2, _table_row_counts(self.db))
        self.assertEqual(res_arch.status, "partial")
        self.assertFalse(res_arch.context_summary.architecture_available)
        self.assertFalse(res_arch.context_summary.symbols_available)

    # 17 & 18. Complete semantic provider invocation accounting table (all 6 cases)
    def test_semantic_provider_invocation_accounting_all_cases(self):
        # Case A: Semantic disabled -> 0
        aid = self._create_repo("sem_cases", self._sample_python_files())
        p_disabled = _DeterministicEmbeddingProvider()
        r_disabled = build_review_context(
            self.db,
            analysis_id=aid,
            code="def compute_rating(raw): return raw\n",
            language="python",
            file_path="app/service.py",
            allow_semantic=False,
            embedding_provider=p_disabled,
        )
        self.assertEqual(r_disabled.context_summary.semantic_calls_made, 0)
        self.assertEqual(len(p_disabled.calls), 0)

        # Case B: Provider not configured -> 0
        with patch(
            "services.review_context_service.get_configured_embedding_provider",
            return_value=None,
        ):
            r_unconf = build_review_context(
                self.db,
                analysis_id=aid,
                code="def compute_rating(raw): return raw\n",
                language="python",
                file_path="app/service.py",
                allow_semantic=True,
                embedding_provider=None,
            )
        self.assertEqual(r_unconf.context_summary.semantic_calls_made, 0)
        self.assertEqual(r_unconf.context_summary.fallback_reason, "embedding_provider_disabled")

        # Case C: No eligible stored embeddings -> 0
        p_no_emb = _DeterministicEmbeddingProvider()
        r_no_emb = build_review_context(
            self.db,
            analysis_id=aid,
            code="def compute_rating(raw): return raw\n",
            language="python",
            file_path="app/service.py",
            allow_semantic=True,
            embedding_provider=p_no_emb,
        )
        self.assertEqual(r_no_emb.context_summary.semantic_calls_made, 0)
        self.assertEqual(len(p_no_emb.calls), 0)
        self.assertEqual(r_no_emb.context_summary.fallback_reason, "embeddings_missing")

        # Add mock stored embeddings for remaining 3 cases.
        self._add_mock_embeddings(aid)

        # Case D: Provider succeeds -> actual count (1)
        p_ok = _DeterministicEmbeddingProvider([1.0, 0.0, 0.0])
        r_ok = build_review_context(
            self.db,
            analysis_id=aid,
            code="def compute_rating(raw): return raw\n",
            language="python",
            file_path="app/service.py",
            allow_semantic=True,
            embedding_provider=p_ok,
        )
        self.assertEqual(r_ok.context_summary.retrieval_mode, "hybrid_fts5_rrf")
        self.assertEqual(r_ok.context_summary.semantic_calls_made, len(p_ok.calls))
        self.assertEqual(r_ok.context_summary.semantic_calls_made, 1)

        # Case E: Provider fails after invocation -> actual count (1) + lexical fallback
        p_fail = _DeterministicEmbeddingProvider(should_fail=True)
        r_fail = build_review_context(
            self.db,
            analysis_id=aid,
            code="def compute_rating(raw): return raw\n",
            language="python",
            file_path="app/service.py",
            allow_semantic=True,
            embedding_provider=p_fail,
        )
        self.assertEqual(r_fail.context_summary.retrieval_mode, "lexical")
        self.assertEqual(r_fail.context_summary.fallback_reason, "embedding_provider_error")
        self.assertEqual(r_fail.context_summary.semantic_calls_made, len(p_fail.calls))
        self.assertEqual(r_fail.context_summary.semantic_calls_made, 1)

        # Case F: Provider returns empty/invalid vector after invocation -> actual count (1)
        p_empty = _DeterministicEmbeddingProvider(return_override=[[]])
        r_empty = build_review_context(
            self.db,
            analysis_id=aid,
            code="def compute_rating(raw): return raw\n",
            language="python",
            file_path="app/service.py",
            allow_semantic=True,
            embedding_provider=p_empty,
        )
        self.assertEqual(r_empty.context_summary.retrieval_mode, "lexical")
        self.assertEqual(r_empty.context_summary.fallback_reason, "embedding_provider_error")
        self.assertEqual(r_empty.context_summary.semantic_calls_made, len(p_empty.calls))
        self.assertEqual(r_empty.context_summary.semantic_calls_made, 1)

    # 19. Individual collector failure returns partial evidence safely
    def test_individual_source_failure_returns_partial(self):
        aid = self._create_repo("partial_fail", self._sample_python_files())
        with patch(
            "services.review_context_service._collect_symbol_evidence",
            side_effect=RuntimeError("boom symbols"),
        ):
            res = build_review_context(
                self.db,
                analysis_id=aid,
                code="def compute_rating(raw):\n    return raw\n",
                language="python",
                file_path="app/service.py",
            )
        self.assertEqual(res.status, "partial")
        self.assertFalse(res.context_summary.symbols_available)
        self.assertTrue(res.context_summary.architecture_available)
        self.assertTrue(all("boom symbols" not in w for w in res.warnings))

        with patch(
            "services.review_context_service.retrieve_repository_context",
            side_effect=RuntimeError("boom retrieval"),
        ):
            res2 = build_review_context(
                self.db,
                analysis_id=aid,
                code="def compute_rating(raw):\n    return raw\n",
                language="python",
                file_path="app/service.py",
            )
        self.assertEqual(res2.status, "partial")
        self.assertEqual(res2.context_summary.retrieval_mode, "unavailable")
        self.assertTrue(all("boom retrieval" not in w for w in res2.warnings))

    # 20. No database writes from HTTP preview endpoint
    def test_http_endpoint_performs_zero_database_writes(self):
        aid = self._create_repo("readonly_http", self._crowded_repo_files())
        before = _table_row_counts(self.db)
        resp = self.client.post(
            f"/api/projects/{aid}/review-context",
            json={
                "code": "def fn_one(x): return x\n",
                "language": "python",
                "file_path": "core/target.py",
            },
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["status"], "ready")
        self.assertTrue(data["context_summary"]["submitted_file_resolved"])
        self.assertEqual(data["context_summary"]["path_resolution_status"], "resolved")
        self.assertEqual(data["context_summary"]["semantic_calls_made"], 0)
        self.assertEqual(before, _table_row_counts(self.db))

    # 21. No automatic index rebuild, backfill, or embedding generation
    def test_no_external_calls_and_no_auto_reindexing(self):
        aid = self._create_repo("no_net", self._sample_python_files())
        with patch(
            "services.review_context_service.get_configured_embedding_provider",
            side_effect=AssertionError("Must not call embedding provider when allow_semantic=False"),
        ), patch(
            "services.repository_retrieval_service.get_configured_embedding_provider",
            side_effect=AssertionError("Must not call embedding provider when allow_semantic=False"),
        ), patch(
            "services.repository_index_service.index_repository_analysis",
            side_effect=AssertionError("Must not auto-reindex"),
        ), patch(
            "services.repository_architecture_service.ensure_architecture_for_analysis",
            side_effect=AssertionError("Must not backfill architecture"),
        ), patch(
            "services.repository_symbol_service.ensure_symbols_for_analysis",
            side_effect=AssertionError("Must not backfill symbols"),
        ):
            res = build_review_context(
                self.db,
                analysis_id=aid,
                code="def compute_rating(raw):\n    return raw\n",
                language="python",
                file_path="app/service.py",
            )
        self.assertEqual(res.status, "ready")
        self.assertEqual(res.context_summary.semantic_calls_made, 0)

    # 22. Cross-analysis evidence isolation
    def test_no_cross_analysis_leakage(self):
        aid_a = self._create_repo(
            "repo_a", {"alpha/secret_a.py": "def alpha_only_token():\n    return 'ALPHA'\n"}
        )
        aid_b = self._create_repo(
            "repo_b", {"beta/public_b.py": "def beta_only_token():\n    return 'BETA'\n"}
        )
        res_a = build_review_context(
            self.db,
            analysis_id=aid_a,
            code="def inspect_item():\n    return beta_only_token()\n",
            language="python",
            file_path="alpha/secret_a.py",
            query="beta_only_token",
        )
        for ev in res_a.evidence:
            self.assertNotIn("beta/public_b.py", ev.file_path or "")
            self.assertNotIn("BETA", ev.content)
        res_b = build_review_context(
            self.db,
            analysis_id=aid_b,
            code="def inspect_item():\n    return alpha_only_token()\n",
            language="python",
            file_path="beta/public_b.py",
            query="alpha_only_token",
        )
        for ev in res_b.evidence:
            self.assertNotIn("alpha/secret_a.py", ev.file_path or "")
            self.assertNotIn("ALPHA", ev.content)

    # Additional capability warnings & unindexed/404/path sanitization checks
    def test_js_ts_and_python_method_warnings(self):
        aid_js = self._create_repo(
            "js_repo",
            {
                "src/helper.js": "export function formatLabel(x) { return String(x); }\n",
                "src/App.jsx": (
                    "import { formatLabel } from './helper';\n"
                    "export default function App() { return formatLabel(1); }\n"
                ),
            },
        )
        r_js = build_review_context(
            self.db,
            analysis_id=aid_js,
            code="export function formatLabel(x) { return x; }\n",
            language="javascript",
            file_path="src/helper.js",
        )
        self.assertTrue(any("javascript/typescript reference analysis is unsupported" in w.lower() for w in r_js.warnings))
        self.assertTrue(any("conservative regex parsing" in w.lower() for w in r_js.warnings))

        aid_py = self._create_repo("py_method", self._sample_python_files())
        r_py = build_review_context(
            self.db,
            analysis_id=aid_py,
            code="class ScoreEngine:\n    def execute(self, raw):\n        return raw\n",
            language="python",
            file_path="app/math_utils.py",
        )
        self.assertTrue(any("name-only without receiver type inference" in w.lower() for w in r_py.warnings))

    def test_unindexed_404_and_invalid_path_status(self):
        self.assertEqual(
            self.client.post(
                "/api/projects/99999/review-context",
                json={"code": "def a(): pass\n", "language": "python"},
            ).status_code,
            404,
        )
        with self.assertRaises(ReviewContextAnalysisNotFoundError):
            build_review_context(self.db, analysis_id=99999, code="x = 1")

        aid_unindexed = self._create_repo("unindexed", self._sample_python_files(), do_index=False)
        r_un = build_review_context(
            self.db,
            analysis_id=aid_unindexed,
            code="def hello(): return 1\n",
            language="python",
            file_path="app/hello.py",
        )
        self.assertEqual(r_un.status, "submitted_only")
        self.assertEqual(r_un.context_summary.path_resolution_status, "unsupported")

        for bad in (
            "C:\\Users\\alice\\secret\\app.py",
            "D:/private/key.py",
            "/etc/passwd",
            "../outside.py",
            "app/../../secret.py",
            "\\\\server\\share\\file.py",
        ):
            norm, warn = normalize_submitted_path(bad)
            self.assertIsNone(norm)
            self.assertNotIn(bad, warn or "")
            self.assertNotIn("alice", warn or "")

        r_bad = build_review_context(
            self.db,
            analysis_id=None,
            code="x = 1\n",
            language="python",
            file_path="C:\\Users\\alice\\secret\\app.py",
        )
        self.assertEqual(r_bad.context_summary.path_resolution_status, "invalid")
        self.assertNotIn("alice", r_bad.model_dump_json())

    # 23. Existing /api/review endpoint backward compatibility
    def test_existing_review_endpoint_backward_compatible(self):
        with patch("services.review_service.review_code", return_value="Clean snippet."):
            resp = self.client.post(
                "/api/review",
                json={"code": "def add(a, b): return a + b", "language": "python"},
            )
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertIn("id", body)
        self.assertIn("code", body)
        self.assertIn("language", body)
        self.assertIn("review", body)
        self.assertIn("model", body)
        self.assertIn("created_at", body)
        self.assertEqual(body["language"], "python")
        self.assertEqual(body["review"], "Clean snippet.")


if __name__ == "__main__":
    unittest.main()
