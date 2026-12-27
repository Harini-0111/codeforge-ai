from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from models.project_analysis import ProjectAnalysis
from models.repository_index import (
    RepositoryChunk,
    RepositoryChunkDetailResponse,
    RepositoryChunkEmbedding,
    RepositoryIndex,
    RepositoryIndexResponse,
)
from services.embedding_service import (
    EmbeddingProvider,
    EmbeddingProviderError,
    format_chunk_for_embedding,
    get_configured_embedding_provider,
    pack_vector,
)
from services.archive_service import BASE_STORAGE_DIR
from services.project_scan_service import resolve_scan_path
from services.repository_architecture_service import (
    build_architecture_for_index,
    delete_architecture_for_index,
)
from services.repository_symbol_service import (
    build_symbols_for_index,
    delete_symbols_for_index,
)
from services.repository_retrieval_service import (
    delete_fts_for_index,
    ensure_fts_table,
    insert_fts_chunks,
)

INDEX_VERSION = "v1"
CHUNKING_VERSION = "v1"

BINARY_SNIFF_BYTES = 8192

ALLOWED_EXTENSIONS = {
    ".py",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".java",
    ".c",
    ".cpp",
    ".h",
    ".hpp",
    ".cs",
    ".go",
    ".rs",
    ".php",
    ".rb",
    ".html",
    ".css",
    ".scss",
    ".sql",
    ".sh",
    ".yaml",
    ".yml",
    ".toml",
    ".md",
    ".txt",
    ".json",
}

ALLOWED_FILENAMES = {
    "readme",
    "dockerfile",
    "docker-compose.yml",
    "docker-compose.yaml",
    "makefile",
    "requirements.txt",
    "pyproject.toml",
    "pipfile",
    "go.mod",
    "cargo.toml",
    "composer.json",
    "gemfile",
    "package.json",
    "tsconfig.json",
    "vite.config.js",
    "vite.config.ts",
}

ENV_TEMPLATE_FILENAMES = {
    ".env.example",
    ".env.sample",
}

EXCLUDED_LOCKFILES = {
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "composer.lock",
    "cargo.lock",
    "pipfile.lock",
}

EXCLUDED_MINIFIED_SUFFIXES = (
    ".min.js",
    ".min.css",
    ".bundle.js",
    ".map",
)

IGNORED_DIRS = {
    ".git",
    "node_modules",
    "venv",
    ".venv",
    "env",
    "__pycache__",
    "dist",
    "build",
    "coverage",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".next",
    ".nuxt",
    "target",
    "out",
    ".idea",
    ".vscode",
    ".tox",
}

SENSITIVE_FILENAMES = {
    ".env",
    "credentials.json",
    "secrets.json",
    "secret.json",
    "service-account.json",
    "service_account.json",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
    ".netrc",
    ".npmrc",
    ".pypirc",
    "authorized_keys",
    "known_hosts",
}

SENSITIVE_EXTENSIONS = {
    ".pem",
    ".key",
    ".crt",
    ".cer",
    ".p12",
    ".pfx",
    ".keystore",
    ".jks",
    ".kdbx",
}

BINARY_EXTENSIONS = {
    ".pyc",
    ".pyo",
    ".exe",
    ".dll",
    ".so",
    ".dylib",
    ".class",
    ".jar",
    ".war",
    ".zip",
    ".tar",
    ".gz",
    ".7z",
    ".rar",
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".svg",
    ".mp3",
    ".mp4",
    ".mov",
    ".avi",
    ".wav",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".db",
    ".sqlite",
    ".sqlite3",
}

EXTENSION_LANGUAGE = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".java": "java",
    ".c": "c",
    ".cpp": "cpp",
    ".h": "c",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".go": "go",
    ".rs": "rust",
    ".php": "php",
    ".rb": "ruby",
    ".html": "html",
    ".css": "css",
    ".scss": "scss",
    ".sql": "sql",
    ".sh": "shell",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".md": "markdown",
    ".txt": "text",
    ".json": "json",
}

FILENAME_LANGUAGE = {
    "dockerfile": "dockerfile",
    "makefile": "makefile",
    "readme": "text",
    "pipfile": "toml",
    "gemfile": "ruby",
    "go.mod": "go",
}

SECRET_CONTENT_PATTERNS = (
    re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{20,}\b"),
)

