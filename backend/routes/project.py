from fastapi import APIRouter, Depends, File, HTTPException, Path, Query, UploadFile
from sqlalchemy.orm import Session

from database import get_db
from models.project import (
    ProjectAnalysisResponse,
    ProjectAnalysisSummary,
    GitHubProjectRequest,
    ProjectScanRequest,
    ProjectScanResponse,
)
from services.project_analysis_service import get_project_analysis, get_project_analyses
from models.repository_index import (
    RepositoryChunkDetailResponse,
    RepositoryIndexResponse,
)
from models.repository_qa import (
    RepositoryQARequest,
    RepositoryQAResponse,
)
from models.repository_retrieval import (
    RepositoryRetrievalRequest,
    RepositoryRetrievalResponse,
)
from services.repository_qa_service import (
    LLMMalformedResponseError,
    LLMProviderError,
    LLMTimeoutError,
    LLMUnavailableError,
    answer_repository_question,
)
from services.repository_retrieval_service import (
    RepositoryIndexNotFoundError,
    RepositoryIndexNotReadyError,
    RetrievalAnalysisNotFoundError,
    RetrievalConfig,
    retrieve_repository_context,
)
from services.project_pipeline_service import analyze_project
from models.repository_architecture import (
    ArchitectureDependenciesResponse,
    ArchitectureExplainResponse,
    ArchitectureFileDetailResponse,
    ArchitectureOverviewResponse,
    FileSourceWindowResponse,
    ImpactAnalysisResponse,
)
from models.repository_symbol import (
    SymbolIndexStatusResponse,
    SymbolReferencesResponse,
    SymbolSearchResponse,
)
from services.repository_architecture_service import (
    ArchitectureAnalysisNotFoundError,
    ArchitectureFileNotFoundError,
    ArchitectureIndexNotFoundError,
    ArchitectureLLMProviderError,
    ArchitectureLLMTimeoutError,
    ArchitectureLLMUnavailableError,
    explain_repository_architecture,
    get_architecture_dependencies,
    get_architecture_file_detail,
    get_architecture_overview,
    get_file_source_window,
)
from services.repository_impact_service import (
    DEFAULT_IMPACT_DEPTH,
    MAX_IMPACT_DEPTH,
    MIN_IMPACT_DEPTH,
    analyze_file_impact,
)
from models.grounded_review import GroundedReviewRequest, GroundedReviewResponse
from models.review_context import ReviewContextRequest, ReviewContextResponse
from services.grounded_review_service import (
    GroundedReviewAnalysisNotFoundError,
    GroundedReviewMalformedResponseError,
    GroundedReviewProviderError,
    GroundedReviewTimeoutError,
    GroundedReviewUnavailableError,
    run_grounded_review,
)
from services.review_context_service import (
    ReviewContextAnalysisNotFoundError,
    build_review_context,
)
from services.repository_symbol_service import (
    DEFAULT_SEARCH_LIMIT,
    MAX_SEARCH_LIMIT,
    SymbolNotFoundError,
    find_symbol_references,
    get_symbol_index_status,
    rebuild_symbols_for_analysis,
    search_symbols,
)
from services.embedding_service import EmbeddingProviderError
from services.repository_index_service import (
    AnalysisNotFoundError,
    ChunkIndexNotReadyError,
    ChunkNotFoundError,
    EmbeddingUnavailableError,
    get_repository_chunk,
    get_repository_index,
    index_repository_analysis,
    index_repository_embeddings,
)
from services.source_adapter_service import (
    prepare_github_source,
    prepare_local_source,
    prepare_zip_source,
)

router = APIRouter()


@router.post("/api/projects/scan", response_model=ProjectScanResponse)
def scan_project_folder(
    request: ProjectScanRequest,
    db: Session = Depends(get_db),
) -> ProjectScanResponse:
    """Scan a local project folder and return a project map + review."""
    try:
        source = prepare_local_source(request.root_path)
        return analyze_project(db, source)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/projects", response_model=list[ProjectAnalysisSummary])
def list_project_analyses(
    db: Session = Depends(get_db),
) -> list[ProjectAnalysisSummary]:
    """Return recent project analyses."""
    return get_project_analyses(db, limit=10)


