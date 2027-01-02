import { useMemo, useRef, useState } from 'react';
import { splitSubmittedLines } from '../utils/format';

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

export default function GroundedReviewForm({
  code,
  onCodeChange,
  language,
  onLanguageChange,
  filePath,
  onFilePathChange,
  query,
  onQueryChange,
  maxEvidenceItems,
  onMaxEvidenceItemsChange,
  maxContextChars,
  onMaxContextCharsChange,
  allowSemantic,
  onAllowSemanticChange,
  selectedAnalysisId,
  highlightedRange,
  isReviewing,
  hasResults,
  onSubmit,
  onClearEditor,
  onResetResults,
}) {
  const gutterRef = useRef(null);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [editorMode, setEditorMode] = useState('edit'); // edit | lines

  const lines = useMemo(() => splitSubmittedLines(code), [code]);
  const lineCountDisplay = Math.max(12, lines.length || 0);
  const gutterNumbers = useMemo(
    () => Array.from({ length: lineCountDisplay }, (_, idx) => idx + 1).join('\n'),
    [lineCountDisplay],
  );

  const validHighlight = useMemo(() => {
    if (!highlightedRange || !lines.length) {
      return null;
    }
    const { start_line: start, end_line: end } = highlightedRange;
    if (
      typeof start !== 'number'
      || typeof end !== 'number'
      || start < 1
      || end < start
      || end > lines.length
    ) {
      return null;
    }
    return { start, end };
  }, [highlightedRange, lines.length]);

  const handleScroll = (event) => {
    if (gutterRef.current) {
      gutterRef.current.scrollTop = event.target.scrollTop;
    }
  };

  const handleKeyDown = (event) => {
    if (
      (event.ctrlKey || event.metaKey)
      && event.key === 'Enter'
      && !event.nativeEvent?.isComposing
    ) {
      event.preventDefault();
      if (!isReviewing) {
        onSubmit(event);
      }
    }
  };

  const effectiveView = editorMode === 'lines' && lines.length > 0 ? 'lines' : 'edit';

  return (
    <section className="cf-panel" aria-label="Submitted code and review configuration">
      <div className="cf-panel-header">
        <div className="cf-inline-actions">
          <label htmlFor="gr-code-input" className="cf-panel-title">
            Submitted code
          </label>
          {validHighlight && (
            <span className="cf-gr-badge cf-gr-sev-low">
              Highlight L{validHighlight.start}
              {validHighlight.end > validHighlight.start ? `–L${validHighlight.end}` : ''}
            </span>
          )}
        </div>
        <div className="cf-editor-toolbar-controls">
          <div className="cf-gr-mode-tabs" role="tablist" aria-label="Code view mode">
            <button
              type="button"
              role="tab"
              aria-selected={effectiveView === 'edit'}
              className={`cf-gr-mode-tab ${effectiveView === 'edit' ? 'is-active' : ''}`}
              onClick={() => setEditorMode('edit')}
            >
              Edit
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={effectiveView === 'lines'}
              className={`cf-gr-mode-tab ${effectiveView === 'lines' ? 'is-active' : ''}`}
              onClick={() => setEditorMode('lines')}
              disabled={lines.length === 0}
            >
              Lines
            </button>
          </div>
          <button
            type="button"
            className="cf-btn cf-btn-ghost cf-btn-sm"
            onClick={onClearEditor}
            disabled={isReviewing || !code}
          >
            Clear editor
          </button>
        </div>
      </div>

      <form className="cf-panel-body cf-stack" onSubmit={onSubmit} style={{ gap: 'var(--space-3)' }}>
        {effectiveView === 'edit' ? (
          <div className="cf-gr-editor-wrap">
            <div ref={gutterRef} className="cf-gr-gutter" aria-hidden="true">
              {gutterNumbers}
            </div>
            <textarea
              id="gr-code-input"
              className="cf-gr-textarea"
              value={code}
              onChange={(event) => onCodeChange(event.target.value)}
              onScroll={handleScroll}
              onKeyDown={handleKeyDown}
              placeholder="Paste submitted source code here (supports LF/CRLF and preserves blank lines)..."
              spellCheck="false"
              disabled={isReviewing}
            />
          </div>
        ) : (
          <div
            className="cf-gr-numbered-view"
            role="region"
            aria-label="Line-numbered submitted code preview"
            tabIndex={0}
          >
            {lines.map((line, index) => {
              const lineNum = index + 1;
              const isHighlighted = Boolean(
                validHighlight && lineNum >= validHighlight.start && lineNum <= validHighlight.end,
              );
              return (
                <div
                  key={lineNum}
                  className={`cf-gr-code-line ${isHighlighted ? 'is-highlighted' : ''}`}
                  data-line={lineNum}
                  data-highlighted={isHighlighted ? 'true' : undefined}
                >
                  <span className="cf-gr-code-ln" aria-hidden="true">
                    {lineNum}
                  </span>
                  <span className="cf-gr-code-txt">{line.length > 0 ? line : ' '}</span>
                </div>
              );
            })}
          </div>
        )}

        <div className="cf-gr-field-row">
          <div className="cf-gr-field">
            <label htmlFor="gr-language" className="cf-gr-label">
              Language
            </label>
            <select
              id="gr-language"
              className="cf-select cf-select-compact"
              value={language}
              onChange={(event) => onLanguageChange(event.target.value)}
              disabled={isReviewing}
            >
              {LANGUAGE_OPTIONS.map((opt) => (
                <option key={opt.value || 'auto'} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          <div className="cf-gr-field">
            <label htmlFor="gr-file-path" className="cf-gr-label">
              Repository file path <span className="cf-gr-hint">(optional)</span>
            </label>
            <input
              id="gr-file-path"
              type="text"
              className="cf-input cf-select-compact"
              value={filePath}
              onChange={(event) => onFilePathChange(event.target.value)}
              placeholder="e.g. backend/services/example.py"
              disabled={isReviewing}
              maxLength={1024}
            />
          </div>
        </div>

        <div className="cf-gr-field">
          <label htmlFor="gr-query" className="cf-gr-label">
            Review focus query <span className="cf-gr-hint">(optional, max 500 chars)</span>
          </label>
          <input
            id="gr-query"
            type="text"
            className="cf-input cf-select-compact"
            value={query}
            onChange={(event) => onQueryChange(event.target.value)}
            placeholder="e.g. error handling, auth scoping, callers..."
            disabled={isReviewing}
            maxLength={500}
          />
        </div>

        <div>
          <button
            type="button"
            className="cf-gr-advanced-toggle"
            aria-expanded={showAdvanced}
            aria-controls="gr-advanced-panel"
            onClick={() => setShowAdvanced((prev) => !prev)}
          >
            <span>{showAdvanced ? '▾' : '▸'}</span>
            <span>Advanced context options</span>
          </button>

          {showAdvanced && (
            <div id="gr-advanced-panel" className="cf-gr-advanced-box">
              <div className="cf-gr-field-row">
                <div className="cf-gr-field">
                  <label htmlFor="gr-max-items" className="cf-gr-label">
                    Max evidence items (1–40)
                  </label>
                  <input
                    id="gr-max-items"
                    type="number"
                    min={1}
                    max={40}
                    className="cf-input cf-select-compact"
                    value={maxEvidenceItems}
                    onChange={(event) => onMaxEvidenceItemsChange(Number(event.target.value))}
                    disabled={isReviewing}
                  />
                </div>
                <div className="cf-gr-field">
                  <label htmlFor="gr-max-chars" className="cf-gr-label">
                    Max context chars (500–40000)
                  </label>
                  <input
                    id="gr-max-chars"
                    type="number"
                    min={500}
                    max={40000}
                    step={500}
                    className="cf-input cf-select-compact"
                    value={maxContextChars}
                    onChange={(event) => onMaxContextCharsChange(Number(event.target.value))}
                    disabled={isReviewing}
                  />
                </div>
              </div>

              <label className="cf-gr-checkbox-row" htmlFor="gr-allow-semantic">
                <input
                  id="gr-allow-semantic"
                  type="checkbox"
                  checked={allowSemantic}
                  onChange={(event) => onAllowSemanticChange(event.target.checked)}
                  disabled={isReviewing || !selectedAnalysisId}
                />
                <span>
                  Enable semantic retrieval (opt-in).{' '}
                  {selectedAnalysisId
                    ? 'When enabled, eligible query text may trigger an external embedding API request if configured.'
                    : 'Only available when a repository is selected.'}
                </span>
              </label>
            </div>
          )}
        </div>

        <div className="cf-gr-editor-footer">
          <span className="cf-gr-hint">
            {code.length} chars · {lines.length} lines · Ctrl+Enter to run
          </span>
          <div className="cf-inline-actions">
            {hasResults && (
              <button
                type="button"
                className="cf-btn cf-btn-ghost cf-btn-sm"
                onClick={onResetResults}
                disabled={isReviewing}
              >
                Reset results
              </button>
            )}
            <button
              type="submit"
              className="cf-btn cf-btn-primary"
              disabled={isReviewing}
            >
              {isReviewing ? 'Running review...' : 'Run Grounded Review'}
            </button>
          </div>
        </div>
      </form>
    </section>
  );
}
