from datetime import datetime, timezone

from pydantic import BaseModel
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from database import Base


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class RepositoryIndex(Base):
    __tablename__ = "repository_indexes"

    id = Column(Integer, primary_key=True, index=True)
    analysis_id = Column(
        Integer,
        ForeignKey("project_analyses.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    source_type = Column(String(50), nullable=True)
    source_commit = Column(String(64), nullable=True)
    status = Column(String(32), nullable=False, default="pending")
    indexed_files_count = Column(Integer, nullable=False, default=0)
    skipped_files_count = Column(Integer, nullable=False, default=0)
    total_chunks = Column(Integer, nullable=False, default=0)
    index_version = Column(String(32), nullable=False)
    chunking_version = Column(String(32), nullable=False)
    truncated = Column(Boolean, nullable=False, default=False)
    error_message = Column(String(512), nullable=True)
    created_at = Column(DateTime, default=_utc_now, nullable=False)
    updated_at = Column(
        DateTime,
        default=_utc_now,
        onupdate=_utc_now,
        nullable=False,
    )

    chunks = relationship(
        "RepositoryChunk",
        back_populates="index",
        cascade="all, delete-orphan",
    )
    embeddings = relationship(
        "RepositoryChunkEmbedding",
        back_populates="index",
        cascade="all, delete-orphan",
    )
    file_nodes = relationship(
        "RepositoryFileNode",
        back_populates="index",
        cascade="all, delete-orphan",
    )
    dependency_edges = relationship(
        "RepositoryDependencyEdge",
        back_populates="index",
        cascade="all, delete-orphan",
    )
    symbols = relationship(
        "RepositorySymbol",
        back_populates="index",
        cascade="all, delete-orphan",
    )
    symbol_index = relationship(
        "RepositorySymbolIndex",
        back_populates="index",
        uselist=False,
        cascade="all, delete-orphan",
    )


class RepositoryChunk(Base):
    __tablename__ = "repository_chunks"
    __table_args__ = (
        UniqueConstraint(
            "index_id",
            "file_path",
            "chunk_index",
            name="uq_repository_chunk_identity",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    index_id = Column(
        Integer,
        ForeignKey("repository_indexes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    file_path = Column(String(1024), nullable=False, index=True)
    language = Column(String(64), nullable=False)
    chunk_index = Column(Integer, nullable=False)
    start_line = Column(Integer, nullable=False)
    end_line = Column(Integer, nullable=False)
    content = Column(Text, nullable=False)
    content_hash = Column(String(64), nullable=False, index=True)

    index = relationship("RepositoryIndex", back_populates="chunks")
    embeddings = relationship(
        "RepositoryChunkEmbedding",
        back_populates="chunk",
        cascade="all, delete-orphan",
    )


class RepositoryChunkEmbedding(Base):
    """Optional packed float32 embedding vector for a repository chunk.

    Stored directly in SQLite as a compact little-endian BLOB so hybrid
    retrieval needs no external vector database server.
    """

    __tablename__ = "repository_chunk_embeddings"
    __table_args__ = (
        UniqueConstraint(
            "chunk_id",
            "provider",
            "model",
            name="uq_chunk_embedding_identity",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    index_id = Column(
        Integer,
        ForeignKey("repository_indexes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    chunk_id = Column(
        Integer,
        ForeignKey("repository_chunks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    provider = Column(String(64), nullable=False, index=True)
    model = Column(String(128), nullable=False, index=True)
    dimensions = Column(Integer, nullable=False)
    embedding_blob = Column(LargeBinary, nullable=False)
    created_at = Column(DateTime, default=_utc_now, nullable=False)

    index = relationship("RepositoryIndex", back_populates="embeddings")
    chunk = relationship("RepositoryChunk", back_populates="embeddings")


class RepositoryIndexResponse(BaseModel):
    id: int
    analysis_id: int
    source_type: str | None = None
    source_commit: str | None = None
    status: str
    indexed_files_count: int
    skipped_files_count: int
    total_chunks: int
    index_version: str
    chunking_version: str
    truncated: bool
    error_message: str | None = None
    semantic_status: str = "disabled"
    embedded_chunks_count: int = 0
    embedding_provider: str | None = None
    embedding_model: str | None = None
    created_at: datetime
    updated_at: datetime


class RepositoryChunkDetailResponse(BaseModel):
    chunk_id: int
    analysis_id: int
    index_id: int
    file_path: str
    language: str
    chunk_index: int
    start_line: int
    end_line: int
    content: str
    truncated: bool = False