ENV_SENSITIVE_KEY_PATTERN = re.compile(
    r"(?:API_?KEY|SECRET|TOKEN|PASSWORD|PASSWD|PWD|PRIVATE_?KEY|CREDENTIAL)",
    re.IGNORECASE,
)

ENV_PLACEHOLDER_PATTERNS = (
    re.compile(r"^<.*>$"),
    re.compile(r"^\$\{.*\}$"),
    re.compile(r"^(?:your[_-]|replace[_-]|example|sample|changeme|placeholder|todo|none|null|dummy|test[_-])", re.IGNORECASE),
    re.compile(r"^x{4,}$", re.IGNORECASE),
    re.compile(r"^\*{4,}$"),
)

LOGICAL_BOUNDARY_PATTERNS = {
    "python": re.compile(r"^\s*(?:async\s+def|def|class)\s+[A-Za-z_]"),
    "javascript": re.compile(
        r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?(?:function|class|const|let)\s+[A-Za-z_$]"
    ),
    "typescript": re.compile(
        r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?(?:function|class|interface|type|const|let)\s+[A-Za-z_$]"
    ),
    "java": re.compile(
        r"^\s*(?:public|private|protected)?\s*(?:static\s+)?(?:class|interface|enum|[A-Za-z0-9_<>,\[\]]+\s+[A-Za-z_][A-Za-z0-9_]*\s*\()"
    ),
    "csharp": re.compile(
        r"^\s*(?:public|private|protected|internal)?\s*(?:static\s+)?(?:async\s+)?(?:class|interface|struct|enum|[A-Za-z0-9_<>,\[\]]+\s+[A-Za-z_][A-Za-z0-9_]*\s*\()"
    ),
    "go": re.compile(r"^\s*(?:func|type)\s+"),
    "rust": re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?(?:fn|struct|enum|trait|impl)\s+"),
    "php": re.compile(r"^\s*(?:abstract\s+)?(?:public|private|protected)?\s*(?:function|class|interface)\s+"),
    "ruby": re.compile(r"^\s*(?:def|class|module)\s+"),
    "c": re.compile(r"^(?:static\s+)?(?:struct|enum|typedef)\b"),
    "cpp": re.compile(r"^\s*(?:class|struct|namespace|enum)\s+"),
    "markdown": re.compile(r"^#{1,6}\s+"),
}


class AnalysisNotFoundError(LookupError):
    """Raised when the requested project analysis does not exist."""


@dataclass(frozen=True)
class IndexConfig:
    max_indexed_files: int = 300
    max_file_size_bytes: int = 256 * 1024
    max_total_indexed_bytes: int = 5 * 1024 * 1024
    max_total_chunks: int = 3_000
    max_traversal_depth: int = 10
    chunk_max_chars: int = 2_000
    chunk_min_chars: int = 400
    chunk_overlap_lines: int = 5
    allowed_base_dir: Path | None = None
    runtime_storage_dir: Path | None = BASE_STORAGE_DIR


DEFAULT_INDEX_CONFIG = IndexConfig()


@dataclass(frozen=True)
class ChunkDraft:
    file_path: str
    language: str
    chunk_index: int
    start_line: int
    end_line: int
    content: str
    content_hash: str


@dataclass(frozen=True)
class IndexBuildResult:
    chunks: list[ChunkDraft]
    indexed_files_count: int
    skipped_files_count: int
    truncated: bool


def is_sensitive_filename(filename: str) -> bool:
    name_lower = filename.lower()
    if name_lower in ENV_TEMPLATE_FILENAMES:
        return False
    if name_lower in SENSITIVE_FILENAMES:
        return True
    if name_lower.startswith(".env."):
        return True
    if name_lower.startswith(("credentials.", "secrets.", "client_secret")):
        return True
    if name_lower.endswith((".credentials.json", ".secrets.json")):
        return True
    if Path(name_lower).suffix in SENSITIVE_EXTENSIONS:
        return True
    return False


def is_eligible_filename(filename: str) -> bool:
    name_lower = filename.lower()
    if is_sensitive_filename(filename):
        return False
    if name_lower in EXCLUDED_LOCKFILES:
        return False
    if name_lower.endswith(EXCLUDED_MINIFIED_SUFFIXES):
        return False
    extension = Path(name_lower).suffix
    if extension in BINARY_EXTENSIONS:
        return False
    if name_lower in ENV_TEMPLATE_FILENAMES:
        return True
    if name_lower in ALLOWED_FILENAMES:
        return True
    return extension in ALLOWED_EXTENSIONS


