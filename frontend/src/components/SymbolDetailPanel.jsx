import { lazy, Suspense } from 'react';
import { FileCodeIcon, NetworkIcon } from './Icons';

const LazyCodeBlock = lazy(() => import('./CodeBlock'));

const REF_CLASS_META = {
  definition: { label: 'Definition', cls: 'cf-ref-badge-def' },
  exact_syntactic_reference: { label: 'Exact syntactic', cls: 'cf-ref-badge-exact' },
  possible_attribute_reference: { label: 'Possible attribute', cls: 'cf-ref-badge-attr' },
  unresolved: { label: 'Unresolved', cls: '' },
};

function formatLineRange(startLine, endLine) {
  if (typeof endLine === 'number' && endLine > startLine) {
    return `L${startLine}–L${endLine}`;
  }
  return `L${startLine}`;
}

export default function SymbolDetailPanel({
  symbol,
  refsState,
  sourceState,
  activeSourceTarget,
  onSelectSourceLine,
  onRetryRefs,
  onOpenInArchitecture,
  onAnalyzeImpact,
}) {
  if (!symbol) {
    return (
      <section className="cf-panel" aria-label="Symbol details">
        <div className="cf-panel-body">
          <div className="cf-empty">
            <span className="cf-empty-icon" aria-hidden="true">
              <FileCodeIcon size={18} />
            </span>
            <p className="cf-empty-title">Select a symbol</p>
            <p>Search and choose a symbol on the left to inspect its definition, source context, and static references.</p>
          </div>
        </div>
      </section>
    );
  }

  const refData = refsState.status === 'ready' ? refsState.data : null;
  const isJsTs = symbol.language === 'javascript' || symbol.language === 'typescript';

  return (
    <div className="cf-stack" style={{ gap: 'var(--space-4)' }}>
      <section className="cf-panel" aria-label="Symbol definition details">
        <div className="cf-panel-header">
          <div className="cf-symbol-detail-head" style={{ width: '100%' }}>
            <div className="cf-symbol-title-block">
              <h2 className="cf-symbol-title">{symbol.name}</h2>
              <span className="cf-symbol-qual" title={symbol.qualified_name}>
                {symbol.qualified_name !== symbol.name ? `${symbol.qualified_name} · ` : ''}
                {symbol.file_path}:{symbol.start_line}
              </span>
            </div>
            <div className="cf-inline-actions">
              <button
                type="button"
                className="cf-btn cf-btn-secondary cf-btn-sm"
                onClick={() => onOpenInArchitecture(symbol.file_id)}
              >
                <NetworkIcon size={13} />
                <span>Open in Architecture</span>
              </button>
              <button
                type="button"
                className="cf-btn cf-btn-primary cf-btn-sm"
                onClick={() => onAnalyzeImpact(symbol.file_id)}
              >
                Analyze impact
              </button>
            </div>
          </div>
        </div>

        <div className="cf-panel-body cf-stack" style={{ gap: 'var(--space-4)' }}>
          <div className="cf-symbol-meta-grid">
            <div className="cf-symbol-meta-cell">
              <span className="cf-symbol-meta-label">Kind</span>
              <span className="cf-symbol-meta-value">{symbol.kind}</span>
            </div>
            <div className="cf-symbol-meta-cell">
              <span className="cf-symbol-meta-label">Language</span>
              <span className="cf-symbol-meta-value">{symbol.language}</span>
            </div>
            <div className="cf-symbol-meta-cell">
              <span className="cf-symbol-meta-label">Lines</span>
              <span className="cf-symbol-meta-value">{formatLineRange(symbol.start_line, symbol.end_line)}</span>
            </div>
            <div className="cf-symbol-meta-cell">
              <span className="cf-symbol-meta-label">Confidence</span>
              <span className="cf-symbol-meta-value">{symbol.confidence}</span>
            </div>
            {symbol.parent_name && (
              <div className="cf-symbol-meta-cell">
                <span className="cf-symbol-meta-label">Parent</span>
                <span className="cf-symbol-meta-value">{symbol.parent_name}</span>
              </div>
            )}
            {typeof symbol.is_exported === 'boolean' && (
              <div className="cf-symbol-meta-cell">
                <span className="cf-symbol-meta-label">Exported</span>
                <span className="cf-symbol-meta-value">{symbol.is_exported ? 'Yes' : 'No'}</span>
              </div>
            )}
          </div>

          <div className="cf-symbol-source-box" role="region" aria-label="Source preview">
            <div className="cf-symbol-source-head">
              <span>
                {sourceState.data
                  ? `${sourceState.data.file_path} · L${sourceState.data.start_line}–L${sourceState.data.end_line}`
                  : `${symbol.file_path} · L${symbol.start_line}`}
                {sourceState.data?.highlight_line ? ` (highlighted L${sourceState.data.highlight_line})` : ''}
                {sourceState.data?.truncated ? ' · truncated' : ''}
              </span>
              {activeSourceTarget && (
                sourceState.data?.file_id !== symbol.file_id
                || activeSourceTarget.line !== symbol.start_line
              ) && (
                <button
                  type="button"
                  className="cf-btn cf-btn-ghost cf-btn-sm"
                  onClick={() => onSelectSourceLine(symbol.file_id, symbol.start_line)}
                >
                  Jump to definition
                </button>
              )}
            </div>
            <div className="cf-symbol-source-body">
              {sourceState.status === 'loading' && (
                <div className="cf-panel-body cf-skeleton-stack" role="status">
                  <div className="cf-skeleton cf-skeleton-line is-short" />
                  <div className="cf-skeleton cf-skeleton-line" />
                  <div className="cf-skeleton cf-skeleton-line is-medium" />
                </div>
              )}
              {sourceState.status === 'error' && (
                <div className="cf-panel-body">
                  <div className="cf-alert cf-alert-error">{sourceState.error}</div>
                </div>
              )}
              {sourceState.status === 'ready' && sourceState.data && !sourceState.data.content && (
                <div className="cf-panel-body">
                  <p className="cf-field-hint">Source content is unavailable for this file in the current index.</p>
                </div>
              )}
              {sourceState.status === 'ready' && sourceState.data && sourceState.data.content && (
                <Suspense fallback={<pre className="cf-pre-block">{sourceState.data.content}</pre>}>
                  <LazyCodeBlock
                    language={sourceState.data.language}
                    showLineNumbers
                    startingLineNumber={sourceState.data.start_line}
                    wrapLines
                    lineProps={(lineNumber) => {
                      const isTarget = lineNumber === sourceState.data.highlight_line;
                      return {
                        className: `cf-symbol-code-line ${isTarget ? 'is-highlighted' : ''}`,
                      };
                    }}
                    customStyle={{ margin: 0, padding: '10px 0', fontSize: '12px', lineHeight: 1.55, background: 'transparent' }}
                  >
                    {sourceState.data.content}
                  </LazyCodeBlock>
                </Suspense>
              )}
            </div>
          </div>
        </div>
      </section>

      <section className="cf-panel" aria-label="Static references">
        <div className="cf-panel-header">
          <h2 className="cf-panel-title">
            References{refData && refData.support_status === 'supported' ? ` (${refData.total_references})` : ''}
          </h2>
          {refData && refData.support_status !== 'supported' && (
            <span className="cf-badge">Unsupported</span>
          )}
        </div>

        <div className="cf-panel-body cf-stack" style={{ gap: 'var(--space-3)' }}>
          {refsState.status === 'loading' && (
            <div className="cf-skeleton-stack" role="status" aria-label="Loading symbol references">
              <div className="cf-skeleton cf-skeleton-row" />
              <div className="cf-skeleton cf-skeleton-row" />
            </div>
          )}

          {refsState.status === 'error' && (
            <div className="cf-alert cf-alert-error cf-alert-row" role="alert">
              <span>{refsState.error}</span>
              <button type="button" className="cf-btn cf-btn-secondary cf-btn-sm" onClick={onRetryRefs}>
                Retry
              </button>
            </div>
          )}

          {refData && refData.support_status !== 'supported' && (
            <div className="cf-alert cf-alert-info" role="status">
              {isJsTs
                ? 'Reference analysis is not available for JavaScript/TypeScript in this version.'
                : `Reference analysis is not available for ${symbol.language} in this version.`}
            </div>
          )}

          {refData && refData.support_status === 'supported' && (
            <>
              <div className="cf-tag-cloud">
                {Object.entries(refData.counts_by_classification || {}).map(([key, count]) => {
                  const meta = REF_CLASS_META[key] || { label: key, cls: '' };
                  return (
                    <span key={key} className={`cf-badge ${meta.cls}`}>
                      {meta.label} · {count}
                    </span>
                  );
                })}
              </div>

              {refData.truncated && (
                <div className="cf-alert cf-alert-warning" role="status">
                  Reference list was truncated to protect performance. Narrow your inspection in the Architecture Explorer.
                </div>
              )}

              {refData.total_references === 0 && (
                <div className="cf-empty">
                  <p className="cf-empty-title">No static references found</p>
                  <p>No additional references were detected outside the definition. Static analysis does not guarantee unused code.</p>
                </div>
              )}

              <ul className="cf-symbol-refs-list">
                {refData.references.map((ref, idx) => {
                  const meta = REF_CLASS_META[ref.classification] || { label: ref.classification, cls: '' };
                  const isActive = Boolean(
                    activeSourceTarget
                    && ref.file_id === activeSourceTarget.fileId
                    && ref.line === activeSourceTarget.line,
                  );
                  return (
                    <li key={`${ref.file_path}-${ref.line}-${ref.column ?? 0}-${idx}`}>
                      <button
                        type="button"
                        className={`cf-symbol-ref-btn ${isActive ? 'is-active' : ''}`}
                        disabled={!ref.file_id}
                        onClick={() => ref.file_id && onSelectSourceLine(ref.file_id, ref.line)}
                      >
                        <div className="cf-symbol-ref-top">
                          <span className="cf-symbol-ref-loc">
                            {ref.file_path}:{ref.line}{typeof ref.column === 'number' ? `:${ref.column}` : ''}
                          </span>
                          <span className={`cf-badge ${meta.cls}`}>{meta.label}</span>
                        </div>
                        {ref.context && (
                          <code className="cf-symbol-ref-code">{ref.context}</code>
                        )}
                        <span className="cf-symbol-ref-reason">{ref.reason}</span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            </>
          )}

          {refData && Array.isArray(refData.warnings) && refData.warnings.length > 0 && (
            <div className="cf-alert cf-alert-warning" role="note">
              <ul className="cf-impact-warnings" style={{ margin: 0, paddingLeft: 18 }}>
                {refData.warnings.map((w, idx) => (
                  <li key={idx}>{w}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
