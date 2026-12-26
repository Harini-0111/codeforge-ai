from pydantic import BaseModel, Field


class RepositoryQARequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=500)
    limit: int = Field(default=8, ge=1, le=25)
    max_context_chars: int = Field(default=14000, ge=200, le=50000)
    max_chunks_per_file: int = Field(default=3, ge=1, le=10)


class RepositoryQASource(BaseModel):
    source_id: str
    chunk_id: int
    file_path: str
    start_line: int
    end_line: int
    cited_inline: bool = True


class RepositoryQAResponse(BaseModel):
    analysis_id: int
    question: str
    answer: str
    sources: list[RepositoryQASource]
    insufficient_evidence: bool
    index_truncated: bool
    retrieval_truncated: bool
    retrieval_method: str = "fts5_bm25"
    retrieval_fallback_reason: str | None = None
