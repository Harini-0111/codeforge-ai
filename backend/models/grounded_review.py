from typing import Any, Literal

from pydantic import BaseModel, Field

from models.review_context import ReviewContextSummary

SeverityLevel = Literal["critical", "high", "medium", "low", "info"]
ConfidenceLevel = Literal["high", "medium", "low"]
GroundingStatus = Literal[
    "submitted_code_only",
    "repository_cited",
    "partially_validated",
    "invalid_evidence",
]


class GroundedReviewRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=100000)
    language: str | None = Field(default=None, max_length=64)
    file_path: str | None = Field(default=None, max_length=1024)
    query: str | None = Field(default=None, max_length=500)
    max_evidence_items: int = Field(default=16, ge=1, le=40)
    max_context_chars: int = Field(default=16000, ge=500, le=40000)
    allow_semantic: bool = Field(default=False)


class SubmittedLocation(BaseModel):
    file_path: str | None = None
    start_line: int = Field(..., ge=1)
    end_line: int = Field(..., ge=1)


class GroundedFinding(BaseModel):
    finding_id: str
    title: str
    severity: SeverityLevel
    category: str
    explanation: str
    suggested_fix: str | None = None
    submitted_location: SubmittedLocation | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    invalid_evidence_ids: list[str] = Field(default_factory=list)
    confidence: ConfidenceLevel
    grounding_status: GroundingStatus
    validation_warnings: list[str] = Field(default_factory=list)


class ProviderMetadata(BaseModel):
    provider: str = "openrouter"
    model: str
    timeout_seconds: float
    max_tokens: int


class ValidationSummary(BaseModel):
    raw_findings_count: int = 0
    validated_findings_count: int = 0
    dropped_findings_count: int = 0
    deduplicated_findings_count: int = 0
    total_valid_citations: int = 0
    total_invalid_citations: int = 0
    counts_by_grounding_status: dict[str, int] = Field(default_factory=dict)
    findings_truncated: bool = False


class GroundedReviewResponse(BaseModel):
    analysis_id: int | None = None
    status: str  # completed | completed_with_warnings | submitted_only
    review_summary: str
    findings: list[GroundedFinding] = Field(default_factory=list)
    evidence_summary: ReviewContextSummary
    warnings: list[str] = Field(default_factory=list)
    provider: ProviderMetadata
    validation: ValidationSummary
