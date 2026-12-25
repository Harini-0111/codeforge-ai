import { useEffect, useRef, useState } from 'react';
import axios from 'axios';
import '../styles/RepositoryAssistant.css';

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

  const activeAnalysisRef = useRef(analysisId);
  const statusAbortRef = useRef(null);
  const indexAbortRef = useRef(null);
  const askAbortRef = useRef(null);
  const requestSeqRef = useRef(0);

  useEffect(() => {
    activeAnalysisRef.current = analysisId;

    if (!analysisId) {
      return undefined;
    }

    const controller = new AbortController();
    statusAbortRef.current = controller;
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
                {indexInfo.indexed_files_count} files · {indexInfo.total_chunks} chunks indexed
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
                    Based on retrieved repository evidence.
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
              <ul>
                {sources.map((source) => {
                  const githubUrl = buildGithubSourceUrl(analysis, source);
                  return (
                    <li key={source.source_id} className="repo-source-item">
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
                          {githubUrl && (
                            <span className="repo-source-badge">GitHub commit</span>
                          )}
                        </div>
                      </div>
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
