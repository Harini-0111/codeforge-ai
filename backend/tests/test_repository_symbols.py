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
from models.repository_architecture import RepositoryDependencyEdge  # noqa: E402
from models.repository_index import RepositoryIndex  # noqa: E402
from models.repository_symbol import RepositorySymbol  # noqa: E402
from routes.project import router as project_router  # noqa: E402
from services.repository_architecture_service import (  # noqa: E402
    parse_js_ts_file,
    parse_python_file,
)
from services.repository_index_service import (  # noqa: E402
    IndexConfig,
    index_repository_analysis,
)
from services.repository_symbol_service import (  # noqa: E402
    delete_symbols_for_index,
    extract_js_ts_symbols,
    extract_python_symbols,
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


class SymbolExtractionUnitTests(unittest.TestCase):
    def test_python_symbols_cover_classes_methods_async_nested_and_all(self):
        src = (
            "__all__ = ['Service', 'top_fn']\n"
            "class Service:\n"
            "    def run(self):\n"
            "        def inner_helper():\n"
            "            return 1\n"
            "        return inner_helper()\n"
            "    async def fetch(self):\n"
            "        return 2\n"
            "def top_fn():\n"
            "    return 3\n"
            "async def _private_async():\n"
            "    return 4\n"
        )
        status, syms = extract_python_symbols(src)
        self.assertEqual(status, "ok")
        by_qual = {s["qualified_name"]: s for s in syms}

        self.assertEqual(by_qual["Service"]["kind"], "class")
        self.assertTrue(by_qual["Service"]["is_exported"])
        self.assertIsNotNone(by_qual["Service"]["end_line"])

        self.assertEqual(by_qual["Service.run"]["kind"], "method")
        self.assertEqual(by_qual["Service.run"]["parent_name"], "Service")
        self.assertEqual(by_qual["Service.run.inner_helper"]["kind"], "function")
        self.assertEqual(by_qual["Service.run.inner_helper"]["parent_name"], "run")
        self.assertEqual(by_qual["Service.fetch"]["kind"], "async_method")
        self.assertEqual(by_qual["top_fn"]["kind"], "function")
        self.assertTrue(by_qual["top_fn"]["is_exported"])
        self.assertEqual(by_qual["_private_async"]["kind"], "async_function")
        self.assertFalse(by_qual["_private_async"]["is_exported"])

    def test_python_syntax_error_returns_empty(self):
        status, syms = extract_python_symbols("def broken(:\n  pass\n")
        self.assertEqual(status, "syntax_error")
        self.assertEqual(syms, [])

    def test_js_ts_symbols_ignore_comments_strings_and_non_fn_constants(self):
        src = (
            "// function commentedOut() {}\n"
            "const msg = 'export function insideString() {}';\n"
            "export const API_URL = 'https://example.com';\n"
            "export const CONFIG = { retry: 3 };\n"
            "export class Widget {}\n"
            "export default function MainPanel() { return null; }\n"
            "export const loadAsync = async (id) => id;\n"
            "const helperExpr = function(x) { return x; };\n"
        )
        status, syms = extract_js_ts_symbols(src)
        self.assertEqual(status, "ok")
        names = {s["name"] for s in syms}
        self.assertIn("Widget", names)
        self.assertIn("MainPanel", names)
        self.assertIn("loadAsync", names)
        self.assertIn("helperExpr", names)
        self.assertNotIn("commentedOut", names)
        self.assertNotIn("insideString", names)
        self.assertNotIn("API_URL", names)
        self.assertNotIn("CONFIG", names)
        for s in syms:
            self.assertEqual(s["confidence"], "conservative")
            self.assertEqual(s["parser_mode"], "js_conservative")

    def test_dynamic_literal_vs_computed_import_parsing(self):
        js_src = (
            "import React, { lazy } from 'react';\n"
            "const Panel = lazy(() => import('./LazyPanel'));\n"
            "const dyn = import(moduleName);\n"
        )
        status, _, _, _, imports, warnings = parse_js_ts_file(js_src)
        self.assertEqual(status, "partial")
        by_raw = {i["raw"]: i for i in imports}
        self.assertEqual(by_raw["./LazyPanel"]["kind"], "dynamic_literal_import")
        self.assertTrue(any("Dynamic import/require" in w for w in warnings))

        py_src = (
            "import importlib\n"
            "from importlib import import_module as im\n"
            "mod_a = importlib.import_module('plugins.alpha')\n"
            "mod_b = im(target_name)\n"
        )
        py_status, _, _, _, py_imports, py_warnings = parse_python_file(py_src)
        self.assertEqual(py_status, "partial")
        py_by_raw = {i["raw"]: i for i in py_imports}
        self.assertEqual(py_by_raw["plugins.alpha"]["kind"], "importlib_literal")
        self.assertTrue(any("importlib.import_module" in w for w in py_warnings))


class SymbolApiAndLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.engine, self.SessionLocal, self.client = _make_env()
        self.db = self.SessionLocal()
        self.tmp = tempfile.TemporaryDirectory(prefix="cf_sym_test_")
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

    def test_search_ranking_filters_duplicates_and_isolation(self):
        repo_a = self._create_repo(
            "repo-a",
            {
                "svc_one.py": (
                    "def process():\n    return 1\n"
                    "def Process():\n    return 2\n"
                    "def process_order():\n    return 3\n"
                    "def run_process_job():\n    return 4\n"
                ),
                "svc_two.py": "def process():\n    return 5\n",
                "ui/panel.jsx": "export function processView() { return null; }\n",
            },
        )
        repo_b = self._create_repo(
            "repo-b",
            {"secret.py": "def process():\n    return 99\n"},
        )

        # Ranking: exact -> exact_ci -> prefix -> partial
        res = self.client.get(f"/api/projects/{repo_a}/symbols/search?q=process&limit=10")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertNotIn(str(self.root), res.text)
        types = [(r["name"], r["file_path"], r["match_type"]) for r in data["results"]]
        self.assertEqual(types[0], ("process", "svc_one.py", "exact"))
        self.assertEqual(types[1], ("process", "svc_two.py", "exact"))
        self.assertEqual(types[2], ("Process", "svc_one.py", "exact_ci"))
        self.assertEqual(types[3], ("process_order", "svc_one.py", "prefix"))
        self.assertEqual(types[4], ("processView", "ui/panel.jsx", "prefix"))
        self.assertEqual(types[5], ("run_process_job", "svc_one.py", "partial"))

        # Language & kind filters + limit
        js_only = self.client.get(
            f"/api/projects/{repo_a}/symbols/search?q=process&language=javascript"
        ).json()
        self.assertEqual([r["file_path"] for r in js_only["results"]], ["ui/panel.jsx"])
        limited = self.client.get(f"/api/projects/{repo_a}/symbols/search?q=process&limit=2").json()
        self.assertEqual(limited["returned_count"], 2)
        self.assertEqual(limited["total_matches"], 6)

        # Validation errors
        self.assertEqual(self.client.get(f"/api/projects/{repo_a}/symbols/search?q=").status_code, 422)
        self.assertEqual(
            self.client.get(f"/api/projects/{repo_a}/symbols/search?q=process&limit=500").status_code,
            422,
        )
        self.assertEqual(self.client.get("/api/projects/99999/symbols/search?q=process").status_code, 404)

        # Repository isolation: repo_b symbol ID cannot be looked up under repo_a
        b_sym_id = self.client.get(
            f"/api/projects/{repo_b}/symbols/search?q=process"
        ).json()["results"][0]["symbol_id"]
        self.assertEqual(
            self.client.get(f"/api/projects/{repo_a}/symbols/{b_sym_id}/references").status_code,
            404,
        )

    def test_python_references_and_js_unsupported_status(self):
        repo_id = self._create_repo(
            "refs-repo",
            {
                "core.py": "def compute(x):\n    return x + 1\ndef self_call():\n    return compute(2)\n",
                "caller.py": "from core import compute\nresult = compute(5)\n",
                "attr_user.py": "class Obj:\n    def compute(self):\n        pass\nval = Obj().compute()\n",
                "unrelated.py": "y = compute\n",
                "ui/view.jsx": "export function RenderView() { return null; }\n",
            },
        )
        compute_id = next(
            r["symbol_id"]
            for r in self.client.get(f"/api/projects/{repo_id}/symbols/search?q=compute").json()["results"]
            if r["file_path"] == "core.py"
        )
        refs_res = self.client.get(f"/api/projects/{repo_id}/symbols/{compute_id}/references")
        self.assertEqual(refs_res.status_code, 200)
        refs_data = refs_res.json()
        self.assertEqual(refs_data["support_status"], "supported")
        by_cls: dict[str, list[str]] = {}
        for item in refs_data["references"]:
            by_cls.setdefault(item["classification"], []).append(item["file_path"])

        self.assertEqual(by_cls["definition"], ["core.py"])
        self.assertIn("core.py", by_cls["exact_syntactic_reference"])
        self.assertIn("caller.py", by_cls["exact_syntactic_reference"])
        self.assertIn("attr_user.py", by_cls["possible_attribute_reference"])
        self.assertIn("unrelated.py", by_cls["unresolved"])

        # JS/TS references return explicit unsupported status without fabricated matches
        js_id = self.client.get(
            f"/api/projects/{repo_id}/symbols/search?q=RenderView"
        ).json()["results"][0]["symbol_id"]
        js_refs = self.client.get(f"/api/projects/{repo_id}/symbols/{js_id}/references").json()
        self.assertEqual(js_refs["support_status"], "unsupported")
        self.assertEqual(js_refs["total_references"], 0)
        self.assertEqual(len(js_refs["references"]), 1)
        self.assertEqual(js_refs["references"][0]["classification"], "definition")

    def test_dynamic_literal_edges_impact_and_duplicate_prevention(self):
        repo_id = self._create_repo(
            "dyn-repo",
            {
                "frontend/src/Shell.jsx": (
                    "import React, { lazy } from 'react';\n"
                    "import StaticBox from './StaticBox';\n"
                    "const LazyBox = lazy(() => import('./LazyBox'));\n"
                    "const DupStatic = lazy(() => import('./StaticBox'));\n"
                    "const Unknown = import(dynamicPath);\n"
                ),
                "frontend/src/StaticBox.jsx": "export default function StaticBox() { return null; }\n",
                "frontend/src/LazyBox.jsx": "export default function LazyBox() { return null; }\n",
                "backend/loader.py": (
                    "import importlib\n"
                    "p = importlib.import_module('plugins.mod_one')\n"
                    "u = importlib.import_module(var_name)\n"
                ),
                "backend/plugins/mod_one.py": "def run():\n    return 1\n",
            },
        )

        ov = self.client.get(f"/api/projects/{repo_id}/architecture").json()
        deps = self.client.get(f"/api/projects/{repo_id}/architecture/dependencies").json()
        id_to_path = {n["id"]: n["file_path"] for n in deps["nodes"]}
        edge_kinds = {
            (id_to_path[e["source"]], id_to_path[e["target"]]): e["import_kind"]
            for e in deps["edges"]
        }

        # Literal React.lazy creates dependency edge with dynamic_literal_import kind
        self.assertEqual(
            edge_kinds[("frontend/src/Shell.jsx", "frontend/src/LazyBox.jsx")],
            "dynamic_literal_import",
        )
        # Duplicate static + dynamic literal edge keeps static es_import kind (no duplicate edge!)
        self.assertEqual(
            edge_kinds[("frontend/src/Shell.jsx", "frontend/src/StaticBox.jsx")],
            "es_import",
        )
        static_count = sum(
            1 for e in deps["edges"]
            if id_to_path[e["source"]] == "frontend/src/Shell.jsx"
            and id_to_path[e["target"]] == "frontend/src/StaticBox.jsx"
        )
        self.assertEqual(static_count, 1)

        # Literal Python importlib import resolves with importlib_literal kind
        self.assertEqual(
            edge_kinds[("backend/loader.py", "backend/plugins/mod_one.py")],
            "importlib_literal",
        )

        # Impact analysis on LazyBox.jsx now discovers Shell.jsx as a direct dependent!
        lazy_id = next(f["file_id"] for f in ov["files"] if f["file_path"] == "frontend/src/LazyBox.jsx")
        imp = self.client.get(f"/api/projects/{repo_id}/architecture/files/{lazy_id}/impact").json()
        self.assertEqual([d["file_path"] for d in imp["direct_dependents"]], ["frontend/src/Shell.jsx"])

    def test_lifecycle_reindex_backfill_and_deletion_cascade(self):
        repo_id = self._create_repo(
            "life-repo",
            {"alpha.py": "def old_sym():\n    return 1\n"},
        )
        status1 = self.client.get(f"/api/projects/{repo_id}/symbols/status").json()
        self.assertEqual(status1["status"], "ready")
        self.assertEqual(status1["total_symbols"], 1)

        # Modify file and force reindex -> stale symbol removed, no duplicates
        (self.root / "life-repo" / "alpha.py").unlink()
        (self.root / "life-repo" / "beta.py").write_text("def fresh_sym():\n    return 2\n", encoding="utf-8")
        index_repository_analysis(
            self.db,
            repo_id,
            force=True,
            config=IndexConfig(allowed_base_dir=self.root),
        )
        self.assertEqual(
            self.client.get(f"/api/projects/{repo_id}/symbols/search?q=old_sym").json()["total_matches"],
            0,
        )
        self.assertEqual(
            self.client.get(f"/api/projects/{repo_id}/symbols/search?q=fresh_sym").json()["total_matches"],
            1,
        )

        # Clear symbols to simulate legacy DB -> lazy backfill on search rebuilds cleanly
        idx = self.db.query(RepositoryIndex).filter(RepositoryIndex.analysis_id == repo_id).first()
        delete_symbols_for_index(self.db, idx.id)
        self.db.commit()
        self.assertEqual(
            self.db.query(RepositorySymbol).filter(RepositorySymbol.index_id == idx.id).count(),
            0,
        )
        rebuilt = self.client.get(f"/api/projects/{repo_id}/symbols/search?q=fresh_sym").json()
        self.assertEqual(rebuilt["total_matches"], 1)

        # ORM deletion of RepositoryIndex cascades symbol removal cleanly
        self.db.delete(idx)
        self.db.commit()
        self.assertEqual(
            self.db.query(RepositorySymbol).filter(RepositorySymbol.analysis_id == repo_id).count(),
            0,
        )


if __name__ == "__main__":
    unittest.main()


class SymbolAuditEdgeCaseTests(unittest.TestCase):
    """Focused audit tests covering Phase 7A edge cases and lifecycle guarantees."""

    def setUp(self):
        self.engine, self.SessionLocal, self.client = _make_env()
        self.db = self.SessionLocal()
        self.tmp = tempfile.TemporaryDirectory(prefix="cf_sym_audit_")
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

    def test_zero_symbol_repository_never_repeatedly_rebuilds(self):
        from unittest.mock import patch
        from models.repository_symbol import RepositorySymbolIndex
        import services.repository_symbol_service as sym_svc

        repo_id = self._create_repo(
            "zero-sym",
            {
                "README.md": "# Docs only\n",
                "config.json": '{"enabled": true}\n',
                "styles.css": ".box { color: red; }\n",
                "constants.js": "export const VERSION = '1.0';\nexport const FLAGS = { a: true };\n",
            },
        )
        st1 = self.client.get(f"/api/projects/{repo_id}/symbols/status").json()
        self.assertEqual(st1["status"], "empty")
        self.assertEqual(st1["total_symbols"], 0)

        # Subsequent status/search/restart-session checks must NOT rebuild!
        with patch.object(sym_svc, "build_symbols_for_index", wraps=sym_svc.build_symbols_for_index) as spy:
            self.assertEqual(self.client.get(f"/api/projects/{repo_id}/symbols/status").json()["status"], "empty")
            self.assertEqual(self.client.get(f"/api/projects/{repo_id}/symbols/search?q=VERSION").json()["total_matches"], 0)
            self.assertEqual(self.client.get(f"/api/projects/{repo_id}/symbols/search?q=foo").json()["total_matches"], 0)
            # Simulate application restart with fresh DB session
            fresh_db = self.SessionLocal()
            try:
                st_restart = sym_svc.get_symbol_index_status(fresh_db, repo_id)
                self.assertEqual(st_restart.status, "empty")
            finally:
                fresh_db.close()
            self.assertEqual(spy.call_count, 0)

        # Version mismatch MUST trigger one clean rebuild
        meta = self.db.query(RepositorySymbolIndex).filter(RepositorySymbolIndex.analysis_id == repo_id).first()
        meta.symbol_index_version = "v0-old"
        self.db.commit()
        with patch.object(sym_svc, "build_symbols_for_index", wraps=sym_svc.build_symbols_for_index) as spy2:
            st_v = sym_svc.get_symbol_index_status(self.db, repo_id)
            self.assertEqual(st_v.symbol_index_version, "v1")
            self.assertEqual(st_v.status, "empty")
            self.assertEqual(spy2.call_count, 1)

        # Explicit rebuild returns empty cleanly
        st_reb = self.client.post(f"/api/projects/{repo_id}/symbols/index").json()
        self.assertEqual(st_reb["status"], "empty")

    def test_failed_rebuild_preserves_previous_usable_symbols(self):
        from unittest.mock import patch
        import services.repository_symbol_service as sym_svc

        repo_id = self._create_repo("fail-rebuild", {"app.py": "def keep_me():\n    return 1\n"})
        self.assertEqual(self.client.get(f"/api/projects/{repo_id}/symbols/status").json()["total_symbols"], 1)

        with patch.object(sym_svc, "extract_python_symbols", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                sym_svc.rebuild_symbols_for_analysis(self.db, repo_id)

        # Previous usable index must remain intact after rollback
        self.assertEqual(
            self.client.get(f"/api/projects/{repo_id}/symbols/search?q=keep_me").json()["total_matches"],
            1,
        )

    def test_python_references_cases_a_through_j(self):
        repo_id = self._create_repo(
            "py-ref-audit",
            {
                "module_a.py": (
                    "def other_fn():\n    return 0\n"
                    "@staticmethod\n"
                    "def calculate(n=0):\n"
                    "    return calculate(n - 1) if n > 0 else 0\n"
                ),
                "module_b.py": (
                    "from module_a import calculate\n"
                    "x = calculate() + calculate()\n"
                ),
                "module_alias.py": (
                    "from module_a import calculate as compute\n"
                    "y = compute()\n"
                ),
                "module_shadow.py": (
                    "from module_a import calculate\n"
                    "def example(calculate):\n"
                    "    return calculate()\n"
                ),
                "module_unrelated_import.py": (
                    "from module_a import other_fn\n"
                    "z = calculate()\n"
                ),
                "module_c.py": "def calculate():\n    return 1\n",
                "module_d.py": "def calculate():\n    return 2\n",
                "module_nested.py": (
                    "def outer():\n"
                    "    def calculate():\n"
                    "        return 3\n"
                    "    return calculate()\n"
                ),
                "module_attr.py": (
                    "class SvcA:\n"
                    "    def execute(self): pass\n"
                    "class SvcB:\n"
                    "    def execute(self): pass\n"
                    "def go(a, b):\n"
                    "    a.execute()\n"
                    "    b.execute()\n"
                ),
            },
        )
        calc_a_id = next(
            r["symbol_id"]
            for r in self.client.get(f"/api/projects/{repo_id}/symbols/search?q=calculate").json()["results"]
            if r["file_path"] == "module_a.py"
        )
        refs = self.client.get(f"/api/projects/{repo_id}/symbols/{calc_a_id}/references").json()["references"]
        by_file: dict[str, list[tuple[str, int]]] = {}
        for r in refs:
            by_file.setdefault(r["file_path"], []).append((r["classification"], r["line"]))

        # A: Direct import + J: multiple refs on same line
        self.assertEqual([c for c, _ in by_file["module_b.py"]], ["exact_syntactic_reference", "exact_syntactic_reference"])
        # H: Recursive self-reference + I: Decorated def line is 'def calculate' (line 4)
        self.assertIn(("definition", 4), by_file["module_a.py"])
        self.assertIn(("exact_syntactic_reference", 5), by_file["module_a.py"])
        # C: Imported alias
        self.assertEqual([c for c, _ in by_file["module_alias.py"]], ["exact_syntactic_reference"])
        # D: Local parameter shadowing downgraded to unresolved
        self.assertEqual([c for c, _ in by_file["module_shadow.py"]], ["unresolved"])
        # Unrelated import from module_a does NOT justify exact match!
        self.assertEqual([c for c, _ in by_file["module_unrelated_import.py"]], ["unresolved"])
        # B & G: Duplicate/nested defs in other files NOT classified as exact references
        self.assertNotIn("exact_syntactic_reference", [c for c, _ in by_file.get("module_c.py", [])])
        self.assertNotIn("exact_syntactic_reference", [c for c, _ in by_file.get("module_d.py", [])])
        self.assertNotIn("exact_syntactic_reference", [c for c, _ in by_file.get("module_nested.py", [])])

        # E & F: Attribute ambiguity for shared method name
        exec_id = next(
            r["symbol_id"]
            for r in self.client.get(f"/api/projects/{repo_id}/symbols/search?q=execute").json()["results"]
            if r["qualified_name"] == "SvcA.execute"
        )
        exec_refs = self.client.get(f"/api/projects/{repo_id}/symbols/{exec_id}/references").json()["references"]
        attr_refs = [r for r in exec_refs if r["classification"] == "possible_attribute_reference"]
        self.assertEqual(len(attr_refs), 2)

    def test_js_comment_string_template_masking_and_line_numbers(self):
        src = (
            "// don't function lineCommentFake() {}\n"
            "/* export function blockCommentFake() {} */\n"
            "const url = \"https://example.com // not a comment\"; function sameLineFn() {}\n"
            "const s = 'export function stringFake() {}';\n"
            "const t = `\n"
            "  export class TemplateFake {}\n"
            "`;\n"
            "export const PLAIN_CONST = 123;\n"
            "const obj = { methodFake() {} };\n"
            "export default function () { return null; }\n"
            "export async function realAsync() { return 1; }\n"
            "const multiArrow = (\n"
            "  a,\n"
            "  b\n"
            ") => a + b;\n"
            "export function Card() { return <div />; }\n"
        )
        status, syms = extract_js_ts_symbols(src)
        self.assertEqual(status, "ok")
        by_name = {s["name"]: s for s in syms}

        for fake in ("lineCommentFake", "blockCommentFake", "stringFake", "TemplateFake", "PLAIN_CONST", "methodFake"):
            self.assertNotIn(fake, by_name)

        self.assertEqual(by_name["sameLineFn"]["start_line"], 3)
        self.assertEqual(by_name["realAsync"]["start_line"], 11)
        self.assertEqual(by_name["realAsync"]["kind"], "async_function")
        self.assertEqual(by_name["multiArrow"]["start_line"], 12)
        self.assertEqual(by_name["multiArrow"]["kind"], "arrow_function")
        self.assertEqual(by_name["Card"]["start_line"], 16)

    def test_dynamic_import_false_positives_and_variants(self):
        repo_id = self._create_repo(
            "dyn-audit",
            {
                "ui/Host.jsx": (
                    "// import('./FakeComment')\n"
                    "const s = \"import('./FakeString')\";\n"
                    "const d1 = import(\"./DoubleTarget\");\n"
                    "const d2 = import('./DoubleTarget');\n"
                    "const c1 = import(varName);\n"
                    "const c2 = import(`./${name}`);\n"
                    "const m = import('./DoesNotExist');\n"
                ),
                "ui/DoubleTarget.jsx": "export default function DoubleTarget() { return null; }\n",
                "ui/FakeComment.jsx": "export default function FakeComment() { return null; }\n",
                "ui/FakeString.jsx": "export default function FakeString() { return null; }\n",
                "py/loader.py": (
                    "import importlib as il\n"
                    "a = il.import_module('py.target')\n"
                    "b = il.import_module('.relative_mod')\n"
                    "c = il.import_module(dynamic_mod)\n"
                ),
                "py/target.py": "VAL = 1\n",
            },
        )
        deps = self.client.get(f"/api/projects/{repo_id}/architecture/dependencies").json()
        id_to_path = {n["id"]: n["file_path"] for n in deps["nodes"]}
        edges = [(id_to_path[e["source"]], id_to_path[e["target"]], e["import_kind"]) for e in deps["edges"]]
        # Only DoubleTarget and py.target resolved; NO FakeComment/FakeString/DoesNotExist edges!
        self.assertEqual(edges.count(("ui/Host.jsx", "ui/DoubleTarget.jsx", "dynamic_literal_import")), 1)
        self.assertNotIn("ui/FakeComment.jsx", [t for _, t, _ in edges])
        self.assertNotIn("ui/FakeString.jsx", [t for _, t, _ in edges])
        self.assertIn(("py/loader.py", "py/target.py", "importlib_literal"), edges)

    def test_existing_phase6_database_upgrade_and_http_validation(self):
        import sqlite3
        from sqlalchemy import create_engine, inspect
        from services.repository_impact_service import analyze_file_impact
        from services.repository_retrieval_service import ensure_fts_table, insert_fts_chunks, retrieve_repository_context

        # Build a genuine pre-Phase-7A SQLite DB (NO repository_symbols / repository_symbol_indexes!)
        legacy_db_path = self.root / "legacy_phase6.db"
        legacy_url = f"sqlite:///{legacy_db_path.as_posix()}"
        legacy_engine = create_engine(legacy_url, connect_args={"check_same_thread": False})
        from models.project_analysis import ProjectAnalysis as PA
        from models.repository_index import RepositoryIndex as RI, RepositoryChunk as RC
        from models.repository_architecture import RepositoryFileNode as RFN, RepositoryDependencyEdge as RDE
        Base.metadata.create_all(
            bind=legacy_engine,
            tables=[PA.__table__, RI.__table__, RC.__table__, RFN.__table__, RDE.__table__],
        )
        ensure_fts_table(legacy_engine)
        LegacySession = sessionmaker(bind=legacy_engine)
        ldb = LegacySession()
        pa = PA(project_name="legacy", project_path=str(self.root), source_type="local", project_map="{}", review="{}")
        ldb.add(pa); ldb.flush()
        ri = RI(analysis_id=pa.id, status="ready", indexed_files_count=2, skipped_files_count=0, total_chunks=2, index_version="v1", chunking_version="v1", truncated=False)
        ldb.add(ri); ldb.flush()
        c1 = RC(index_id=ri.id, file_path="a.py", language="python", chunk_index=0, start_line=1, end_line=2, content="def alpha():\n    return 1\n", content_hash="h1")
        c2 = RC(index_id=ri.id, file_path="b.py", language="python", chunk_index=0, start_line=1, end_line=2, content="from a import alpha\nval = alpha()\n", content_hash="h2")
        ldb.add_all([c1, c2]); ldb.flush()
        insert_fts_chunks(ldb, pa.id, ri.id, [c1, c2])
        n1 = RFN(index_id=ri.id, file_path="a.py", language="python", file_role="source", parser_mode="python_ast", parser_status="ok", is_entry_point=False, line_count=2, definition_count=1, incoming_count=1, outgoing_count=0, first_chunk_id=c1.id)
        n2 = RFN(index_id=ri.id, file_path="b.py", language="python", file_role="source", parser_mode="python_ast", parser_status="ok", is_entry_point=False, line_count=2, definition_count=0, incoming_count=0, outgoing_count=1, first_chunk_id=c2.id)
        ldb.add_all([n1, n2]); ldb.flush()
        ldb.add(RDE(index_id=ri.id, source_file_id=n2.id, target_file_id=n1.id, import_raw="a", import_kind="from_import"))
        ldb.commit()
        pa_id = pa.id
        n1_id = n1.id
        ldb.close()

        # Verify pre-upgrade DB lacks symbol tables
        pre_tables = set(inspect(legacy_engine).get_table_names())
        self.assertNotIn("repository_symbols", pre_tables)
        self.assertNotIn("repository_symbol_indexes", pre_tables)

        # Simulate Phase 7A startup (Base.metadata.create_all additive tables)
        Base.metadata.create_all(bind=legacy_engine)
        post_tables = set(inspect(legacy_engine).get_table_names())
        self.assertIn("repository_symbols", post_tables)
        self.assertIn("repository_symbol_indexes", post_tables)

        upg_db = LegacySession()
        try:
            # Existing records intact + impact + retrieval still work
            self.assertEqual(upg_db.query(PA).count(), 1)
            self.assertEqual(upg_db.query(RC).count(), 2)
            imp = analyze_file_impact(upg_db, pa_id, n1_id)
            self.assertEqual([d.file_path for d in imp.direct_dependents], ["b.py"])
            ret = retrieve_repository_context(upg_db, pa_id, "alpha")
            self.assertGreaterEqual(len(ret.results), 1)
            # Legacy ready index receives clean symbol backfill
            from services.repository_symbol_service import get_symbol_index_status, search_symbols
            st = get_symbol_index_status(upg_db, pa_id)
            self.assertEqual(st.status, "ready")
            self.assertEqual(st.total_symbols, 1)
            self.assertEqual(search_symbols(upg_db, pa_id, "alpha").total_matches, 1)
        finally:
            upg_db.close()
            legacy_engine.dispose()

        # HTTP validation edge cases
        repo_id = self._create_repo("http-val", {"x.py": "def fn_a():\n    return 1\n"})
        self.assertEqual(self.client.get(f"/api/projects/{repo_id}/symbols/search").status_code, 422)
        self.assertEqual(self.client.get(f"/api/projects/{repo_id}/symbols/search?q=   ").status_code, 400)
        self.assertEqual(self.client.get(f"/api/projects/{repo_id}/symbols/search?q=fn&limit=0").status_code, 422)
        self.assertEqual(self.client.get(f"/api/projects/{repo_id}/symbols/search?q=fn&limit=-1").status_code, 422)
        self.assertEqual(self.client.get(f"/api/projects/{repo_id}/symbols/search?q=fn&limit=101").status_code, 422)
        self.assertEqual(self.client.get(f"/api/projects/{repo_id}/symbols/search?q=%25_").status_code, 200)
        self.assertEqual(self.client.get(f"/api/projects/{repo_id}/symbols/search?q=fn&language=rust").json()["total_matches"], 0)
        self.assertEqual(self.client.get(f"/api/projects/{repo_id}/symbols/search?q=fn&kind=invalid").json()["total_matches"], 0)

    def test_file_source_window_endpoint(self):
        lines = [f"line_{i} = {i}" for i in range(1, 51)]
        repo_a = self._create_repo("src-win-a", {"big.py": "\n".join(lines) + "\n"})
        repo_b = self._create_repo("src-win-b", {"other.py": "secret = 1\n"})
        ov_a = self.client.get(f"/api/projects/{repo_a}/architecture").json()
        big_id = next(f["file_id"] for f in ov_a["files"] if f["file_path"] == "big.py")

        res = self.client.get(
            f"/api/projects/{repo_a}/architecture/files/{big_id}/source?line=25&radius=3"
        )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["start_line"], 22)
        self.assertEqual(body["end_line"], 28)
        self.assertEqual(body["highlight_line"], 25)
        self.assertIn("line_25 = 25", body["content"])
        self.assertNotIn(str(self.root), res.text)

        # Validation & cross-analysis isolation
        self.assertEqual(
            self.client.get(f"/api/projects/{repo_a}/architecture/files/{big_id}/source?line=0").status_code,
            422,
        )
        self.assertEqual(
            self.client.get(f"/api/projects/{repo_a}/architecture/files/{big_id}/source?line=1&radius=99").status_code,
            422,
        )
        self.assertEqual(
            self.client.get(f"/api/projects/{repo_b}/architecture/files/{big_id}/source?line=1").status_code,
            404,
        )

    def test_js_export_detection_trailing_named_and_negative_cases(self):
        src = (
            "// export default CommentedOnly;\n"
            "const str = 'export { StringOnly };';\n"
            "function App() { return null; }\n"
            "function Header() { return null; }\n"
            "function AliasMe() { return null; }\n"
            "function PrivateFn() { return null; }\n"
            "function ReExportedLocal() { return null; }\n"
            "export default function InlineDefault() { return null; }\n"
            "export function InlineNamed() { return null; }\n"
            "export const InlineArrow = () => null;\n"
            "export default App;\n"
            "export { Header, AliasMe as default };\n"
            "export { ReExportedLocal } from './other';\n"
        )
        status, syms = extract_js_ts_symbols(src)
        self.assertEqual(status, "ok")
        # Ensure zero duplicate symbol records created by export post-pass
        names_list = [s["name"] for s in syms]
        self.assertEqual(len(names_list), len(set(names_list)))
        by_name = {s["name"]: s for s in syms}

        self.assertTrue(by_name["App"]["is_exported"])
        self.assertTrue(by_name["Header"]["is_exported"])
        self.assertTrue(by_name["AliasMe"]["is_exported"])
        self.assertTrue(by_name["InlineDefault"]["is_exported"])
        self.assertTrue(by_name["InlineNamed"]["is_exported"])
        self.assertTrue(by_name["InlineArrow"]["is_exported"])
        # Negative cases MUST stay non-exported
        self.assertFalse(by_name["PrivateFn"]["is_exported"])
        self.assertFalse(by_name["ReExportedLocal"]["is_exported"])
        self.assertNotIn("CommentedOnly", by_name)
        self.assertNotIn("StringOnly", by_name)

    def test_source_window_boundaries_blank_lines_radii_and_truncation(self):
        from models.repository_index import RepositoryChunk
        from models.repository_architecture import RepositoryFileNode

        # Multi-chunk file with blank lines (~120 lines) to exercise middle, boundary, first/last
        raw_lines = []
        for i in range(1, 121):
            raw_lines.append("" if i % 10 == 0 else f"val_{i} = {i}")
        repo_id = self._create_repo("win-audit", {"long_mod.py": "\n".join(raw_lines) + "\n"})
        ov = self.client.get(f"/api/projects/{repo_id}/architecture").json()
        fid = next(f["file_id"] for f in ov["files"] if f["file_path"] == "long_mod.py")

        # First line with radius=0
        r0 = self.client.get(f"/api/projects/{repo_id}/architecture/files/{fid}/source?line=1&radius=0").json()
        self.assertEqual(r0["start_line"], 1)
        self.assertEqual(r0["end_line"], 1)
        self.assertEqual(r0["highlight_line"], 1)
        self.assertEqual(r0["content"], "val_1 = 1")

        # Last non-blank indexed line with default radius (12) — trailing blank EOF line is dropped by splitlines()
        rlast = self.client.get(f"/api/projects/{repo_id}/architecture/files/{fid}/source?line=119").json()
        self.assertEqual(rlast["end_line"], 119)
        self.assertEqual(rlast["highlight_line"], 119)
        self.assertTrue(rlast["content"].endswith("val_119 = 119"))

        # Middle around blank line 60 with max radius (40)
        rmid = self.client.get(f"/api/projects/{repo_id}/architecture/files/{fid}/source?line=60&radius=40").json()
        self.assertEqual(rmid["start_line"], 20)
        self.assertEqual(rmid["end_line"], 100)
        self.assertEqual(rmid["highlight_line"], 60)
        mid_lines = rmid["content"].split("\n")
        self.assertEqual(len(mid_lines), 81)
        # Blank line 60 is preserved at exact offset 40, and val_61 = 61 is right after!
        self.assertEqual(mid_lines[40], "")
        self.assertEqual(mid_lines[41], "val_61 = 61")

        # Character truncation test (MAX_SOURCE_WINDOW_CHARS = 12000)
        huge_lines = [f"v_{i} = '" + ("x" * 220) + "'" for i in range(1, 80)]
        huge_repo = self._create_repo("huge-win", {"huge.py": "\n".join(huge_lines) + "\n"})
        hov = self.client.get(f"/api/projects/{huge_repo}/architecture").json()
        hfid = next(f["file_id"] for f in hov["files"] if f["file_path"] == "huge.py")
        rhuge = self.client.get(f"/api/projects/{huge_repo}/architecture/files/{hfid}/source?line=40&radius=40").json()
        self.assertTrue(rhuge["truncated"])
        self.assertLessEqual(len(rhuge["content"]), 12000)

        # Missing chunk content returns empty content cleanly
        idx = self.db.query(RepositoryIndex).filter(RepositoryIndex.analysis_id == repo_id).first()
        self.db.query(RepositoryChunk).filter(RepositoryChunk.index_id == idx.id).delete()
        self.db.commit()
        rempty = self.client.get(f"/api/projects/{repo_id}/architecture/files/{fid}/source?line=1").json()
        self.assertEqual(rempty["content"], "")
        self.assertEqual(rempty["total_lines"], 0)
        self.assertIsNone(rempty["highlight_line"])
        self.assertEqual(
            self.client.get(f"/api/projects/{repo_id}/architecture/files/99999/source?line=1").status_code,
            404,
        )
