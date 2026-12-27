from datetime import datetime, timezone

from pydantic import BaseModel, Field
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from database import Base

SYMBOL_INDEX_VERSION = "v1"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class RepositorySymbolIndex(Base):
    """Explicit lifecycle record for a repository's symbol index.

    Distinguishes 'not yet built' from 'built cleanly with zero symbols',
    tracks version mismatches, and records safe failure states without
    relying on the presence of symbol rows.
    """

    __tablename__ = "repository_symbol_indexes"

    id = Column(Integer, primary_key=True, index=True)
    analysis_id = Column(
        Integer,
        ForeignKey("project_analyses.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    index_id = Column(
        Integer,
        ForeignKey("repository_indexes.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    symbol_index_version = Column(String(32), nullable=False, default=SYMBOL_INDEX_VERSION)
    status = Column(String(32), nullable=False, default="ready")  # ready | empty | failed
    total_symbols = Column(Integer, nullable=False, default=0)
    indexed_files = Column(Integer, nullable=False, default=0)
    error_message = Column(String(512), nullable=True)
    updated_at = Column(DateTime, default=_utc_now, onupdate=_utc_now, nullable=False)

    index = relationship("RepositoryIndex", back_populates="symbol_index")


class RepositorySymbol(Base):
    """Extracted symbol definition scoped to a repository analysis and file node.

    Stores only structural symbol metadata (never raw source files or secrets).
    """

    __tablename__ = "repository_symbols"
    __table_args__ = (
        UniqueConstraint(
            "analysis_id",
            "file_id",
            "qualified_name",
            "kind",
            "start_line",
            name="uq_repository_symbol_identity",
        ),
        Index("ix_repo_symbols_analysis_name", "analysis_id", "name_lower"),
        Index("ix_repo_symbols_analysis_lang_kind", "analysis_id", "language", "kind"),
    )

    id = Column(Integer, primary_key=True, index=True)
    analysis_id = Column(
        Integer,
        ForeignKey("project_analyses.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    index_id = Column(
        Integer,
        ForeignKey("repository_indexes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    file_id = Column(
        Integer,
        ForeignKey("repository_file_nodes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    file_path = Column(String(1024), nullable=False)
    name = Column(String(255), nullable=False, index=True)
    name_lower = Column(String(255), nullable=False, index=True)
    kind = Column(String(48), nullable=False)  # function, async_function, class, method, async_method, arrow_function
    language = Column(String(64), nullable=False)
    start_line = Column(Integer, nullable=False)
    end_line = Column(Integer, nullable=True)
    parent_name = Column(String(255), nullable=True)
    qualified_name = Column(String(512), nullable=False)
    is_exported = Column(Boolean, nullable=True)
    confidence = Column(String(32), nullable=False, default="high")  # high | conservative
    parser_mode = Column(String(32), nullable=False, default="python_ast")
    parser_status = Column(String(32), nullable=False, default="ok")
    symbol_index_version = Column(String(32), nullable=False, default=SYMBOL_INDEX_VERSION)
    created_at = Column(DateTime, default=_utc_now, nullable=False)

    index = relationship("RepositoryIndex", back_populates="symbols")
    file_node = relationship("RepositoryFileNode", back_populates="symbols")


class SymbolIndexStatusResponse(BaseModel):
    analysis_id: int
    index_id: int
    symbol_index_version: str
    status: str  # ready | empty | not_built
    total_symbols: int
    indexed_files: int
    by_language: dict[str, int]
    by_kind: dict[str, int]
    by_confidence: dict[str, int]
    limitations: list[str] = Field(default_factory=list)


class SymbolSearchItem(BaseModel):
    symbol_id: int
    analysis_id: int
    file_id: int
    file_path: str
    name: str
    kind: str
    language: str
    start_line: int
    end_line: int | None = None
    parent_name: str | None = None
    qualified_name: str
    is_exported: bool | None = None
    confidence: str
    parser_mode: str
    parser_status: str
    match_type: str  # exact | exact_ci | prefix | partial


class SymbolSearchResponse(BaseModel):
    analysis_id: int
    query: str
    total_matches: int
    returned_count: int
    limit: int
    language_filter: str | None = None
    kind_filter: str | None = None
    results: list[SymbolSearchItem]
    warnings: list[str] = Field(default_factory=list)


class SymbolReferenceItem(BaseModel):
    classification: str  # definition | exact_syntactic_reference | possible_attribute_reference | unresolved
    file_id: int | None = None
    file_path: str
    line: int
    column: int | None = None
    context: str | None = None
    reason: str


class SymbolReferencesResponse(BaseModel):
    analysis_id: int
    symbol: SymbolSearchItem
    support_status: str  # supported | partial | unsupported
    total_references: int
    counts_by_classification: dict[str, int]
    references: list[SymbolReferenceItem]
    truncated: bool = False
    warnings: list[str] = Field(default_factory=list)
