import { useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import GroundedReviewForm from './GroundedReviewForm';
import GroundedReviewResults from './GroundedReviewResults';
import GroundedEvidencePanel from './GroundedEvidencePanel';
import { formatSourceTypeBadge } from '../utils/format';
import '../styles/groundedReview.css';

function isCanceled(err) {
  return axios.isCancel(err) || err?.code === 'ERR_CANCELED' || err?.name === 'CanceledError';
}

function mapReviewError(err) {
  if (!err?.response) {
    return 'Unable to reach the backend. Ensure the server is running and try again.';
  }
  const status = err.response.status;
  if (status === 400 || status === 422) {
    return 'The review request was rejected. Check code, path, and context limit inputs.';
  }
  if (status === 404) {
    return 'The selected repository analysis could not be found.';
  }
  if (status === 503) {
    return 'The AI review provider is currently unconfigured or unavailable.';
  }
  if (status === 504) {
    return 'The AI review request timed out. Try again or reduce the context budget.';
  }
  if (status === 502) {
    return 'The AI provider returned an error or malformed response. Please retry.';
  }
  return 'Failed to generate grounded review. Please try again.';
}

export default function GroundedReviewWorkspace({
  state,
  onStateChange,
  activeAnalysis,
  projectHistory,
  isProjectHistoryLoading,
  apiBaseUrl,
  onSelectProject,
  onOpenProjects,
  onOpenInArchitecture,
  onOpenInSymbols,
}) {
  const {
    code,
    language,
    filePath,
    query,
    maxEvidenceItems,
    maxContextChars,
    allowSemantic,
    reviewStatus,
    response,
    error,
    selectedFindingId,
    severityFilter,
    groundingFilter,
    evidenceDetailsState,
    sourcePreviewState,
    useStandalone,
  } = state;

  const [pendingAbortKey, setPendingAbortKey] = useState(0);
  const reviewAbortRef = useRef(null);
  const reviewSeqRef = useRef(0);
  const evidenceAbortRef = useRef(null);
  const sourceAbortRef = useRef(null);

  useEffect(
    () => () => {
      reviewAbortRef.current?.abort();
      evidenceAbortRef.current?.abort();
      sourceAbortRef.current?.abort();
    },
    [pendingAbortKey],
  );

  const selectedAnalysisId = useStandalone ? null : (activeAnalysis?.id ?? null);
  const isReviewing = reviewStatus === 'reviewing';

  const selectedFinding = useMemo(() => {
    if (!response?.findings?.length || !selectedFindingId) {
      return null;
    }
    return response.findings.find((f) => f.finding_id === selectedFindingId) || null;
  }, [response, selectedFindingId]);

  const updateState = (patch) => {
    onStateChange((prev) => ({ ...prev, ...patch }));
  };

  const handleModeChange = (event) => {
    const val = event.target.value;
    reviewAbortRef.current?.abort();
    reviewSeqRef.current += 1;
    evidenceAbortRef.current?.abort();
    sourceAbortRef.current?.abort();
    if (val === 'standalone') {
      updateState({
        useStandalone: true,
        allowSemantic: false,
        reviewStatus: response ? response.status : 'idle',
        error: '',
        evidenceDetailsState: { status: 'idle', data: null, error: '' },
        sourcePreviewState: { status: 'idle', data: null, error: '' },
      });
      return;
    }
    const nextId = Number(val);
    updateState({
      useStandalone: false,
      reviewStatus: response ? response.status : 'idle',
      error: '',
      evidenceDetailsState: { status: 'idle', data: null, error: '' },
      sourcePreviewState: { status: 'idle', data: null, error: '' },
    });
    if (nextId && nextId !== activeAnalysis?.id) {
      onSelectProject(nextId, 'grounded');
    }
  };

  const handleSubmit = async (event) => {
    if (event && typeof event.preventDefault === 'function') {
      event.preventDefault();
    }
    if (isReviewing) {
      return;
    }

    updateState({ reviewStatus: 'validating', error: '' });
    if (!code || !code.trim()) {
      updateState({
        reviewStatus: 'error',
        error: 'Please enter source code to run a grounded review.',
      });
      return;
    }

    const boundedItems = Math.min(40, Math.max(1, Number(maxEvidenceItems) || 16));
    const boundedChars = Math.min(40000, Math.max(500, Number(maxContextChars) || 16000));

    reviewAbortRef.current?.abort();
    evidenceAbortRef.current?.abort();
    sourceAbortRef.current?.abort();
    const controller = new AbortController();
    reviewAbortRef.current = controller;
    const seq = ++reviewSeqRef.current;

    updateState({
      reviewStatus: 'reviewing',
      error: '',
      maxEvidenceItems: boundedItems,
      maxContextChars: boundedChars,
      evidenceDetailsState: { status: 'idle', data: null, error: '' },
      sourcePreviewState: { status: 'idle', data: null, error: '' },
    });

    const payload = {
      code,
      max_evidence_items: boundedItems,
      max_context_chars: boundedChars,
      allow_semantic: Boolean(selectedAnalysisId && allowSemantic),
    };
    if (language) {
      payload.language = language;
    }
    if (filePath.trim()) {
      payload.file_path = filePath.trim();
    }
    if (query.trim()) {
      payload.query = query.trim();
    }

    const endpoint = selectedAnalysisId
      ? `${apiBaseUrl}/api/projects/${selectedAnalysisId}/grounded-review`
      : `${apiBaseUrl}/api/review/grounded`;

    try {
      const res = await axios.post(endpoint, payload, { signal: controller.signal });
      if (controller.signal.aborted || reviewSeqRef.current !== seq) {
        return;
      }
      const data = res.data;
      if (!data || typeof data.review_summary !== 'string' || !Array.isArray(data.findings)) {
        updateState({
          reviewStatus: 'error',
          error: 'Received a malformed grounded review response from the backend.',
        });
        return;
      }
      const nextStatus =
        data.status === 'completed'
        || data.status === 'completed_with_warnings'
        || data.status === 'submitted_only'
          ? data.status
          : 'completed_with_warnings';
      updateState({
        reviewStatus: nextStatus,
        response: data,
        error: '',
        selectedFindingId: data.findings[0]?.finding_id || null,
        severityFilter: 'all',
        groundingFilter: 'all',
      });
    } catch (err) {
      if (isCanceled(err) || reviewSeqRef.current !== seq) {
        return;
      }
      updateState({
        reviewStatus: 'error',
        error: mapReviewError(err),
      });
    }
  };

  const handleClearEditor = () => {
    if (
      code.trim().length > 0
      && typeof window.confirm === 'function'
      && !window.confirm('Clear your submitted code from the Grounded Review editor?')
    ) {
      return;
    }
    updateState({ code: '' });
  };

  const handleResetResults = () => {
    reviewAbortRef.current?.abort();
    reviewSeqRef.current += 1;
    evidenceAbortRef.current?.abort();
    sourceAbortRef.current?.abort();
    setPendingAbortKey((k) => k + 1);
    updateState({
      reviewStatus: 'idle',
      response: null,
      error: '',
      selectedFindingId: null,
      severityFilter: 'all',
      groundingFilter: 'all',
      evidenceDetailsState: { status: 'idle', data: null, error: '' },
      sourcePreviewState: { status: 'idle', data: null, error: '' },
    });
  };

  const handleLoadEvidenceDetails = async () => {
    const targetAnalysisId = response?.analysis_id ?? selectedAnalysisId;
    if (!targetAnalysisId) {
      return;
    }
    evidenceAbortRef.current?.abort();
    const controller = new AbortController();
    evidenceAbortRef.current = controller;

    updateState({
      evidenceDetailsState: { status: 'loading', data: null, error: '' },
    });

    try {
      const payload = {
        code,
        max_evidence_items: maxEvidenceItems,
        max_context_chars: maxContextChars,
        allow_semantic: false, // Read-only lexical preview: never trigger extra paid embedding calls.
      };
      if (language) payload.language = language;
      if (filePath.trim()) payload.file_path = filePath.trim();
      if (query.trim()) payload.query = query.trim();

      const res = await axios.post(
        `${apiBaseUrl}/api/projects/${targetAnalysisId}/review-context`,
        payload,
        { signal: controller.signal },
      );
      if (controller.signal.aborted) {
        return;
      }
      updateState({
        evidenceDetailsState: {
          status: 'ready',
          data: res.data,
          error: '',
          usedLexicalFallbackNote: Boolean(response?.evidence_summary?.retrieval_mode === 'hybrid_fts5_rrf'),
        },
      });
    } catch (err) {
      if (isCanceled(err) || controller.signal.aborted) {
        return;
      }
      updateState({
        evidenceDetailsState: {
          status: 'error',
          data: null,
          error: 'Could not load read-only evidence context details.',
        },
      });
    }
  };

  const handlePreviewSource = async (fileId, line = 1) => {
    const targetAnalysisId = response?.analysis_id ?? selectedAnalysisId;
    if (!targetAnalysisId || !fileId) {
      return;
    }
    sourceAbortRef.current?.abort();
    const controller = new AbortController();
    sourceAbortRef.current = controller;

    updateState({ sourcePreviewState: { status: 'loading', data: null, error: '' } });

    try {
      const res = await axios.get(
        `${apiBaseUrl}/api/projects/${targetAnalysisId}/architecture/files/${fileId}/source`,
        {
          params: { line: Math.max(1, line), radius: 12 },
          signal: controller.signal,
        },
      );
      if (controller.signal.aborted) {
        return;
      }
      updateState({
        sourcePreviewState: { status: 'ready', data: res.data, error: '' },
      });
    } catch (err) {
      if (isCanceled(err) || controller.signal.aborted) {
        return;
      }
      updateState({
        sourcePreviewState: {
          status: 'error',
          data: null,
          error: 'Could not load source preview for the selected file.',
        },
      });
    }
  };

  return (
    <div className="cf-gr-root">
      <div className="cf-gr-topbar" role="region" aria-label="Review context selection">
        <div className="cf-gr-topbar-left">
          <label htmlFor="gr-repo-select" className="cf-gr-label">
            Context source
          </label>
          <select
            id="gr-repo-select"
            className="cf-select cf-select-compact"
            value={useStandalone ? 'standalone' : (selectedAnalysisId ? String(selectedAnalysisId) : 'standalone')}
            onChange={handleModeChange}
            disabled={isProjectHistoryLoading}
          >
            <option value="standalone">Standalone (submitted code only)</option>
            {(projectHistory || []).map((proj) => (
              <option key={proj.id} value={String(proj.id)}>
                {proj.project_name || `Analysis #${proj.id}`} ({formatSourceTypeBadge(proj.source_type)})
              </option>
            ))}
          </select>
          <span className="cf-gr-badge">
            {selectedAnalysisId ? `Repository #${selectedAnalysisId}` : 'No repository context'}
          </span>
        </div>

        <div className="cf-gr-topbar-actions">
          <button
            type="button"
            className="cf-btn cf-btn-ghost cf-btn-sm"
            onClick={onOpenProjects}
          >
            Manage projects
          </button>
        </div>
      </div>

      <div className="cf-gr-grid">
        <div className="cf-gr-col">
          <GroundedReviewForm
            code={code}
            onCodeChange={(val) => updateState({ code: val })}
            language={language}
            onLanguageChange={(val) => updateState({ language: val })}
            filePath={filePath}
            onFilePathChange={(val) => updateState({ filePath: val })}
            query={query}
            onQueryChange={(val) => updateState({ query: val })}
            maxEvidenceItems={maxEvidenceItems}
            onMaxEvidenceItemsChange={(val) => updateState({ maxEvidenceItems: val })}
            maxContextChars={maxContextChars}
            onMaxContextCharsChange={(val) => updateState({ maxContextChars: val })}
            allowSemantic={allowSemantic}
            onAllowSemanticChange={(val) => updateState({ allowSemantic: val })}
            selectedAnalysisId={selectedAnalysisId}
            highlightedRange={selectedFinding?.submitted_location || null}
            isReviewing={isReviewing}
            hasResults={Boolean(response || error)}
            onSubmit={handleSubmit}
            onClearEditor={handleClearEditor}
            onResetResults={handleResetResults}
          />
        </div>

        <div className="cf-gr-col">
          <GroundedReviewResults
            reviewStatus={reviewStatus}
            response={response}
            error={error}
            selectedFindingId={selectedFindingId}
            onSelectFinding={(finding) => updateState({ selectedFindingId: finding.finding_id })}
            severityFilter={severityFilter}
            onSeverityFilterChange={(val) => updateState({ severityFilter: val })}
            groundingFilter={groundingFilter}
            onGroundingFilterChange={(val) => updateState({ groundingFilter: val })}
            onRetry={handleSubmit}
            canRetry={Boolean(code.trim())}
          />

          <GroundedEvidencePanel
            analysisId={response?.analysis_id ?? selectedAnalysisId}
            response={response}
            selectedFinding={selectedFinding}
            evidenceDetailsState={evidenceDetailsState}
            onLoadEvidenceDetails={handleLoadEvidenceDetails}
            sourcePreviewState={sourcePreviewState}
            onPreviewSource={handlePreviewSource}
            onOpenInArchitecture={onOpenInArchitecture}
            onOpenInSymbols={onOpenInSymbols}
          />
        </div>
      </div>
    </div>
  );
}
