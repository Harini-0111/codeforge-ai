import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import '../styles/RepositoryAssistant.css';

const LazyCodeBlock = lazy(() => import('./CodeBlock'));

const MAX_QUESTION_LENGTH = 500;
const GITHUB_CANONICAL_PATTERN = /^https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;
const COMMIT_SHA_PATTERN = /^[0-9a-fA-F]{7,64}$/;

const EXAMPLE_QUESTIONS = [
  'Where is the main API route defined?',
  'How is project data saved?',
  'Which module handles authentication?',
  'How does this feature work?',
];

function isCanceledError(err) {
  return axios.isCancel(err) || err?.code === 'ERR_CANCELED' || err?.name === 'CanceledError';
}

function isSafeRelativePath(filePath) {
  if (!filePath || typeof filePath !== 'string') {
    return false;
  }
  if (filePath.startsWith('/') || filePath.startsWith('\\')) {
    return false;
  }
  if (/^[A-Za-z]:/.test(filePath)) {
    return false;
  }
  return !filePath.split(/[/\\]/).includes('..');
}

function buildGithubSourceUrl(analysis, source) {
  if (!analysis || !source) {
    return null;
  }
  if (analysis.source_type !== 'github') {
    return null;
  }
  const locator = typeof analysis.source_locator === 'string'
    ? analysis.source_locator.trim().replace(/\/+$/, '')
    : '';
  const commit = typeof analysis.source_commit === 'string'
    ? analysis.source_commit.trim()
    : '';
  if (!GITHUB_CANONICAL_PATTERN.test(locator) || !COMMIT_SHA_PATTERN.test(commit)) {
    return null;
  }
  if (!isSafeRelativePath(source.file_path)) {
    return null;
  }

  const encodedPath = source.file_path
    .split('/')
    .map((segment) => encodeURIComponent(segment))
    .join('/');

  const startLine = Number.isInteger(source.start_line) && source.start_line >= 1
    ? source.start_line
    : null;
  const endLine = Number.isInteger(source.end_line) && source.end_line >= (startLine || 1)
    ? source.end_line
    : startLine;
  const lineFragment = startLine
    ? (endLine && endLine !== startLine ? `#L${startLine}-L${endLine}` : `#L${startLine}`)
    : '';

  return `${locator}/blob/${encodeURIComponent(commit)}/${encodedPath}${lineFragment}`;
}

function extractSafeDetail(err) {
  const detail = err?.response?.data?.detail;
  if (typeof detail === 'string') {
    const trimmed = detail.trim();
    // Never surface obvious secrets, stack traces, or filesystem paths.
    if (
      trimmed
      && trimmed.length <= 240
      && !/traceback|exception|sk-[A-Za-z0-9]|OPENROUTER_API_KEY|[A-Za-z]:\\|\/Users\/|\/home\//i.test(trimmed)
    ) {
      return trimmed;
    }
  }
  return '';
}

function mapIndexErrorMessage(err) {
  if (!err?.response) {
    return 'Unable to reach the backend. Check that the server is running and try again.';
  }
  const status = err.response.status;
  if (status === 404) {
    return 'This project analysis could not be found.';
  }
  if (status === 400) {
    return extractSafeDetail(err) || 'This repository source could not be indexed.';
  }
  return 'Something went wrong while indexing this repository. Please try again.';
}

function mapAskErrorMessage(err) {
  if (!err?.response) {
    return 'Unable to reach the backend. Your question was kept so you can try again.';
  }
  const status = err.response.status;
  if (status === 404) {
    return 'This repository has not been indexed yet.';
  }
  if (status === 409) {
    return 'The repository index failed and must be rebuilt before asking questions.';
  }
  if (status === 400 || status === 422) {
    return 'Please enter a valid question (up to 500 characters).';
  }
  if (status === 503) {
    return 'The repository assistant is temporarily unavailable.';
  }
  if (status === 504) {
    return 'The request took too long. Please try again.';
  }
  if (status === 502) {
    return 'The assistant could not generate a valid grounded answer. Please try again.';
  }
  return 'Something went wrong while retrieving repository evidence.';
}

function formatLineRange(startLine, endLine) {
  if (startLine === endLine) {
    return `Line ${startLine}`;
  }
  return `Lines ${startLine}\u2013${endLine}`;
}