@router.get("/api/projects/{analysis_id}", response_model=ProjectAnalysisResponse)
def fetch_project_analysis(
    analysis_id: int,
    db: Session = Depends(get_db),
) -> ProjectAnalysisResponse:
    """Return a saved project analysis by ID."""
    analysis = get_project_analysis(db, analysis_id)
    if not analysis:
        raise HTTPException(status_code=404, detail="Project analysis not found")
    return analysis


@router.post("/api/projects/upload", response_model=ProjectScanResponse)
def upload_project_zip(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> ProjectScanResponse:
    """Upload a zip file, extract safely, and run project analysis."""
    try:
        source = prepare_zip_source(file)
        return analyze_project(db, source)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/projects/github", response_model=ProjectScanResponse)
def analyze_github_repository(
    request: GitHubProjectRequest,
    db: Session = Depends(get_db),
) -> ProjectScanResponse:
    """Download and analyze a public GitHub repository."""
    try:
        source = prepare_github_source(request.repository_url, request.ref)
        return analyze_project(db, source)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post(
    "/api/projects/{analysis_id}/index",
    response_model=RepositoryIndexResponse,
)
def build_project_index(
    analysis_id: int,
    force: bool = False,
    db: Session = Depends(get_db),
) -> RepositoryIndexResponse:
    """Create or explicitly refresh a repository index for a saved analysis."""
    try:
        return index_repository_analysis(db, analysis_id, force=force)
    except AnalysisNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get(
    "/api/projects/{analysis_id}/index",
    response_model=RepositoryIndexResponse,
)
def fetch_project_index(
    analysis_id: int,
    db: Session = Depends(get_db),
) -> RepositoryIndexResponse:
    """Return repository index status and statistics for a saved analysis."""
    if not get_project_analysis(db, analysis_id):
        raise HTTPException(status_code=404, detail="Project analysis not found")
    index = get_repository_index(db, analysis_id)
    if not index:
        raise HTTPException(status_code=404, detail="Repository index not found")
    return index


@router.get(
    "/api/projects/{analysis_id}/chunks/{chunk_id}",
    response_model=RepositoryChunkDetailResponse,
)
def fetch_project_chunk(
    analysis_id: int = Path(..., ge=1),
    chunk_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
) -> RepositoryChunkDetailResponse:
    """Return a bounded, read-only indexed source chunk scoped to an analysis."""
    try:
        return get_repository_chunk(db, analysis_id, chunk_id)
    except (AnalysisNotFoundError, ChunkNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ChunkIndexNotReadyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post(
    "/api/projects/{analysis_id}/index/embeddings",
    response_model=RepositoryIndexResponse,
)
def build_project_embeddings(
    analysis_id: int = Path(..., ge=1),
    force: bool = False,
    db: Session = Depends(get_db),
) -> RepositoryIndexResponse:
    """Generate optional semantic embeddings for an already-indexed repository."""
    try:
        return index_repository_embeddings(db, analysis_id, force=force)
    except (AnalysisNotFoundError, ChunkNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ChunkIndexNotReadyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except EmbeddingUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except EmbeddingProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post(
    "/api/projects/{analysis_id}/retrieve",
    response_model=RepositoryRetrievalResponse,
)
def retrieve_project_context(
    analysis_id: int,
    request: RepositoryRetrievalRequest,
    db: Session = Depends(get_db),
) -> RepositoryRetrievalResponse:
    """Retrieve ranked lexical repository context chunks for an analysis."""
    config = RetrievalConfig(
        max_results=request.limit,
        max_context_chars=request.max_context_chars,
        max_chunks_per_file=request.max_chunks_per_file,
    )
    try:
        return retrieve_repository_context(
            db=db,
            analysis_id=analysis_id,
            query=request.query,
            config=config,
        )
    except (RetrievalAnalysisNotFoundError, RepositoryIndexNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RepositoryIndexNotReadyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post(
    "/api/projects/{analysis_id}/ask",
    response_model=RepositoryQAResponse,
)
def ask_project_question(
    analysis_id: int,
    request: RepositoryQARequest,
    db: Session = Depends(get_db),
) -> RepositoryQAResponse:
    """Answer a repository-specific question strictly from retrieved evidence."""
    config = RetrievalConfig(
        max_results=request.limit,
        max_context_chars=request.max_context_chars,
        max_chunks_per_file=request.max_chunks_per_file,
    )
    try:
        return answer_repository_question(
            db=db,
            analysis_id=analysis_id,
            question=request.question,
            retrieval_config=config,
        )
    except (RetrievalAnalysisNotFoundError, RepositoryIndexNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RepositoryIndexNotReadyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LLMUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except LLMTimeoutError as exc:
        raise HTTPException(status_code=504, detail=str(exc)) from exc
    except (LLMProviderError, LLMMalformedResponseError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get(
    "/api/projects/{analysis_id}/architecture",
    response_model=ArchitectureOverviewResponse,
)
def fetch_project_architecture(
    analysis_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
) -> ArchitectureOverviewResponse:
    """Return deterministic repository architecture overview and file summaries."""
    try:
        return get_architecture_overview(db, analysis_id)
    except (ArchitectureAnalysisNotFoundError, ArchitectureIndexNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get(
    "/api/projects/{analysis_id}/architecture/files/{file_id}",
    response_model=ArchitectureFileDetailResponse,
)
def fetch_project_architecture_file(
    analysis_id: int = Path(..., ge=1),
    file_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
) -> ArchitectureFileDetailResponse:
    """Return extracted symbols, imports, and dependency neighbors for one file."""
    try:
        return get_architecture_file_detail(db, analysis_id, file_id)
    except (
        ArchitectureAnalysisNotFoundError,
        ArchitectureIndexNotFoundError,
        ArchitectureFileNotFoundError,
    ) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get(
    "/api/projects/{analysis_id}/architecture/files/{file_id}/source",
    response_model=FileSourceWindowResponse,
)
def fetch_project_architecture_file_source(
    analysis_id: int = Path(..., ge=1),
    file_id: int = Path(..., ge=1),
    line: int = Query(default=1, ge=1),
    radius: int = Query(default=12, ge=0, le=40),
    db: Session = Depends(get_db),
) -> FileSourceWindowResponse:
    """Return a bounded, read-only source line window strictly from stored chunks."""
    try:
        return get_file_source_window(db, analysis_id, file_id, line=line, radius=radius)
    except (
        ArchitectureAnalysisNotFoundError,
        ArchitectureIndexNotFoundError,
        ArchitectureFileNotFoundError,
    ) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get(
    "/api/projects/{analysis_id}/architecture/files/{file_id}/impact",
    response_model=ImpactAnalysisResponse,
)
def fetch_project_architecture_file_impact(
    analysis_id: int = Path(..., ge=1),
    file_id: int = Path(..., ge=1),
    depth: int = Query(default=DEFAULT_IMPACT_DEPTH, ge=MIN_IMPACT_DEPTH, le=MAX_IMPACT_DEPTH),
    db: Session = Depends(get_db),
) -> ImpactAnalysisResponse:
    """Analyze direct, indirect, and test impact for a repository file via reverse BFS."""
    try:
        return analyze_file_impact(db, analysis_id, file_id, depth=depth)
    except (
        ArchitectureAnalysisNotFoundError,
        ArchitectureIndexNotFoundError,
        ArchitectureFileNotFoundError,
    ) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get(
    "/api/projects/{analysis_id}/architecture/dependencies",
    response_model=ArchitectureDependenciesResponse,
)
def fetch_project_architecture_dependencies(
    analysis_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
) -> ArchitectureDependenciesResponse:
    """Return directed internal dependency graph nodes and edges."""
    try:
        return get_architecture_dependencies(db, analysis_id)
    except (ArchitectureAnalysisNotFoundError, ArchitectureIndexNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post(
    "/api/projects/{analysis_id}/architecture/explain",
    response_model=ArchitectureExplainResponse,
)
def explain_project_architecture(
    analysis_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
) -> ArchitectureExplainResponse:
    """Optionally generate a grounded AI explanation from extracted architecture facts."""
    try:
        return explain_repository_architecture(db, analysis_id)
    except (ArchitectureAnalysisNotFoundError, ArchitectureIndexNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ArchitectureLLMUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ArchitectureLLMTimeoutError as exc:
        raise HTTPException(status_code=504, detail=str(exc)) from exc
    except ArchitectureLLMProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get(
    "/api/projects/{analysis_id}/symbols/status",
    response_model=SymbolIndexStatusResponse,
)
def fetch_project_symbols_status(
    analysis_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
) -> SymbolIndexStatusResponse:
    """Return symbol index status and breakdown for a repository analysis."""
    try:
        return get_symbol_index_status(db, analysis_id)
    except (ArchitectureAnalysisNotFoundError, ArchitectureIndexNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post(
    "/api/projects/{analysis_id}/symbols/index",
    response_model=SymbolIndexStatusResponse,
)
def rebuild_project_symbols(
    analysis_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
) -> SymbolIndexStatusResponse:
    """Rebuild the symbol index strictly from stored indexed chunks."""
    try:
        return rebuild_symbols_for_analysis(db, analysis_id)
    except (ArchitectureAnalysisNotFoundError, ArchitectureIndexNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get(
    "/api/projects/{analysis_id}/symbols/search",
    response_model=SymbolSearchResponse,
)
def search_project_symbols(
    analysis_id: int = Path(..., ge=1),
    q: str = Query(..., min_length=1, max_length=255),
    language: str | None = Query(default=None, max_length=64),
    kind: str | None = Query(default=None, max_length=48),
    limit: int = Query(default=DEFAULT_SEARCH_LIMIT, ge=1, le=MAX_SEARCH_LIMIT),
    db: Session = Depends(get_db),
) -> SymbolSearchResponse:
    """Search extracted symbols scoped strictly to one repository analysis."""
    try:
        return search_symbols(
            db=db,
            analysis_id=analysis_id,
            query=q,
            language=language,
            kind=kind,
            limit=limit,
        )
    except (ArchitectureAnalysisNotFoundError, ArchitectureIndexNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get(
    "/api/projects/{analysis_id}/symbols/{symbol_id}/references",
    response_model=SymbolReferencesResponse,
)
def fetch_project_symbol_references(
    analysis_id: int = Path(..., ge=1),
    symbol_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
) -> SymbolReferencesResponse:
    """Return symbol definition and conservatively detected static references."""
    try:
        return find_symbol_references(db, analysis_id, symbol_id)
    except (
        ArchitectureAnalysisNotFoundError,
        ArchitectureIndexNotFoundError,
        SymbolNotFoundError,
    ) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post(
    "/api/projects/{analysis_id}/review-context",
    response_model=ReviewContextResponse,
)
def preview_project_review_context(
    analysis_id: int = Path(..., ge=1),
    request: ReviewContextRequest = ...,
    db: Session = Depends(get_db),
) -> ReviewContextResponse:
    """Assemble a read-only, bounded evidence package for a submitted code review."""
    try:
        return build_review_context(
            db=db,
            analysis_id=analysis_id,
            code=request.code,
            language=request.language,
            file_path=request.file_path,
            query=request.query,
            max_evidence_items=request.max_evidence_items,
            max_context_chars=request.max_context_chars,
            allow_semantic=request.allow_semantic,
        )
    except ReviewContextAnalysisNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post(
    "/api/projects/{analysis_id}/grounded-review",
    response_model=GroundedReviewResponse,
)
def review_project_code_grounded(
    analysis_id: int = Path(..., ge=1),
    request: GroundedReviewRequest = ...,
    db: Session = Depends(get_db),
) -> GroundedReviewResponse:
    """Run an evidence-grounded code review scoped to a repository analysis."""
    try:
        return run_grounded_review(
            db=db,
            analysis_id=analysis_id,
            code=request.code,
            language=request.language,
            file_path=request.file_path,
            query=request.query,
            max_evidence_items=request.max_evidence_items,
            max_context_chars=request.max_context_chars,
            allow_semantic=request.allow_semantic,
        )
    except GroundedReviewAnalysisNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GroundedReviewUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except GroundedReviewTimeoutError as exc:
        raise HTTPException(status_code=504, detail=str(exc)) from exc
    except (GroundedReviewProviderError, GroundedReviewMalformedResponseError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post(
    "/api/review/grounded",
    response_model=GroundedReviewResponse,
)
def review_code_grounded_submitted_only(
    request: GroundedReviewRequest = ...,
    db: Session = Depends(get_db),
) -> GroundedReviewResponse:
    """Run a structured, validated code review in submitted-code-only mode."""
    try:
        return run_grounded_review(
            db=db,
            analysis_id=None,
            code=request.code,
            language=request.language,
            file_path=request.file_path,
            query=request.query,
            max_evidence_items=request.max_evidence_items,
            max_context_chars=request.max_context_chars,
            allow_semantic=False,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except GroundedReviewUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except GroundedReviewTimeoutError as exc:
        raise HTTPException(status_code=504, detail=str(exc)) from exc
    except (GroundedReviewProviderError, GroundedReviewMalformedResponseError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
