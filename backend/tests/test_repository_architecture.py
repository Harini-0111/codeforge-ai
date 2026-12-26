import json
import sys
import tempfile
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
from models.repository_architecture import (  # noqa: E402
    RepositoryDependencyEdge,
    RepositoryFileNode,
)
from models.repository_index import RepositoryIndex  # noqa: E402
from routes.project import router as project_router  # noqa: E402
from services.repository_architecture_service import (  # noqa: E402
    parse_js_ts_file,
    parse_python_file,
)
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


class ArchitectureParserUnitTests(unittest.TestCase):
    def test_python_ast_extracts_classes_functions_vars_and_imports(self):
        src = (
            "import os\n"
            "from .helpers import clean\n"
            "from services.db import Session\n"
            "API_VERSION = 'v1'\n"
            "class Worker(BaseWorker):\n"
            "    async def run(self):\n"
            "        pass\n"
            "async def handle_request(x):\n"
            "    return clean(x)\n"
        )
        status, classes, funcs, mod_defs, imports, warnings = parse_python_file(src)
        self.assertEqual(status, "ok")
        self.assertEqual(warnings, [])
        self.assertEqual(classes[0]["name"], "Worker")
        self.assertEqual(classes[0]["bases"], ["BaseWorker"])
        self.assertEqual(classes[0]["methods"], ["run"])
        self.assertEqual(funcs[0]["name"], "handle_request")
        self.assertTrue(funcs[0]["is_async"])
        self.assertIn("API_VERSION", [m["name"] for m in mod_defs])
        raws = [i["raw"] for i in imports]
        self.assertIn("os", raws)
        self.assertIn(".helpers", raws)
        self.assertIn("services.db", raws)

    def test_python_syntax_error_reported_gracefully(self):
        status, classes, funcs, _, _, warnings = parse_python_file("def broken(:\n  pass")
        self.assertEqual(status, "syntax_error")
        self.assertEqual(classes, [])
        self.assertEqual(funcs, [])
        self.assertTrue(warnings)

    def test_js_ts_conservative_extraction_strips_comments_and_flags_dynamic(self):
        src = (
            "// import fake from './commented';\n"
            "/* require('./block_commented') */\n"
            "import React from 'react';\n"
            "import { helper } from './utils/helper';\n"
            "const cfg = require('./config');\n"
            "const dyn = import(targetModule);\n"
            "export class Service {}\n"
            "export const renderApp = () => null;\n"
            "export default function Main() { return renderApp(); }\n"
        )
        status, classes, funcs, _, imports, warnings = parse_js_ts_file(src)
        self.assertEqual(status, "partial")
        raws = [i["raw"] for i in imports]
        self.assertIn("react", raws)
        self.assertIn("./utils/helper", raws)
        self.assertIn("./config", raws)
        self.assertNotIn("./commented", raws)
        self.assertNotIn("./block_commented", raws)
        self.assertEqual([c["name"] for c in classes], ["Service"])
        func_names = {f["name"] for f in funcs}
        self.assertIn("renderApp", func_names)
        self.assertIn("Main", func_names)
        self.assertTrue(any("Conservative" in w for w in warnings))
        self.assertTrue(any("Dynamic import" in w for w in warnings))


class ArchitectureIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.engine, self.SessionLocal, self.client = _make_env()
        self.db = self.SessionLocal()
        self.tmp_dir = tempfile.TemporaryDirectory(prefix="cf_arch_test_")
        self.root = Path(self.tmp_dir.name)

    def tearDown(self):
        self.db.close()
        self.engine.dispose()
        self.tmp_dir.cleanup()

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
            project_map=json.dumps(
                {
                    "framework_confidence": [
                        {"name": "FastAPI", "confidence": 0.9, "evidence": ["backend/main.py"]}
                    ]
                }
            ),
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

    def test_python_and_js_dependency_resolution_isolation_and_api(self):
        repo_a = self._create_repo(
            "repo-a",
            {
                "backend/main.py": "import fastapi\nfrom services.greeter import greet\nfrom .utils import tag\n",
                "backend/services/__init__.py": "",
                "backend/services/greeter.py": "from .utils_shared import fmt\ndef greet(n):\n    return fmt(n)\n",
                "backend/services/utils_shared.py": "def fmt(x):\n    return str(x)\n",
                "backend/utils.py": "def tag():\n    return 't'\n",
                "frontend/src/main.jsx": "import App from './App';\nimport axios from 'axios';\n",
                "frontend/src/App.jsx": "export default function App() { return null; }\n",
                "README.md": "# Repo A\n",
            },
        )
        repo_b = self._create_repo(
            "repo-b",
            {
                "secret_module.py": "def hidden():\n    return 1\n",
            },
        )

        # Overview API
        ov_res = self.client.get(f"/api/projects/{repo_a}/architecture")
        self.assertEqual(ov_res.status_code, 200)
        ov = ov_res.json()
        self.assertEqual(ov["total_files"], 7)  # empty __init__.py has no chunks
        self.assertGreaterEqual(ov["total_dependencies"], 4)
        self.assertGreaterEqual(ov["total_unresolved_imports"], 2)  # fastapi, axios
        self.assertNotIn("/virtual/", ov_res.text)
        self.assertNotIn(str(self.root), ov_res.text)

        # Dependencies graph API
        dep_res = self.client.get(f"/api/projects/{repo_a}/architecture/dependencies")
        self.assertEqual(dep_res.status_code, 200)
        deps = dep_res.json()
        id_to_path = {n["id"]: n["file_path"] for n in deps["nodes"]}
        edge_pairs = {(id_to_path[e["source"]], id_to_path[e["target"]]) for e in deps["edges"]}
        self.assertIn(("backend/main.py", "backend/services/greeter.py"), edge_pairs)
        self.assertIn(("backend/main.py", "backend/utils.py"), edge_pairs)
        self.assertIn(("backend/services/greeter.py", "backend/services/utils_shared.py"), edge_pairs)
        self.assertIn(("frontend/src/main.jsx", "frontend/src/App.jsx"), edge_pairs)

        # File detail API (Python AST + unresolved external import)
        main_file_id = next(f["file_id"] for f in ov["files"] if f["file_path"] == "backend/main.py")
        detail = self.client.get(f"/api/projects/{repo_a}/architecture/files/{main_file_id}").json()
        self.assertEqual(detail["parser_mode"], "python_ast")
        self.assertEqual([u["raw"] for u in detail["unresolved_imports"]], ["fastapi"])
        self.assertEqual(len(detail["resolved_dependencies"]), 2)

        # Unsupported language (README.md) produces metadata_only without invented symbols
        readme_id = next(f["file_id"] for f in ov["files"] if f["file_path"] == "README.md")
        readme_detail = self.client.get(f"/api/projects/{repo_a}/architecture/files/{readme_id}").json()
        self.assertEqual(readme_detail["parser_mode"], "metadata_only")
        self.assertEqual(readme_detail["classes"], [])
        self.assertEqual(readme_detail["functions"], [])
        self.assertEqual(readme_detail["imports"], [])

        # Cross-repository isolation check
        repo_b_ov = self.client.get(f"/api/projects/{repo_b}/architecture").json()
        repo_b_file_id = repo_b_ov["files"][0]["file_id"]
        self.assertEqual(
            self.client.get(f"/api/projects/{repo_a}/architecture/files/{repo_b_file_id}").status_code,
            404,
        )

        # Missing analysis & unindexed analysis
        self.assertEqual(self.client.get("/api/projects/99999/architecture").status_code, 404)
        unindexed = ProjectAnalysis(
            project_name="unindexed",
            project_path=str(self.root / "repo-a"),
            source_type="local",
            project_map="{}",
            review="{}",
        )
        self.db.add(unindexed)
        self.db.commit()
        self.assertEqual(
            self.client.get(f"/api/projects/{unindexed.id}/architecture").status_code,
            404,
        )

        # Optional AI explanation endpoint (mocked success + 503 unconfigured)
        with patch(
            "services.repository_architecture_service.generate_grounded_qa",
            return_value="## Overview\nbackend/main.py imports backend/services/greeter.py.",
        ):
            ex = self.client.post(f"/api/projects/{repo_a}/architecture/explain")
            self.assertEqual(ex.status_code, 200)
            self.assertIn("backend/main.py", ex.json()["referenced_files"])

        with patch(
            "services.repository_architecture_service.generate_grounded_qa",
            side_effect=ValueError("missing key"),
        ):
            self.assertEqual(
                self.client.post(f"/api/projects/{repo_a}/architecture/explain").status_code,
                503,
            )

    def test_empty_repo_and_reindex_cleanup(self):
        empty_id = self._create_repo("empty-repo", {})
        ov = self.client.get(f"/api/projects/{empty_id}/architecture").json()
        self.assertEqual(ov["total_files"], 0)
        self.assertEqual(ov["total_dependencies"], 0)

        repo_id = self._create_repo(
            "changing-repo",
            {"old_file.py": "def legacy(): pass\n"},
        )
        # Replace file on disk and force reindex
        (self.root / "changing-repo" / "old_file.py").unlink()
        (self.root / "changing-repo" / "new_file.py").write_text("def fresh(): pass\n", encoding="utf-8")
        index_repository_analysis(
            self.db,
            repo_id,
            force=True,
            config=IndexConfig(allowed_base_dir=self.root),
        )
        idx = self.db.query(RepositoryIndex).filter(RepositoryIndex.analysis_id == repo_id).first()
        paths = [
            n.file_path
            for n in self.db.query(RepositoryFileNode).filter(RepositoryFileNode.index_id == idx.id).all()
        ]
        self.assertEqual(paths, ["new_file.py"])
        edge_count = (
            self.db.query(RepositoryDependencyEdge).filter(RepositoryDependencyEdge.index_id == idx.id).count()
        )
        self.assertEqual(edge_count, 0)


if __name__ == "__main__":
    unittest.main()
