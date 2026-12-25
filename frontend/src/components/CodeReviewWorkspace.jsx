import { lazy, Suspense, useMemo, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { CopyIcon } from './Icons';
import { formatTimestamp } from '../utils/format';

const LazyCodeBlock = lazy(() => import('./CodeBlock'));

const LANGUAGE_OPTIONS = [
  { value: '', label: 'Auto-detect' },
  { value: 'python', label: 'Python' },
  { value: 'javascript', label: 'JavaScript' },
  { value: 'typescript', label: 'TypeScript' },
  { value: 'java', label: 'Java' },
  { value: 'go', label: 'Go' },
  { value: 'rust', label: 'Rust' },
  { value: 'cpp', label: 'C++' },
  { value: 'c', label: 'C' },
  { value: 'csharp', label: 'C#' },
  { value: 'sql', label: 'SQL' },
];

export default function CodeReviewWorkspace({
  code,
  onCodeChange,
  language,
  onLanguageChange,
  isLoading,
  error,
  review,
  onSubmit,
  onClear,
}) {
  const gutterRef = useRef(null);
  const [copyState, setCopyState] = useState('idle'); // idle | copied | failed

  const lineCount = useMemo(() => {
    if (!code) {
      return 12;
    }
    return Math.max(12, code.split('\n').length);
  }, [code]);

  const lineNumbers = useMemo(
    () => Array.from({ length: lineCount }, (_, index) => index + 1).join('\n'),
    [lineCount],
  );

  const handleScroll = (event) => {
    if (gutterRef.current) {
      gutterRef.current.scrollTop = event.target.scrollTop;
    }
  };

  const handleEditorKeyDown = (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key === 'Enter' && !event.nativeEvent?.isComposing) {
      event.preventDefault();
      if (!isLoading) {
        onSubmit(event);
      }
    }
  };

  const handleCopyReview = async () => {
    if (!review?.review || !navigator.clipboard?.writeText) {
      setCopyState('failed');
      return;
    }
    try {
      await navigator.clipboard.writeText(review.review);
      setCopyState('copied');
      window.setTimeout(() => setCopyState('idle'), 1800);
    } catch {
      setCopyState('failed');
      window.setTimeout(() => setCopyState('idle'), 1800);
    }
  };

  return (
    <div className="cf-review-grid">
      <section className="cf-panel cf-review-pane" aria-label="Source code editor">
        <div className="cf-panel-header">
          <label htmlFor="codeInput" className="cf-panel-title">
            Source code
          </label>
          <div className="cf-editor-toolbar-controls">
            <label htmlFor="languageSelect" className="cf-editor-meta">
              Language
            </label>
            <select
              id="languageSelect"
              className="cf-select cf-select-compact"
              value={language}
              onChange={(event) => onLanguageChange(event.target.value)}
              disabled={isLoading}
            >
              {LANGUAGE_OPTIONS.map((option) => (
                <option key={option.value || 'auto'} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
            <button
              type="button"
              className="cf-btn cf-btn-ghost cf-btn-sm"
              onClick={onClear}
              disabled={isLoading || (!code && !review && !error)}
            >
              Clear
            </button>
          </div>
        </div>

        <form className="cf-review-form" onSubmit={onSubmit}>
          <div className="cf-editor-wrap">
            <div ref={gutterRef} className="cf-editor-gutter" aria-hidden="true">
              {lineNumbers}
            </div>
            <textarea
              id="codeInput"
              className="cf-editor-textarea"
              value={code}
              onChange={(event) => onCodeChange(event.target.value)}
              onScroll={handleScroll}
              onKeyDown={handleEditorKeyDown}
              placeholder="Paste source code here to request an AI review..."
              spellCheck="false"
              disabled={isLoading}
            />
          </div>
          <div className="cf-editor-footer">
            <span className="cf-editor-meta">
              {code.length} chars · {code ? code.split('\n').length : 0} lines · Ctrl+Enter to review
            </span>
            <button
              type="submit"
              className="cf-btn cf-btn-primary"
              disabled={isLoading}
            >
              {isLoading ? 'Reviewing...' : 'Run Code Review'}
            </button>
          </div>
        </form>
      </section>

      <section className="cf-panel cf-review-pane" aria-labelledby="cf-review-output-heading">
        <div className="cf-panel-header">
          <h2 id="cf-review-output-heading" className="cf-panel-title">Review output</h2>
          <div className="cf-editor-toolbar-controls">
            {review && (
              <>
                <span className="cf-badge cf-badge-accent">{review.language || 'unknown'}</span>
                <span className="cf-editor-meta">{formatTimestamp(review.created_at)}</span>
                <button
                  type="button"
                  className="cf-btn cf-btn-secondary cf-btn-sm"
                  onClick={handleCopyReview}
                >
                  <CopyIcon size={13} />
                  <span>
                    {copyState === 'copied'
                      ? 'Copied'
                      : copyState === 'failed'
                        ? 'Copy failed'
                        : 'Copy'}
                  </span>
                </button>
              </>
            )}
          </div>
        </div>

        <div className="cf-review-output-body" aria-live="polite">
          {isLoading && (
            <div className="cf-skeleton-stack" role="status">
              <div className="cf-alert cf-alert-info">Generating code review...</div>
              <div className="cf-skeleton cf-skeleton-line is-short" />
              <div className="cf-skeleton cf-skeleton-line" />
              <div className="cf-skeleton cf-skeleton-line is-medium" />
              <div className="cf-skeleton cf-skeleton-line" />
            </div>
          )}

          {!isLoading && error && (
            <div className="cf-alert cf-alert-error cf-alert-row" role="alert">
              <span>{error}</span>
              <button
                type="button"
                className="cf-btn cf-btn-secondary cf-btn-sm"
                onClick={onSubmit}
                disabled={isLoading || !code.trim()}
              >
                Retry
              </button>
            </div>
          )}

          {!isLoading && !error && !review && (
            <div className="cf-empty">
              <p className="cf-empty-title">No review yet</p>
              <p>Paste a code snippet on the left and click Run Code Review to generate structured feedback.</p>
            </div>
          )}

          {!isLoading && review && (
            <div className="cf-markdown">
              <ReactMarkdown
                remarkPlugins={[remarkGfm]}
                components={{
                  code({ inline, className, children, ...props }) {
                    const match = /language-(\w+)/.exec(className || '');
                    if (!inline && match) {
                      return (
                        <Suspense
                          fallback={(
                            <pre className="cf-pre-block">
                              <code>{String(children).replace(/\n$/, '')}</code>
                            </pre>
                          )}
                        >
                          <LazyCodeBlock language={match[1]} {...props}>
                            {String(children).replace(/\n$/, '')}
                          </LazyCodeBlock>
                        </Suspense>
                      );
                    }
                    return (
                      <code className={className} {...props}>
                        {children}
                      </code>
                    );
                  },
                }}
              >
                {review.review || 'No review content returned.'}
              </ReactMarkdown>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
