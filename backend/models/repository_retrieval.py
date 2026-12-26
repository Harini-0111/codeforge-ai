from pydantic import BaseModel, Field


class RepositoryRetrievalRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    limit: int = Field(default=8, ge=1, le=25)
    max_context_chars: int = Field(default=14000, ge=200, le=50000)
    max_chunks_per_file: int = Field(default=3, ge=1, le=10)


class RetrievedChunk(BaseModel):
    chunk_id: int
    file_path: str
    language: str
    chunk_index: int
    start_line: int
    end_line: int
    score: float
    content: str
    match_signals: dict[str, float] | None = None


class RepositoryRetrievalResponse(BaseModel):
    analysis_id: int
    query: str
    retrieval_method: str
    index_status: str
    index_truncated: bool
    results: list[RetrievedChunk]
    total_results: int
    context_chars: int
    truncated: bool
    fallback_reason: str | None = None