function mapChunkErrorMessage(err) {
  if (!err?.response) {
    return 'Unable to load source evidence right now. Check your connection and retry.';
  }
  const status = err.response.status;
  if (status === 404) {
    return 'This indexed source chunk is no longer available.';
  }
  if (status === 409) {
    return 'The repository index must be rebuilt before inspecting source chunks.';
  }
  if (status === 400 || status === 422) {
    return 'This citation does not reference a valid indexed chunk.';
  }
  return 'Could not load source evidence for this citation.';
}

const LANGUAGE_NORMALIZE_MAP = {
  py: 'python',
  js: 'javascript',
  jsx: 'jsx',
  ts: 'typescript',
  tsx: 'tsx',
  md: 'markdown',
  yml: 'yaml',
  sh: 'bash',
  shell: 'bash',
  txt: 'text',
  plaintext: 'text',
};

function normalizePreviewLanguage(lang) {
  if (!lang || typeof lang !== 'string') {
    return 'text';
  }
  const lower = lang.trim().toLowerCase();
  return LANGUAGE_NORMALIZE_MAP[lower] || lower;
}

export default function RepositoryAssistant({ analysis, apiBaseUrl }) {
  const analysisId = analysis?.id ?? null;

  const [indexState, setIndexState] = useState(analysisId ? 'loading' : 'idle'); // idle | loading | not_indexed | ready | empty | failed | error
  const [indexInfo, setIndexInfo] = useState(null);
  const [isIndexing, setIsIndexing] = useState(false);
  const [indexError, setIndexError] = useState('');

  const [question, setQuestion] = useState('');
  const [isAsking, setIsAsking] = useState(false);
  const [askError, setAskError] = useState('');
  const [qaResponse, setQaResponse] = useState(null);
  const [copyState, setCopyState] = useState('idle'); // idle | copied | failed
  const [expandedChunkIds, setExpandedChunkIds] = useState({});
  const [chunkPreviews, setChunkPreviews] = useState({});
  const [chunkCopyState, setChunkCopyState] = useState({});

  const activeAnalysisRef = useRef(analysisId);
  const statusAbortRef = useRef(null);
  const indexAbortRef = useRef(null);
  const askAbortRef = useRef(null);
  const chunkAbortsRef = useRef(new Map());
  const requestSeqRef = useRef(0);

  useEffect(() => {
    activeAnalysisRef.current = analysisId;

    if (!analysisId) {
      return undefined;
    }

    const controller = new AbortController();
    statusAbortRef.current = controller;
    const chunkAborts = chunkAbortsRef.current;
    const seq = ++requestSeqRef.current;

    axios
      .get(`${apiBaseUrl}/api/projects/${analysisId}/index`, {
        signal: controller.signal,
      })
      .then((response) => {
        if (controller.signal.aborted || activeAnalysisRef.current !== analysisId || requestSeqRef.current !== seq) {
          return;
        }
        const data = response.data;
        if (!data || typeof data !== 'object' || !data.status) {
          setIndexState('error');
          setIndexError('Received an unexpected index status from the backend.');
          return;
        }
        setIndexInfo(data);
        if (data.status === 'ready') {
          setIndexState('ready');
        } else if (data.status === 'empty') {
          setIndexState('empty');
        } else if (data.status === 'failed') {
          setIndexState('failed');
          setIndexError('The last indexing attempt failed for this repository.');
        } else {
          setIndexState('not_indexed');
        }
      })
      .catch((err) => {
        if (isCanceledError(err) || activeAnalysisRef.current !== analysisId || requestSeqRef.current !== seq) {
          return;
        }
        if (err?.response?.status === 404) {
          setIndexState('not_indexed');
          return;
        }
        setIndexState('error');
        setIndexError('Could not load repository index status.');
      });

    return () => {
      controller.abort();
      indexAbortRef.current?.abort();
      askAbortRef.current?.abort();
      for (const chunkController of chunkAborts.values()) {
        chunkController.abort();
      }
      chunkAborts.clear();
    };
  }, [analysisId, apiBaseUrl]);

  const handleIndexRepository = async (force = false) => {
    if (!analysisId || isIndexing || isAsking) {
      return;
    }

    indexAbortRef.current?.abort();
    const controller = new AbortController();
    indexAbortRef.current = controller;
    const targetAnalysisId = analysisId;
    const seq = ++requestSeqRef.current;

    setIsIndexing(true);
    setIndexError('');
    setAskError('');
    if (force) {
      setQaResponse(null);
      for (const chunkController of chunkAbortsRef.current.values()) {
        chunkController.abort();
      }
      chunkAbortsRef.current.clear();
      setExpandedChunkIds({});
      setChunkPreviews({});
      setChunkCopyState({});
    }

    try {
      const response = await axios.post(
        `${apiBaseUrl}/api/projects/${targetAnalysisId}/index`,
        null,
        {
          params: force ? { force: true } : undefined,
          signal: controller.signal,
        },
      );
      if (controller.signal.aborted || activeAnalysisRef.current !== targetAnalysisId || requestSeqRef.current !== seq) {
        return;
      }
      const data = response.data;
      if (!data || typeof data !== 'object' || !data.status) {
        setIndexState('error');
        setIndexError('Received an unexpected response while indexing this repository.');
        return;
      }
      setIndexInfo(data);
      if (data.status === 'ready') {
        setIndexState('ready');
      } else if (data.status === 'empty') {
        setIndexState('empty');
      } else if (data.status === 'failed') {
        setIndexState('failed');
        setIndexError('Indexing failed for this repository.');
      } else {
        setIndexState('not_indexed');
      }
    } catch (err) {
      if (isCanceledError(err) || activeAnalysisRef.current !== targetAnalysisId || requestSeqRef.current !== seq) {
        return;
      }
      // Keep an existing ready index usable if a forced re-index failed.
      if (!force || indexState !== 'ready') {
        setIndexState('failed');
      }
      setIndexError(mapIndexErrorMessage(err));
    } finally {
      if (activeAnalysisRef.current === targetAnalysisId && requestSeqRef.current === seq) {
        setIsIndexing(false);
      }
    }
  };

  const handleAsk = async (event) => {
    if (event) {
      event.preventDefault();
    }
    const trimmed = question.trim();
    if (!analysisId || indexState !== 'ready' || isAsking || isIndexing || !trimmed) {
      return;
    }

    askAbortRef.current?.abort();
    const controller = new AbortController();
    askAbortRef.current = controller;
    const targetAnalysisId = analysisId;
    const seq = ++requestSeqRef.current;

    setIsAsking(true);
    setAskError('');
    setQaResponse(null);
    for (const chunkController of chunkAbortsRef.current.values()) {
      chunkController.abort();
    }
    chunkAbortsRef.current.clear();
    setExpandedChunkIds({});
    setChunkPreviews({});
    setChunkCopyState({});

    try {
      const response = await axios.post(
        `${apiBaseUrl}/api/projects/${targetAnalysisId}/ask`,
        { question: trimmed },
        { signal: controller.signal },
      );
      if (controller.signal.aborted || activeAnalysisRef.current !== targetAnalysisId || requestSeqRef.current !== seq) {
        return;
      }
      const data = response.data;
      if (!data || typeof data !== 'object' || typeof data.answer !== 'string') {
        setAskError('The assistant returned an unexpected response. Please try again.');
        return;
      }
      setQaResponse(data);
    } catch (err) {
      if (isCanceledError(err) || activeAnalysisRef.current !== targetAnalysisId || requestSeqRef.current !== seq) {
        return;
      }
      setAskError(mapAskErrorMessage(err));
    } finally {
      if (activeAnalysisRef.current === targetAnalysisId && requestSeqRef.current === seq) {
        setIsAsking(false);
      }
    }
  };

  const handleQuestionKeyDown = (event) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent?.isComposing) {
      event.preventDefault();
      handleAsk();
    }
  };

  const handleCopyAnswer = async () => {
    if (!qaResponse?.answer || !navigator.clipboard?.writeText) {
      setCopyState('failed');
      return;
    }
    try {
      await navigator.clipboard.writeText(qaResponse.answer);
      setCopyState('copied');
      window.setTimeout(() => setCopyState('idle'), 1800);
    } catch {
      setCopyState('failed');
      window.setTimeout(() => setCopyState('idle'), 1800);
    }
  };

  const handleClearAnswer = () => {
    setQaResponse(null);
    setAskError('');
    setCopyState('idle');
    for (const chunkController of chunkAbortsRef.current.values()) {
      chunkController.abort();
    }
    chunkAbortsRef.current.clear();
    setExpandedChunkIds({});
    setChunkPreviews({});
    setChunkCopyState({});
  };

  const fetchChunkPreview = async (chunkId) => {
    if (!analysisId || !Number.isInteger(chunkId) || chunkId < 1) {
      return;
    }
    const existingController = chunkAbortsRef.current.get(chunkId);
    if (existingController) {
      existingController.abort();
    }
    const controller = new AbortController();
    chunkAbortsRef.current.set(chunkId, controller);
    const targetAnalysisId = analysisId;

    setChunkPreviews((prev) => ({
      ...prev,
      [chunkId]: { status: 'loading', data: null, error: '' },
    }));

    try {
      const response = await axios.get(
        `${apiBaseUrl}/api/projects/${targetAnalysisId}/chunks/${chunkId}`,
        { signal: controller.signal },
      );
      if (controller.signal.aborted || activeAnalysisRef.current !== targetAnalysisId) {
        return;
      }
      const data = response.data;
      if (
        !data
        || typeof data !== 'object'
        || typeof data.content !== 'string'
        || !isSafeRelativePath(data.file_path)
      ) {
        setChunkPreviews((prev) => ({
          ...prev,
          [chunkId]: {
            status: 'error',
            data: null,
            error: 'Received an unexpected source preview payload.',
          },
        }));
        return;
      }
      setChunkPreviews((prev) => ({
        ...prev,
        [chunkId]: { status: 'ready', data, error: '' },
      }));
    } catch (err) {
      if (isCanceledError(err) || activeAnalysisRef.current !== targetAnalysisId) {
        return;
      }
      setChunkPreviews((prev) => ({
        ...prev,
        [chunkId]: { status: 'error', data: null, error: mapChunkErrorMessage(err) },
      }));
    } finally {
      if (chunkAbortsRef.current.get(chunkId) === controller) {
        chunkAbortsRef.current.delete(chunkId);
      }
    }
  };

  const handleToggleChunkPreview = (chunkId) => {
    if (!Number.isInteger(chunkId) || chunkId < 1) {
      return;
    }
    const isCurrentlyOpen = Boolean(expandedChunkIds[chunkId]);
    setExpandedChunkIds((prev) => ({
      ...prev,
      [chunkId]: !isCurrentlyOpen,
    }));
    if (!isCurrentlyOpen) {
      const entry = chunkPreviews[chunkId];
      if (!entry || entry.status === 'idle') {
        fetchChunkPreview(chunkId);
      }
    }
  };

  const handleCopyChunk = async (chunkId, content) => {
    if (!content || !navigator.clipboard?.writeText) {
      setChunkCopyState((prev) => ({ ...prev, [chunkId]: 'failed' }));
      return;
    }
    try {
      await navigator.clipboard.writeText(content);
      setChunkCopyState((prev) => ({ ...prev, [chunkId]: 'copied' }));
      window.setTimeout(() => {
        setChunkCopyState((prev) => ({ ...prev, [chunkId]: 'idle' }));
      }, 1800);
    } catch {
      setChunkCopyState((prev) => ({ ...prev, [chunkId]: 'failed' }));
      window.setTimeout(() => {
        setChunkCopyState((prev) => ({ ...prev, [chunkId]: 'idle' }));
      }, 1800);
    }
  };

  if (!analysisId) {
    return null;
  }

  const trimmedQuestion = question.trim();
  const canAsk = indexState === 'ready' && !isIndexing && !isAsking && trimmedQuestion.length > 0;
  const isTruncatedIndex = Boolean(indexInfo?.truncated || qaResponse?.index_truncated);
  const sources = Array.isArray(qaResponse?.sources)
    ? qaResponse.sources.filter((src) => src && isSafeRelativePath(src.file_path))
    : [];
  const hasAnyInlineCitation = sources.some((src) => src.cited_inline !== false);

  const renderStatusBadge = () => {
    if (isIndexing) {
      return <span className="repo-status-badge status-loading">Indexing...</span>;
    }
    switch (indexState) {
      case 'loading':
        return <span className="repo-status-badge status-loading">Checking index...</span>;
      case 'ready':
        return <span className="repo-status-badge status-ready">Indexed</span>;
      case 'empty':
        return <span className="repo-status-badge status-neutral">No eligible files</span>;
      case 'failed':
      case 'error':
        return <span className="repo-status-badge status-error">Index unavailable</span>;
      default:
        return <span className="repo-status-badge status-neutral">Not indexed</span>;
    }
  };

  return (
    <section
      className="repo-assistant"
      aria-labelledby="repo-assistant-heading"
    >
      <div className="repo-assistant-header">
        <div>
          <h3 id="repo-assistant-heading">Repository Assistant</h3>
          <p className="repo-assistant-subtitle">
            Ask questions about this repository using indexed source evidence.
          </p>
        </div>
        <div className="repo-assistant-status-group">
          <div className="repo-assistant-status" aria-live="polite">
            {renderStatusBadge()}
            {indexState === 'ready' && (
              <button
                type="button"
                className="repo-assistant-secondary-btn"
                onClick={() => handleIndexRepository(true)}
                disabled={isIndexing || isAsking}
              >
                {isIndexing ? 'Re-indexing...' : 'Re-index'}
              </button>
            )}
          </div>
          {indexState === 'ready'
            && typeof indexInfo?.indexed_files_count === 'number'
            && typeof indexInfo?.total_chunks === 'number' && (
              <span className="repo-assistant-index-meta">
                {indexInfo.indexed_files_count} files · {indexInfo.total_chunks} chunks ·{' '}
                {indexInfo.semantic_status === 'ready' ? 'Hybrid ready' : 'Lexical FTS5'}
              </span>
          )}
        </div>
      </div>

      {indexState === 'not_indexed' && !isIndexing && (
        <div className="repo-assistant-callout">
          <p>
            Repository evidence must be indexed before you can ask questions about this analysis.
          </p>
          <button
            type="button"
            onClick={() => handleIndexRepository(false)}
            disabled={isIndexing}
          >
            Index Repository
          </button>
        </div>
      )}

      {isIndexing && (
        <div className="repo-assistant-note" role="status" aria-live="polite">
          Indexing eligible source files for this repository...
        </div>
      )}

      {indexState === 'empty' && !isIndexing && (
        <div className="repo-assistant-callout">
          <p>
            No eligible source files were available to index for this repository, so grounded questions cannot be answered yet.
          </p>
          <button
            type="button"
            className="repo-assistant-secondary-btn"
            onClick={() => handleIndexRepository(true)}
            disabled={isIndexing}
          >
            Retry Indexing
          </button>
        </div>
      )}

      {(indexState === 'failed' || indexState === 'error') && !isIndexing && (
        <div className="repo-assistant-error" role="alert">
          <p>{indexError || 'Unable to prepare the repository index.'}</p>
          <button
            type="button"
            className="repo-assistant-secondary-btn"
            onClick={() => handleIndexRepository(indexState === 'failed')}
            disabled={isIndexing}
          >
            Retry Indexing
          </button>
        </div>
      )}

      {indexState === 'ready' && indexError && (
        <div className="repo-assistant-error" role="alert">
          <p>{indexError}</p>
        </div>
      )}

      {isTruncatedIndex && (
        <div className="repo-assistant-notice" role="status">
          Only part of this repository was indexed, so some evidence may be unavailable.
        </div>
      )}

      {indexState === 'ready' && (
        <>
          <form className="repo-assistant-form" onSubmit={handleAsk}>
            <label htmlFor="repoQuestionInput">Ask about this repository</label>
            <div className="repo-composer">
              <textarea
                id="repoQuestionInput"
                value={question}
                onChange={(event) => setQuestion(event.target.value)}
                onKeyDown={handleQuestionKeyDown}
                placeholder="Ask a question grounded in this repository's source files..."
                maxLength={MAX_QUESTION_LENGTH}
                rows={3}
                disabled={isAsking || isIndexing}
              />
              <div className="repo-assistant-form-footer">
                <span className="repo-assistant-char-count">
                  {question.length}/{MAX_QUESTION_LENGTH} characters · Enter to ask, Shift+Enter for newline
                </span>
                <button type="submit" disabled={!canAsk}>
                  {isAsking ? 'Searching & answering...' : 'Ask Repository'}
                </button>
              </div>
            </div>
          </form>

          <div className="repo-assistant-examples" aria-label="Example questions">
            <span className="repo-assistant-examples-label">Examples:</span>
            {EXAMPLE_QUESTIONS.map((example) => (
              <button
                key={example}
                type="button"
                className="repo-assistant-example-chip"
                onClick={() => setQuestion(example)}
                disabled={isAsking || isIndexing}
              >
                {example}
              </button>
            ))}
          </div>
        </>
      )}

      {isAsking && (
        <div className="cf-skeleton-stack cf-alert-row-spaced" role="status" aria-live="polite">
          <div className="repo-assistant-note" style={{ marginTop: 0 }}>
            Retrieving relevant repository evidence and generating a grounded answer...
          </div>
          <div className="cf-skeleton cf-skeleton-line is-medium" />
          <div className="cf-skeleton cf-skeleton-line" />
        </div>
      )}

      {askError && (
        <div className="repo-assistant-error" role="alert">
          <p>{askError}</p>
          <button
            type="button"
            className="repo-assistant-secondary-btn"
            onClick={() => handleAsk()}
            disabled={isAsking || isIndexing || !trimmedQuestion}
          >
            Retry
          </button>
        </div>
      )}

      {qaResponse && (
        <div className="repo-assistant-response" aria-live="polite">
          {qaResponse.insufficient_evidence ? (
            <div className="repo-assistant-insufficient">
              <h4>Insufficient repository evidence</h4>
              <p>{qaResponse.answer}</p>
              <p className="repo-assistant-helper">
                Try rephrasing with a specific identifier, filename, or feature name. Limited evidence does not mean the repository lacks this feature.
              </p>
            </div>
          ) : (
            <div className="repo-assistant-answer-card">
              <div className="repo-assistant-answer-header">
                <div>
                  <h4>Grounded answer</h4>
                  <span className="repo-assistant-helper">
                    Based on retrieved repository evidence
                    {qaResponse.retrieval_method === 'hybrid_fts5_rrf'
                      ? ' · Hybrid (FTS5 + Semantic RRF)'
                      : qaResponse.retrieval_fallback_reason && qaResponse.retrieval_fallback_reason !== 'embedding_provider_disabled'
                        ? ' · Lexical fallback'
                        : ' · Lexical FTS5'}
                    .
                  </span>
                </div>
                <div className="repo-assistant-answer-actions">
                  <button
                    type="button"
                    className="repo-assistant-secondary-btn"
                    onClick={handleCopyAnswer}
                  >
                    {copyState === 'copied'
                      ? 'Copied'
                      : copyState === 'failed'
                        ? 'Copy failed'
                        : 'Copy answer'}
                  </button>
                  <button
                    type="button"
                    className="repo-assistant-secondary-btn"
                    onClick={handleClearAnswer}
                  >
                    Clear
                  </button>
                </div>
              </div>
              <div className="repo-assistant-answer-text">{qaResponse.answer}</div>
            </div>
          )}

          {qaResponse.retrieval_truncated && (
            <div className="repo-assistant-notice" role="status">
              Additional matching evidence may have been omitted to keep the response bounded.
            </div>
          )}

          {!qaResponse.insufficient_evidence && sources.length > 0 && (
            <div className="repo-assistant-sources">
              <h5>Sources</h5>
              {!hasAnyInlineCitation && (
                <p className="repo-assistant-helper" style={{ marginBottom: 'var(--space-2)' }}>
                  Supporting sources are listed below; the generated answer did not include inline [S#] markers.
                </p>
              )}
              <ul>
                {sources.map((source) => {
                  const githubUrl = buildGithubSourceUrl(analysis, source);
                  const hasValidChunkId = Number.isInteger(source.chunk_id) && source.chunk_id >= 1;
                  const isExpanded = hasValidChunkId && Boolean(expandedChunkIds[source.chunk_id]);
                  const preview = hasValidChunkId ? chunkPreviews[source.chunk_id] : null;
                  const previewId = `repo-source-preview-${source.source_id}`;
                  const snippetCopyStatus = hasValidChunkId ? (chunkCopyState[source.chunk_id] || 'idle') : 'idle';
                  const isSupportingOnly = source.cited_inline === false;

                  return (
                    <li key={source.source_id} className="repo-source-item">
                      <div className="repo-source-row">
                        <span className="repo-source-id">[{source.source_id}]</span>
                        <div className="repo-source-meta">
                          {githubUrl ? (
                            <a
                              href={githubUrl}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="repo-source-link"
                            >
                              {source.file_path}
                            </a>
                          ) : (
                            <span className="repo-source-path">{source.file_path}</span>
                          )}
                          <div className="repo-source-details">
                            <span className="repo-source-lines">
                              {formatLineRange(source.start_line, source.end_line)}
                            </span>
                            {isSupportingOnly && (
                              <span className="repo-source-badge">Supporting context</span>
                            )}
                            {githubUrl && (
                              <span className="repo-source-badge">GitHub commit</span>
                            )}
                            {!hasValidChunkId && (
                              <span className="repo-source-badge">Preview unavailable</span>
                            )}
                          </div>
                        </div>
                        {hasValidChunkId && (
                          <button
                            type="button"
                            className="repo-assistant-secondary-btn repo-source-toggle-btn"
                            aria-expanded={isExpanded}
                            aria-controls={previewId}
                            onClick={() => handleToggleChunkPreview(source.chunk_id)}
                          >
                            {isExpanded ? 'Hide code' : 'Inspect code'}
                          </button>
                        )}
                      </div>

                      {isExpanded && (
                        <div
                          id={previewId}
                          className="repo-source-preview"
                          role="region"
                          aria-label={`Source evidence for ${source.file_path}`}
                        >
                          {(!preview || preview.status === 'loading') && (
                            <div className="cf-skeleton-stack" role="status" aria-label="Loading source evidence">
                              <div className="cf-skeleton cf-skeleton-line is-short" />
                              <div className="cf-skeleton cf-skeleton-line" />
                              <div className="cf-skeleton cf-skeleton-line is-medium" />
                            </div>
                          )}

                          {preview?.status === 'error' && (
                            <div className="repo-source-preview-error" role="alert">
                              <span>{preview.error}</span>
                              <button
                                type="button"
                                className="repo-assistant-secondary-btn"
                                onClick={() => fetchChunkPreview(source.chunk_id)}
                              >
                                Retry
                              </button>
                            </div>
                          )}

                          {preview?.status === 'ready' && preview.data && (
                            <>
                              <div className="repo-source-preview-toolbar">
                                <div className="repo-source-details">
                                  <span className="repo-source-badge">
                                    {preview.data.language || 'text'}
                                  </span>
                                  <span className="repo-source-lines">
                                    {formatLineRange(preview.data.start_line, preview.data.end_line)}
                                  </span>
                                  {preview.data.truncated && (
                                    <span className="repo-source-badge repo-source-badge-warn">
                                      Truncated preview
                                    </span>
                                  )}
                                </div>
                                {preview.data.content.length > 0 && (
                                  <button
                                    type="button"
                                    className="repo-assistant-secondary-btn"
                                    onClick={() => handleCopyChunk(source.chunk_id, preview.data.content)}
                                  >
                                    {snippetCopyStatus === 'copied'
                                      ? 'Copied'
                                      : snippetCopyStatus === 'failed'
                                        ? 'Copy failed'
                                        : 'Copy snippet'}
                                  </button>
                                )}
                              </div>
                              {preview.data.content.length === 0 ? (
                                <p className="repo-source-preview-empty">
                                  This indexed chunk contains no source text.
                                </p>
                              ) : (
                                <div className="repo-source-code-wrap">
                                  <Suspense
                                    fallback={(
                                      <pre className="repo-source-code-fallback">
                                        <code>{preview.data.content}</code>
                                      </pre>
                                    )}
                                  >
                                    <LazyCodeBlock
                                      language={normalizePreviewLanguage(preview.data.language)}
                                      showLineNumbers
                                      startingLineNumber={preview.data.start_line}
                                      customStyle={{
                                        margin: 0,
                                        padding: '10px 12px',
                                        borderRadius: 0,
                                        fontSize: '12px',
                                        lineHeight: 1.55,
                                        background: 'transparent',
                                      }}
                                      codeTagProps={{
                                        style: {
                                          background: 'transparent',
                                        },
                                      }}
                                    >
                                      {preview.data.content}
                                    </LazyCodeBlock>
                                  </Suspense>
                                </div>
                              )}
                            </>
                          )}
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