def contains_obvious_secret(content: str) -> bool:
    for pattern in SECRET_CONTENT_PATTERNS:
        if pattern.search(content):
            return True
    return False


def env_template_has_suspicious_value(content: str) -> bool:
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, raw_value = line.split("=", 1)
        if not ENV_SENSITIVE_KEY_PATTERN.search(key.strip()):
            continue
        value = raw_value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1].strip()
        if not value:
            continue
        if any(pattern.match(value) for pattern in ENV_PLACEHOLDER_PATTERNS):
            continue
        return True
    return False


def detect_language(filename: str) -> str:
    name_lower = filename.lower()
    if name_lower in ENV_TEMPLATE_FILENAMES:
        return "dotenv"
    if name_lower in FILENAME_LANGUAGE:
        return FILENAME_LANGUAGE[name_lower]
    return EXTENSION_LANGUAGE.get(Path(name_lower).suffix, "text")


def is_runtime_storage_dir(
    dir_path: Path,
    runtime_storage_dir: Path | None,
) -> bool:
    if runtime_storage_dir is None:
        return False
    try:
        return dir_path.resolve() == runtime_storage_dir.resolve()
    except OSError:
        return False


def resolve_index_root(project_path: str, config: IndexConfig) -> Path:
    if config.allowed_base_dir is None:
        return resolve_scan_path(project_path)

    base_dir = config.allowed_base_dir.resolve()
    candidate = Path(project_path)
    if not candidate.is_absolute():
        candidate = (base_dir / candidate).resolve()
    else:
        candidate = candidate.resolve()

    if not candidate.exists() or not candidate.is_dir():
        raise ValueError("Scan path must be an existing directory")

    try:
        candidate.relative_to(base_dir)
    except ValueError as exc:
        raise ValueError("Scan path must be within the repository") from exc

    return candidate


def read_safe_utf8_file(file_path: Path, max_bytes: int) -> str | None:
    try:
        with file_path.open("rb") as handle:
            head = handle.read(BINARY_SNIFF_BYTES)
            if b"\x00" in head:
                return None
            remaining = max(0, max_bytes - len(head))
            rest = handle.read(remaining + 1)
    except OSError:
        return None

    raw = head + rest
    if len(raw) > max_bytes:
        return None

    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def chunk_file_content(
    file_path: str,
    content: str,
    language: str,
    config: IndexConfig = DEFAULT_INDEX_CONFIG,
) -> list[ChunkDraft]:
    lines = content.splitlines(keepends=False)
    if not lines or not content.strip():
        return []

    max_chars = max(1, config.chunk_max_chars)
    min_chars = max(0, min(config.chunk_min_chars, max_chars))
    overlap_lines = max(0, config.chunk_overlap_lines)
    boundary_pattern = LOGICAL_BOUNDARY_PATTERNS.get(language)

    chunks: list[ChunkDraft] = []
    seen_keys: set[tuple[int, int, int, str]] = set()
    total_lines = len(lines)
    start = 0

    def emit_chunk(
        start_idx: int,
        end_idx: int,
        text: str,
        slice_index: int = 0,
    ) -> None:
        if not text.strip():
            return
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        start_line = start_idx + 1
        end_line = end_idx
        key = (start_line, end_line, slice_index, digest)
        if key in seen_keys:
            return
        seen_keys.add(key)
        chunks.append(
            ChunkDraft(
                file_path=file_path,
                language=language,
                chunk_index=len(chunks),
                start_line=start_line,
                end_line=end_line,
                content=text,
                content_hash=digest,
            )
        )

    while start < total_lines:
        if len(lines[start]) > max_chars:
            long_line = lines[start]
            for slice_idx, offset in enumerate(range(0, len(long_line), max_chars)):
                emit_chunk(
                    start,
                    start + 1,
                    long_line[offset : offset + max_chars],
                    slice_index=slice_idx,
                )
            start += 1
            continue

        end = start
        char_count = 0
        while end < total_lines:
            addition = len(lines[end]) + (1 if end > start else 0)
            if end > start and char_count + addition > max_chars:
                break
            if end == start and len(lines[end]) > max_chars:
                break
            char_count += addition
            end += 1

        snapped_to_logical_boundary = False
        if end < total_lines:
            prefix_chars = [0]
            for idx in range(start, end):
                step = len(lines[idx]) + (1 if idx > start else 0)
                prefix_chars.append(prefix_chars[-1] + step)

            logical_split = None
            blank_split = None
            for idx in range(end - 1, start, -1):
                size_before = prefix_chars[idx - start]
                if size_before < min_chars:
                    break
                line = lines[idx]
                if (
                    logical_split is None
                    and boundary_pattern is not None
                    and boundary_pattern.match(line)
                ):
                    logical_split = idx
                    break
                if blank_split is None and not line.strip():
                    blank_split = idx + 1

            if logical_split is not None and logical_split > start:
                end = logical_split
                snapped_to_logical_boundary = True
            elif blank_split is not None and start < blank_split < end:
                end = blank_split
                snapped_to_logical_boundary = True

        chunk_text = "\n".join(lines[start:end])
        emit_chunk(start, end, chunk_text)

        if end >= total_lines:
            break

        if snapped_to_logical_boundary or overlap_lines == 0:
            next_start = end
        else:
            step_back = min(overlap_lines, end - start - 1)
            next_start = end - step_back

        start = max(start + 1, next_start)

    return chunks


