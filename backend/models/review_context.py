from typing import Any

from pydantic import BaseModel, Field


class ReviewContextRequest(BaseModel):
    code: str = Field(default="", max_length=100000)
    language: str | None = Field(default=None, max_length=64)
    file_path: str | None = Field(default=None, max_length=1024)
    query: str | None = Field(default=None, max_length=500)
    max_evidence_items: int = Field(default=16, ge=1, le=40)
    max_context_chars: int = Field(default=16000, ge=500, le=40000)
    allow_semantic: bool = Field(default=False)


class EvidenceItem(BaseModel):
    id: str
    kind: str  # submitted_code | source_chunk | symbol_definition | dependency | dependent | candidate_test
    source: str  # submitted_code | repository
    file_path: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    content: str
    relevance_score: float | None = None
    retrieval_reason: str
    confidence: str  # submitted | high | conservative | supported | heuristic
    metadata: dict[str, Any] = Field(default_factory=dict)


class ReviewContextSummary(BaseModel):
    repository_indexed: bool
    symbols_available: bool
    architecture_available: bool
    submitted_file_resolved: bool = False
    resolved_file_id: int | None = None
    path_resolution_status: str = "not_provided"  # not_provided | resolved | not_found | unsupported | invalid
    retrieval_mode: str  # none | lexical | hybrid_fts5_rrf | unavailable
    evidence_count: int
    counts_by_kind: dict[str, int] = Field(default_factory=dict)
    context_chars: int
    max_context_chars: int
    truncated: bool = False
    truncation_reasons: list[str] = Field(default_factory=list)
    fallback_reason: str | None = None
    semantic_calls_made: int = 0


class ReviewContextResponse(BaseModel):
    analysis_id: int | None = None
    status: str  # ready | partial | submitted_only | empty
    submitted_file: str | None = None
    evidence: list[EvidenceItem] = Field(default_factory=list)
    context_summary: ReviewContextSummary
    warnings: list[str] = Field(default_factory=list)
