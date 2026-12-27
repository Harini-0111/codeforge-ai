import json
import sys
import tempfile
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
from models.repository_architecture import (  # noqa: E402
    RepositoryDependencyEdge,
    RepositoryFileNode,
)
from models.repository_index import RepositoryIndex  # noqa: E402
from routes.project import router as project_router  # noqa: E402
from services.repository_architecture_service import (  # noqa: E402
    delete_architecture_for_index,
)
from services.repository_impact_service import analyze_file_impact  # noqa: E402
from services.repository_index_service import (  # noqa: E402
    IndexConfig,
    index_repository_analysis,
)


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

    def override_get_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    return engine, SessionLocal, TestClient(app)


class RepositoryImpactTests(unittest.TestCase):
    def setUp(self):
        self.engine, self.SessionLocal, self.client = _make_env()
        self.db = self.SessionLocal()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()
        self.tmp.cleanup()

    def _create_repo(self, name: str, files: dict[str, str]) -> int:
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
        index_repository_analysis(
            self.db,
            analysis.id,
            config=IndexConfig(allowed_base_dir=self.root),
        )
        return analysis.id

    def _file_id(self, analysis_id: int, file_path: str) -> int:
        ov = self.client.get(f"/api/projects/{analysis_id}/architecture").json()
        return next(f["file_id"] for f in ov["files"] if f["file_path"] == file_path)

    def test_direct_indirect_shortest_path_direction_and_tests(self):
        # Forward import direction:
        #   api/routes.py -> services/billing.py -> core/money.py
        #   services/audit.py -> core/money.py
        #   api/routes.py -> services/audit.py (diamond: shorter path via billing/audit distance 2)
        #   tests/test_billing.py -> services/billing.py (connected test at distance 2 from money.py)
        #   tests/test_money_extra.py (naming candidate only — no import of money.py!)
        #   frontend/src/MoneyView.spec.tsx (naming candidate for JS/TS spec suffix!)
        #   docs/notes.md (isolated, metadata_only)
        repo_id = self._create_repo(
            "impact-core",
            {
                "core/money.py": "def add(a, b):\n    return a + b\n",
                "services/billing.py": "import decimal\nfrom core.money import add\ndef bill(a, b):\n    return add(a, b)\n",
                "services/audit.py": "from core.money import add\ndef log_sum(a, b):\n    return add(a, b)\n",
                "api/routes.py": "from services.billing import bill\nfrom services.audit import log_sum\ndef endpoint():\n    return bill(1, 2)\n",
                "api/extra_layer.py": "from api.routes import endpoint\ndef outer():\n    return endpoint()\n",
                "tests/test_billing.py": "from services.billing import bill\ndef test_ok():\n    assert bill(1, 1) == 2\n",
                "tests/test_money_extra.py": "def test_placeholder():\n    assert True\n",
                "frontend/src/MoneyView.spec.tsx": "export const spec = () => true;\n",
                "docs/notes.md": "# Notes\n",
            },
        )

        money_id = self._file_id(repo_id, "core/money.py")
        res = self.client.get(f"/api/projects/{repo_id}/architecture/files/{money_id}/impact?depth=3")
        self.assertEqual(res.status_code, 200)
        data = res.json()

        # No absolute filesystem path leakage
        self.assertNotIn(str(self.root), res.text)
        self.assertNotIn("\\", data["selected_file"]["file_path"])

        # Direct dependents: billing.py, audit.py (NOT api/routes.py!)
        direct_paths = [d["file_path"] for d in data["direct_dependents"]]
        self.assertEqual(direct_paths, ["services/audit.py", "services/billing.py"])

        # Indirect dependents at depth <= 3
        indirect_map = {d["file_path"]: d for d in data["indirect_dependents"]}
        self.assertEqual(indirect_map["api/routes.py"]["distance"], 2)
        self.assertEqual(indirect_map["tests/test_billing.py"]["distance"], 2)
        self.assertEqual(indirect_map["api/extra_layer.py"]["distance"], 3)
        # Shortest deterministic path: audit.py sorts before billing.py
        self.assertEqual(
            indirect_map["api/routes.py"]["path"],
            ["core/money.py", "services/audit.py", "api/routes.py"],
        )
        self.assertFalse(data["summary"]["has_more_beyond_depth"])

        # Test discovery distinguishes dependency-connected vs naming candidates
        tests_by_path = {t["file_path"]: t for t in data["related_tests"]}
        self.assertEqual(tests_by_path["tests/test_billing.py"]["match_type"], "dependency_connected")
        self.assertEqual(tests_by_path["tests/test_billing.py"]["distance"], 2)
        self.assertEqual(tests_by_path["tests/test_money_extra.py"]["match_type"], "naming_candidate")
        self.assertIsNone(tests_by_path["tests/test_money_extra.py"]["distance"])
        self.assertEqual(tests_by_path["frontend/src/MoneyView.spec.tsx"]["match_type"], "naming_candidate")

        # Coverage & unresolved imports reported honestly
        self.assertGreaterEqual(data["coverage"]["python_ast_files"], 6)
        self.assertEqual(data["coverage"]["js_conservative_files"], 1)
        self.assertEqual(data["coverage"]["metadata_only_files"], 1)
        self.assertGreaterEqual(data["coverage"]["total_unresolved_imports"], 1)  # decimal
        self.assertTrue(any("does not prove a change is safe" in w for w in data["warnings"]))

        # Direction sanity: changing api/extra_layer.py impacts NOTHING (does NOT walk forward to routes.py!)
        outer_id = self._file_id(repo_id, "api/extra_layer.py")
        outer_res = self.client.get(f"/api/projects/{repo_id}/architecture/files/{outer_id}/impact").json()
        self.assertEqual(outer_res["direct_dependents"], [])
        self.assertEqual(outer_res["indirect_dependents"], [])

        # Depth limit truncation flag: depth=1 from money.py misses api/routes.py
        d1 = self.client.get(f"/api/projects/{repo_id}/architecture/files/{money_id}/impact?depth=1").json()
        self.assertEqual(len(d1["direct_dependents"]), 2)
        self.assertEqual(d1["indirect_dependents"], [])
        self.assertTrue(d1["summary"]["has_more_beyond_depth"])

    def test_cycles_isolated_partial_and_errors(self):
        repo_a = self._create_repo(
            "cycle-repo",
            {
                "mod_a.py": "from mod_b import fb\ndef fa():\n    return fb()\n",
                "mod_b.py": "from mod_c import fc\ndef fb():\n    return fc()\n",
                "mod_c.py": "from mod_a import fa\ndef fc():\n    return fa()\n",
                "isolated.py": "def alone():\n    return 42\n",
                "dyn.js": "export function load(name) { return import(name); }\n",
            },
        )
        repo_b = self._create_repo("other-repo", {"other.py": "x = 1\n"})

        a_id = self._file_id(repo_a, "mod_a.py")
        cyc = self.client.get(f"/api/projects/{repo_a}/architecture/files/{a_id}/impact?depth=5").json()
        # No infinite loop, each node appears once at shortest reverse distance
        all_paths = [d["file_path"] for d in cyc["direct_dependents"] + cyc["indirect_dependents"]]
        self.assertEqual(sorted(all_paths), ["mod_b.py", "mod_c.py"])
        self.assertGreaterEqual(cyc["summary"]["cycles_encountered"], 1)
        self.assertTrue(any("circular" in w.lower() for w in cyc["warnings"]))
        # Partial JS parsing warning surfaced honestly
        self.assertEqual(cyc["coverage"]["partial_or_error_files"], 1)

        # Isolated file
        iso_id = self._file_id(repo_a, "isolated.py")
        iso = self.client.get(f"/api/projects/{repo_a}/architecture/files/{iso_id}/impact").json()
        self.assertEqual(iso["summary"]["total_dependents_count"], 0)
        self.assertTrue(any("does not prove a change is safe" in w for w in iso["warnings"]))

        # Invalid depth
        self.assertEqual(
            self.client.get(f"/api/projects/{repo_a}/architecture/files/{a_id}/impact?depth=0").status_code,
            422,
        )
        self.assertEqual(
            self.client.get(f"/api/projects/{repo_a}/architecture/files/{a_id}/impact?depth=6").status_code,
            422,
        )
        with self.assertRaises(ValueError):
            analyze_file_impact(self.db, repo_a, a_id, depth=9)

        # Cross-analysis isolation, missing analysis, invalid file ID
        other_id = self._file_id(repo_b, "other.py")
        self.assertEqual(
            self.client.get(f"/api/projects/{repo_a}/architecture/files/{other_id}/impact").status_code,
            404,
        )
        self.assertEqual(
            self.client.get(f"/api/projects/99999/architecture/files/{a_id}/impact").status_code,
            404,
        )
        self.assertEqual(
            self.client.get(f"/api/projects/{repo_a}/architecture/files/99999/impact").status_code,
            404,
        )

    def test_empty_repo_and_backfill_interaction(self):
        unindexed = ProjectAnalysis(
            project_name="unindexed",
            project_path=str(self.root),
            source_type="local",
            project_map="{}",
            review="{}",
        )
        self.db.add(unindexed)
        self.db.commit()
        self.assertEqual(
            self.client.get(f"/api/projects/{unindexed.id}/architecture/files/1/impact").status_code,
            404,
        )

        # Legacy backfill: clear architecture rows and ensure /impact triggers clean rebuild
        repo_id = self._create_repo(
            "backfill-repo",
            {
                "base.py": "VAL = 1\n",
                "user.py": "from base import VAL\n",
            },
        )
        idx = self.db.query(RepositoryIndex).filter(RepositoryIndex.analysis_id == repo_id).first()
        delete_architecture_for_index(self.db, idx.id)
        self.db.commit()
        self.assertEqual(
            self.db.query(RepositoryFileNode).filter(RepositoryFileNode.index_id == idx.id).count(),
            0,
        )
        # First read via overview rebuilds rows cleanly
        ov = self.client.get(f"/api/projects/{repo_id}/architecture").json()
        self.assertEqual(
            self.db.query(RepositoryFileNode).filter(RepositoryFileNode.index_id == idx.id).count(),
            2,
        )
        new_base_id = next(f["file_id"] for f in ov["files"] if f["file_path"] == "base.py")
        imp = self.client.get(f"/api/projects/{repo_id}/architecture/files/{new_base_id}/impact")
        self.assertEqual(imp.status_code, 200)
        self.assertEqual([d["file_path"] for d in imp.json()["direct_dependents"]], ["user.py"])

    def test_impact_uses_full_stored_graph_beyond_ui_cap(self):
        # Create 125 files (> 120 MAX_GRAPH_NODES UI cap) where all 124 leaf files import hub.py
        files = {"hub.py": "X = 1\n"}
        for i in range(124):
            files[f"leaf_{i:03d}.py"] = "from hub import X\n"
        repo_id = self._create_repo("large-repo", files)
        deps_ui = self.client.get(f"/api/projects/{repo_id}/architecture/dependencies").json()
        self.assertTrue(deps_ui["truncated"])
        self.assertEqual(len(deps_ui["nodes"]), 120)

        hub_id = self._file_id(repo_id, "hub.py")
        imp = self.client.get(f"/api/projects/{repo_id}/architecture/files/{hub_id}/impact").json()
        # Impact MUST see all 124 dependents, not just the 119 visible in UI graph!
        self.assertEqual(imp["summary"]["direct_dependents_count"], 124)
        self.assertEqual(imp["summary"]["graph_total_files"], 125)
        self.assertFalse(imp["truncated"])


if __name__ == "__main__":
    unittest.main()