def build_repository_chunks(
    resolved_root: Path,
    config: IndexConfig = DEFAULT_INDEX_CONFIG,
) -> IndexBuildResult:
    chunks: list[ChunkDraft] = []
    indexed_files_count = 0
    skipped_files_count = 0
    total_indexed_bytes = 0
    truncated = False
    stop_indexing = False

    for root, dirnames, filenames in os.walk(resolved_root, followlinks=False):
        current_path = Path(root)
        depth = len(current_path.relative_to(resolved_root).parts)

        kept_dirs: list[str] = []
        for dirname in sorted(dirnames):
            dir_path = current_path / dirname
            if dirname in IGNORED_DIRS:
                continue
            if dir_path.is_symlink():
                skipped_files_count += 1
                continue
            if is_runtime_storage_dir(dir_path, config.runtime_storage_dir):
                continue
            if depth >= config.max_traversal_depth:
                truncated = True
                continue
            kept_dirs.append(dirname)
        dirnames[:] = kept_dirs

        for filename in sorted(filenames):
            if indexed_files_count >= config.max_indexed_files:
                truncated = True
                stop_indexing = True
                break

            file_path = current_path / filename
            if file_path.is_symlink():
                skipped_files_count += 1
                continue

            if not is_eligible_filename(filename):
                skipped_files_count += 1
                continue

            try:
                resolved_file = file_path.resolve()
                resolved_file.relative_to(resolved_root)
                file_size = resolved_file.stat().st_size
            except (OSError, ValueError):
                skipped_files_count += 1
                continue

            if file_size > config.max_file_size_bytes:
                skipped_files_count += 1
                truncated = True
                continue

            if total_indexed_bytes + file_size > config.max_total_indexed_bytes:
                skipped_files_count += 1
                truncated = True
                stop_indexing = True
                break

            content = read_safe_utf8_file(resolved_file, config.max_file_size_bytes)
            if content is None:
                skipped_files_count += 1
                continue

            if contains_obvious_secret(content):
                skipped_files_count += 1
                continue

            if (
                filename.lower() in ENV_TEMPLATE_FILENAMES
                and env_template_has_suspicious_value(content)
            ):
                skipped_files_count += 1
                continue

            rel_path = resolved_file.relative_to(resolved_root).as_posix()
            language = detect_language(filename)
            file_chunks = chunk_file_content(rel_path, content, language, config)

            remaining_chunks = config.max_total_chunks - len(chunks)
            if remaining_chunks <= 0:
                truncated = True
                stop_indexing = True
                break

            if len(file_chunks) > remaining_chunks:
                chunks.extend(file_chunks[:remaining_chunks])
                truncated = True
                stop_indexing = True
                indexed_files_count += 1
                total_indexed_bytes += file_size
                break

            chunks.extend(file_chunks)
            indexed_files_count += 1
            total_indexed_bytes += file_size

        if stop_indexing:
            break

    return IndexBuildResult(
        chunks=chunks,
        indexed_files_count=indexed_files_count,
        skipped_files_count=skipped_files_count,
        truncated=truncated,
    )


