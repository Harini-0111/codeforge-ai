from datetime import datetime, timezone

from pydantic import BaseModel, Field
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from database import Base

ARCHITECTURE_VERSION = "v1"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class RepositoryFileNode(Base):
    """Deterministic file-level architecture metadata derived from an index.

    Stores extracted symbols, imports, roles, and dependency degrees without
    duplicating raw source code.
    """

    __tablename__ = "repository_file_nodes"
    __table_args__ = (
        UniqueConstraint(
            "index_id",
            "file_path",
            name="uq_repository_file_node_path",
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
    file_role = Column(String(48), nullable=False, default="source")
    parser_mode = Column(String(32), nullable=False, default="metadata_only")
    parser_status = Column(String(32), nullable=False, default="ok")
    is_entry_point = Column(Boolean, nullable=False, default=False)
    line_count = Column(Integer, nullable=False, default=0)
    definition_count = Column(Integer, nullable=False, default=0)
    incoming_count = Column(Integer, nullable=False, default=0)
    outgoing_count = Column(Integer, nullable=False, default=0)
    symbols_json = Column(Text, nullable=False, default="{}")
    imports_json = Column(Text, nullable=False, default="[]")
    warnings_json = Column(Text, nullable=False, default="[]")
    first_chunk_id = Column(Integer, nullable=True)
    architecture_version = Column(String(32), nullable=False, default=ARCHITECTURE_VERSION)
    created_at = Column(DateTime, default=_utc_now, nullable=False)

    index = relationship("RepositoryIndex", back_populates="file_nodes")
    outgoing_edges = relationship(
        "RepositoryDependencyEdge",
        foreign_keys="RepositoryDependencyEdge.source_file_id",
        back_populates="source_file",
        cascade="all, delete-orphan",
    )
    incoming_edges = relationship(
        "RepositoryDependencyEdge",
        foreign_keys="RepositoryDependencyEdge.target_file_id",
        back_populates="target_file",
        cascade="all, delete-orphan",
    )
    symbols = relationship(
        "RepositorySymbol",
        back_populates="file_node",
        cascade="all, delete-orphan",
    )


class RepositoryDependencyEdge(Base):
    """Directed internal dependency edge (source imports target)."""

    __tablename__ = "repository_dependency_edges"
    __table_args__ = (
        UniqueConstraint(
            "index_id",
            "source_file_id",
            "target_file_id",
            name="uq_repository_dep_edge",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    index_id = Column(
        Integer,
        ForeignKey("repository_indexes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_file_id = Column(
        Integer,
        ForeignKey("repository_file_nodes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    target_file_id = Column(
        Integer,
        ForeignKey("repository_file_nodes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    import_raw = Column(String(512), nullable=False)
    import_kind = Column(String(32), nullable=False, default="static")

    index = relationship("RepositoryIndex", back_populates="dependency_edges")
    source_file = relationship(
        "RepositoryFileNode",
        foreign_keys=[source_file_id],
        back_populates="outgoing_edges",
    )
    target_file = relationship(
        "RepositoryFileNode",
        foreign_keys=[target_file_id],
        back_populates="incoming_edges",
    )


class SymbolEntry(BaseModel):
    name: str
    line: int
    kind: str
    is_async: bool = False
    bases: list[str] = Field(default_factory=list)
    methods: list[str] = Field(default_factory=list)


class ImportEntry(BaseModel):
    raw: str
    resolved_path: str | None = None
    kind: str
    is_relative: bool = False
    uncertain: bool = False
    line: int | None = None


class DependencyRef(BaseModel):
    file_id: int
    file_path: str
    language: str
    file_role: str
    import_raw: str | None = None


class ArchitectureFileSummary(BaseModel):
    file_id: int
    file_path: str
    language: str
    file_role: str
    parser_mode: str
    parser_status: str
    is_entry_point: bool
    line_count: int
    definition_count: int
    incoming_count: int
    outgoing_count: int
    first_chunk_id: int | None = None


class ImportantModuleItem(BaseModel):
    file_id: int
    file_path: str
    language: str
    file_role: str
    incoming_count: int
    outgoing_count: int
    definition_count: int
    is_entry_point: bool
    reasons: list[str]


class ArchitectureOverviewResponse(BaseModel):
    analysis_id: int
    index_id: int
    project_name: str
    architecture_version: str
    index_truncated: bool
    total_files: int
    total_dependencies: int
    total_unresolved_imports: int
    total_definitions: int
    languages: dict[str, int]
    roles: dict[str, int]
    important_directories: list[dict[str, object]]
    framework_indicators: list[dict[str, object]]
    entry_points: list[ArchitectureFileSummary]
    important_modules: list[ImportantModuleItem]
    files: list[ArchitectureFileSummary]
    parser_warnings_count: int


class ArchitectureFileDetailResponse(BaseModel):
    analysis_id: int
    file_id: int
    file_path: str
    language: str
    file_role: str
    parser_mode: str
    parser_status: str
    is_entry_point: bool
    line_count: int
    definition_count: int
    incoming_count: int
    outgoing_count: int
    first_chunk_id: int | None = None
    classes: list[SymbolEntry]
    functions: list[SymbolEntry]
    module_definitions: list[SymbolEntry]
    imports: list[ImportEntry]
    resolved_dependencies: list[DependencyRef]
    imported_by: list[DependencyRef]
    unresolved_imports: list[ImportEntry]
    warnings: list[str]


class DependencyGraphNode(BaseModel):
    id: int
    file_path: str
    label: str
    directory: str
    language: str
    file_role: str
    is_entry_point: bool
    incoming_count: int
    outgoing_count: int
    definition_count: int


class DependencyGraphEdge(BaseModel):
    id: int
    source: int
    target: int
    import_raw: str
    import_kind: str


class ArchitectureDependenciesResponse(BaseModel):
    analysis_id: int
    total_nodes: int
    total_edges: int
    nodes: list[DependencyGraphNode]
    edges: list[DependencyGraphEdge]
    truncated: bool = False


class ArchitectureExplainResponse(BaseModel):
    analysis_id: int
    explanation: str
    referenced_files: list[str]
    model_used: str | None = None


class ImpactEdgeRef(BaseModel):
    source: int
    target: int
    import_raw: str


class ImpactFileRef(BaseModel):
    file_id: int
    file_path: str
    language: str
    file_role: str
    distance: int
    classification: str  # "selected" | "direct" | "indirect"
    is_test: bool = False
    first_chunk_id: int | None = None
    path: list[str] = Field(default_factory=list)
    reason: str


class ImpactTestItem(BaseModel):
    file_id: int
    file_path: str
    language: str
    match_type: str  # "dependency_connected" | "naming_candidate"
    distance: int | None = None
    path: list[str] = Field(default_factory=list)
    reason: str


class ImpactPathItem(BaseModel):
    target_file_id: int
    target_file_path: str
    distance: int
    classification: str
    node_ids: list[int]
    node_paths: list[str]


class ImpactSummary(BaseModel):
    direct_dependents_count: int
    indirect_dependents_count: int
    total_dependents_count: int
    dependency_connected_tests_count: int
    naming_candidate_tests_count: int
    max_observed_depth: int
    cycles_encountered: int
    has_more_beyond_depth: bool
    graph_total_files: int
    graph_total_edges: int


class ImpactCoverage(BaseModel):
    python_ast_files: int
    js_conservative_files: int
    metadata_only_files: int
    partial_or_error_files: int
    total_unresolved_imports: int
    index_truncated: bool


class ImpactAnalysisResponse(BaseModel):
    analysis_id: int
    selected_file: ImpactFileRef
    requested_depth: int
    direct_dependents: list[ImpactFileRef]
    indirect_dependents: list[ImpactFileRef]
    related_tests: list[ImpactTestItem]
    dependency_paths: list[ImpactPathItem]
    impact_edges: list[ImpactEdgeRef]
    summary: ImpactSummary
    coverage: ImpactCoverage
    warnings: list[str]
    truncated: bool = False


class FileSourceWindowResponse(BaseModel):
    analysis_id: int
    file_id: int
    file_path: str
    language: str
    start_line: int
    end_line: int
    highlight_line: int | None = None
    total_lines: int
    content: str
    truncated: bool = False