def _compute_semantic_metadata(
    db: Session | None,
    record: RepositoryIndex,
    provider: EmbeddingProvider | None = None,
) -> dict[str, object]:
    if db is None or record.status != "ready" or record.total_chunks == 0:
        return {
            "semantic_status": "disabled",
            "embedded_chunks_count": 0,
            "embedding_provider": None,
            "embedding_model": None,
        }

    resolved_provider = provider if provider is not None else get_configured_embedding_provider()
    if resolved_provider is None:
        any_count = (
            db.query(RepositoryChunkEmbedding)
            .filter(RepositoryChunkEmbedding.index_id == record.id)
            .count()
        )
        return {
            "semantic_status": "disabled",
            "embedded_chunks_count": any_count,
            "embedding_provider": None,
            "embedding_model": None,
        }

    matching_count = (
        db.query(RepositoryChunkEmbedding)
        .filter(
            RepositoryChunkEmbedding.index_id == record.id,
            RepositoryChunkEmbedding.provider == resolved_provider.name,
            RepositoryChunkEmbedding.model == resolved_provider.model,
        )
        .count()
    )
    if matching_count >= record.total_chunks:
        status = "ready"
    elif matching_count > 0:
        status = "partial"
    else:
        status = "missing"
    return {
        "semantic_status": status,
        "embedded_chunks_count": matching_count,
        "embedding_provider": resolved_provider.name,
        "embedding_model": resolved_provider.model,
    }


def to_repository_index_response(
    record: RepositoryIndex,
    db: Session | None = None,
    provider: EmbeddingProvider | None = None,
) -> RepositoryIndexResponse:
    sem = _compute_semantic_metadata(db, record, provider=provider)
    return RepositoryIndexResponse(
        id=record.id,
        analysis_id=record.analysis_id,
        source_type=record.source_type,
        source_commit=record.source_commit,
        status=record.status,
        indexed_files_count=record.indexed_files_count,
        skipped_files_count=record.skipped_files_count,
        total_chunks=record.total_chunks,
        index_version=record.index_version,
        chunking_version=record.chunking_version,
        truncated=record.truncated,
        error_message=record.error_message,
        semantic_status=str(sem["semantic_status"]),
        embedded_chunks_count=int(sem["embedded_chunks_count"]),
        embedding_provider=sem["embedding_provider"],  # type: ignore[arg-type]
        embedding_model=sem["embedding_model"],  # type: ignore[arg-type]
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _record_failed_index(
    db: Session,
    analysis: ProjectAnalysis,
    existing: RepositoryIndex | None,
    error_message: str,
) -> None:
    if existing is not None and existing.status in {"ready", "empty"}:
        # Preserve an already usable index when a forced refresh fails validation.
        return

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if existing is None:
        record = RepositoryIndex(
            analysis_id=analysis.id,
            source_type=analysis.source_type,
            source_commit=analysis.source_commit,
            status="failed",
            indexed_files_count=0,
            skipped_files_count=0,
            total_chunks=0,
            index_version=INDEX_VERSION,
            chunking_version=CHUNKING_VERSION,
            truncated=False,
            error_message=error_message[:512],
            created_at=now,
            updated_at=now,
        )
        db.add(record)
    else:
        existing.source_type = analysis.source_type
        existing.source_commit = analysis.source_commit
        existing.status = "failed"
        existing.indexed_files_count = 0
        existing.skipped_files_count = 0
        existing.total_chunks = 0
        existing.index_version = INDEX_VERSION
        existing.chunking_version = CHUNKING_VERSION
        existing.truncated = False
        existing.error_message = error_message[:512]
        existing.updated_at = now
    db.commit()


def index_repository_analysis(
    db: Session,
    analysis_id: int,
    force: bool = False,
    config: IndexConfig = DEFAULT_INDEX_CONFIG,
) -> RepositoryIndexResponse:
    analysis = (
        db.query(ProjectAnalysis).filter(ProjectAnalysis.id == analysis_id).first()
    )
    if not analysis:
        raise AnalysisNotFoundError("Project analysis not found")

    existing = (
        db.query(RepositoryIndex)
        .filter(RepositoryIndex.analysis_id == analysis_id)
        .first()
    )
    if (
        not force
        and existing is not None
        and existing.status in {"ready", "empty"}
        and existing.index_version == INDEX_VERSION
        and existing.chunking_version == CHUNKING_VERSION
        and existing.source_commit == analysis.source_commit
    ):
        return to_repository_index_response(existing, db=db)

    try:
        resolved_root = resolve_index_root(analysis.project_path, config)
    except ValueError as exc:
        _record_failed_index(db, analysis, existing, str(exc))
        raise

    build_result = build_repository_chunks(resolved_root, config)
    status = "ready" if build_result.chunks else "empty"
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    try:
        ensure_fts_table(db.connection())
        if existing is None:
            record = RepositoryIndex(
                analysis_id=analysis.id,
                source_type=analysis.source_type,
                source_commit=analysis.source_commit,
                status=status,
                indexed_files_count=build_result.indexed_files_count,
                skipped_files_count=build_result.skipped_files_count,
                total_chunks=len(build_result.chunks),
                index_version=INDEX_VERSION,
                chunking_version=CHUNKING_VERSION,
                truncated=build_result.truncated,
                error_message=None,
                created_at=now,
                updated_at=now,
            )
            db.add(record)
            db.flush()
        else:
            delete_fts_for_index(db, existing.id)
            delete_symbols_for_index(db, existing.id)
            delete_architecture_for_index(db, existing.id)
            db.query(RepositoryChunkEmbedding).filter(
                RepositoryChunkEmbedding.index_id == existing.id
            ).delete(synchronize_session=False)
            db.query(RepositoryChunk).filter(
                RepositoryChunk.index_id == existing.id
            ).delete(synchronize_session=False)
            existing.source_type = analysis.source_type
            existing.source_commit = analysis.source_commit
            existing.status = status
            existing.indexed_files_count = build_result.indexed_files_count
            existing.skipped_files_count = build_result.skipped_files_count
            existing.total_chunks = len(build_result.chunks)
            existing.index_version = INDEX_VERSION
            existing.chunking_version = CHUNKING_VERSION
            existing.truncated = build_result.truncated
            existing.error_message = None
            existing.updated_at = now
            record = existing

        chunk_records = [
            RepositoryChunk(
                index_id=record.id,
                file_path=chunk.file_path,
                language=chunk.language,
                chunk_index=chunk.chunk_index,
                start_line=chunk.start_line,
                end_line=chunk.end_line,
                content=chunk.content,
                content_hash=chunk.content_hash,
            )
            for chunk in build_result.chunks
        ]
        db.add_all(chunk_records)
        db.flush()
        insert_fts_chunks(db, analysis.id, record.id, chunk_records)
        build_architecture_for_index(db, record)
        build_symbols_for_index(db, record)
        db.commit()
        db.refresh(record)
    except Exception:
        db.rollback()
        _record_failed_index(db, analysis, existing, "Repository indexing failed")
        raise

    return to_repository_index_response(record, db=db)


class EmbeddingUnavailableError(RuntimeError):
    """Raised when semantic embedding generation is disabled or unconfigured."""


def index_repository_embeddings(
    db: Session,
    analysis_id: int,
    provider: EmbeddingProvider | None = None,
    force: bool = False,
) -> RepositoryIndexResponse:
    """Generate and persist optional float32 embeddings for a ready repository index.

    Never modifies or rolls back the authoritative FTS5 lexical index if the
    embedding provider fails.
    """
    analysis = (
        db.query(ProjectAnalysis).filter(ProjectAnalysis.id == analysis_id).first()
    )
    if not analysis:
        raise AnalysisNotFoundError("Project analysis not found")

    record = (
        db.query(RepositoryIndex)
        .filter(RepositoryIndex.analysis_id == analysis_id)
        .first()
    )
    if not record:
        raise ChunkNotFoundError("Repository index not found")
    if record.status != "ready":
        raise ChunkIndexNotReadyError(
            "Repository index must be ready before generating embeddings"
        )

    resolved_provider = provider if provider is not None else get_configured_embedding_provider()
    if resolved_provider is None:
        raise EmbeddingUnavailableError(
            "Semantic embedding provider is not configured. Set CODEFORGE_EMBEDDING_PROVIDER=openrouter to opt in."
        )

    chunks = (
        db.query(RepositoryChunk)
        .filter(RepositoryChunk.index_id == record.id)
        .order_by(RepositoryChunk.id.asc())
        .all()
    )
    if not chunks:
        return to_repository_index_response(record, db=db, provider=resolved_provider)

    if force:
        db.query(RepositoryChunkEmbedding).filter(
            RepositoryChunkEmbedding.index_id == record.id,
            RepositoryChunkEmbedding.provider == resolved_provider.name,
            RepositoryChunkEmbedding.model == resolved_provider.model,
        ).delete(synchronize_session=False)
        db.commit()
        existing_chunk_ids: set[int] = set()
    else:
        existing_chunk_ids = {
            row[0]
            for row in db.query(RepositoryChunkEmbedding.chunk_id)
            .filter(
                RepositoryChunkEmbedding.index_id == record.id,
                RepositoryChunkEmbedding.provider == resolved_provider.name,
                RepositoryChunkEmbedding.model == resolved_provider.model,
            )
            .all()
        }

    missing_chunks = [c for c in chunks if c.id not in existing_chunk_ids]
    if missing_chunks:
        texts = [
            format_chunk_for_embedding(c.file_path, c.language, c.content)
            for c in missing_chunks
        ]
        try:
            vectors = resolved_provider.embed_texts(texts)
        except EmbeddingProviderError:
            db.rollback()
            raise
        if len(vectors) != len(missing_chunks):
            db.rollback()
            raise EmbeddingProviderError(
                "Embedding provider returned a mismatched vector count"
            )

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        records = [
            RepositoryChunkEmbedding(
                index_id=record.id,
                chunk_id=chunk.id,
                provider=resolved_provider.name,
                model=resolved_provider.model,
                dimensions=len(vec),
                embedding_blob=pack_vector(vec),
                created_at=now,
            )
            for chunk, vec in zip(missing_chunks, vectors)
        ]
        db.add_all(records)
        db.commit()
        db.refresh(record)

    return to_repository_index_response(record, db=db, provider=resolved_provider)


MAX_CHUNK_PREVIEW_CHARS = 12_000


class ChunkNotFoundError(LookupError):
    """Raised when a chunk does not exist for the requested analysis."""


class ChunkIndexNotReadyError(RuntimeError):
    """Raised when requesting a chunk from an index that is not ready."""


def _is_safe_relative_chunk_path(file_path: str) -> bool:
    if not file_path or file_path.startswith(("/", "\\")):
        return False
    if len(file_path) >= 2 and file_path[1] == ":" and file_path[0].isalpha():
        return False
    parts = file_path.replace("\\", "/").split("/")
    return ".." not in parts


def get_repository_index(
    db: Session,
    analysis_id: int,
) -> RepositoryIndexResponse | None:
    record = (
        db.query(RepositoryIndex)
        .filter(RepositoryIndex.analysis_id == analysis_id)
        .first()
    )
    if not record:
        return None
    return to_repository_index_response(record, db=db)


def get_repository_chunk(
    db: Session,
    analysis_id: int,
    chunk_id: int,
    max_chars: int = MAX_CHUNK_PREVIEW_CHARS,
) -> RepositoryChunkDetailResponse:
    """Return a bounded, read-only indexed source chunk scoped to analysis_id.

    Never reads from the filesystem. Uses an authoritative join between
    RepositoryChunk and RepositoryIndex so chunks from another analysis cannot
    be leaked.
    """
    if analysis_id < 1 or chunk_id < 1:
        raise ValueError("Invalid analysis or chunk identifier")

    analysis = (
        db.query(ProjectAnalysis)
        .filter(ProjectAnalysis.id == analysis_id)
        .first()
    )
    if not analysis:
        raise AnalysisNotFoundError("Project analysis not found")

    index = (
        db.query(RepositoryIndex)
        .filter(RepositoryIndex.analysis_id == analysis_id)
        .first()
    )
    if not index:
        raise ChunkNotFoundError("Repository index not found")

    if index.status != "ready":
        raise ChunkIndexNotReadyError(
            "Repository index is not ready for chunk inspection"
        )

    chunk = (
        db.query(RepositoryChunk)
        .join(RepositoryIndex, RepositoryChunk.index_id == RepositoryIndex.id)
        .filter(
            RepositoryChunk.id == chunk_id,
            RepositoryIndex.analysis_id == analysis_id,
        )
        .first()
    )
    if not chunk or not _is_safe_relative_chunk_path(chunk.file_path):
        raise ChunkNotFoundError("Repository source chunk not found")

    raw_content = chunk.content or ""
    truncated = len(raw_content) > max_chars
    bounded_content = raw_content[:max_chars] if truncated else raw_content

    return RepositoryChunkDetailResponse(
        chunk_id=chunk.id,
        analysis_id=analysis_id,
        index_id=index.id,
        file_path=chunk.file_path,
        language=chunk.language,
        chunk_index=chunk.chunk_index,
        start_line=chunk.start_line,
        end_line=chunk.end_line,
        content=bounded_content,
        truncated=truncated,
    )
