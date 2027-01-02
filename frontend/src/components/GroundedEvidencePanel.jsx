import { lazy, Suspense } from 'react';
import { FileCodeIcon, NetworkIcon, SymbolIcon } from './Icons';

const LazyCodeBlock = lazy(() => import('./CodeBlock'));

function formatRange(start, end) {
  if (typeof start !== 'number') {
    return null;
  }
  if (typeof end === 'number' && end > start) {
    return `L${start}–L${end}`;
  }
  return `L${start}`;
}

export default function GroundedEvidencePanel({
  analysisId,
  response,
  selectedFinding,
  evidenceDetailsState,
  onLoadEvidenceDetails,
  sourcePreviewState,
  onPreviewSource,
  onOpenInArchitecture,
  onOpenInSymbols,
}) {
  const summary = response?.evidence_summary || null;
  const loadedItems = evidenceDetailsState?.data?.evidence || [];
  const loadedById = new Map(loadedItems.map((item) => [item.id, item]));

  const citedIds = selectedFinding?.evidence_ids || [];
  const invalidIds = selectedFinding?.invalid_evidence_ids || [];

  const citedItems = citedIds
    .map((id) => ({ id, item: loadedById.get(id) || null }))
    .filter(Boolean);
  const otherItems = loadedItems.filter((item) => !citedIds.includes(item.id));

  const renderEvidenceCard = (item, isCited) => {
    const isCandidateTest = item.kind === 'candidate_test';
    const fileId = typeof item.metadata?.file_id === 'number' ? item.metadata.file_id : null;
    const symbolId = typeof item.metadata?.symbol_id === 'number' ? item.metadata.symbol_id : null;
    const range = formatRange(item.start_line, item.end_line);
    const canNavArch = Boolean(analysisId && fileId);
    const canNavSymbols = Boolean(analysisId && symbolId && onOpenInSymbols);

    return (
      <div key={item.id} className={`cf-gr-ev-card ${isCited ? 'is-cited' : ''}`}>
        <div className="cf-gr-badges">
          <span className="cf-gr-cite-chip">{item.id}</span>
          <span className="cf-gr-badge">{item.kind}</span>
          <span className="cf-gr-badge">{item.source}</span>
          {item.confidence && <span className="cf-gr-badge">{item.confidence}</span>}
          {isCited && <span className="cf-gr-badge cf-gr-gnd-repository_cited">Cited</span>}
        </div>

        {item.file_path && (
          <div className="cf-gr-ev-path">
            {item.file_path}
            {range ? `:${range}` : ''}
          </div>
        )}

        {item.retrieval_reason && <div className="cf-gr-hint">{item.retrieval_reason}</div>}

        {isCandidateTest && (
          <div className="cf-gr-hint" style={{ color: 'var(--warning-text)' }}>
            Potentially relevant tests. Not executed as part of this review.
            {item.metadata?.relationship ? ` (relationship: ${item.metadata.relationship})` : ''}
          </div>
        )}

        {item.content && <pre className="cf-gr-ev-pre">{item.content}</pre>}

        {(canNavArch || canNavSymbols) && (
          <div className="cf-inline-actions">
            {canNavArch && (
              <>
                <button
                  type="button"
                  className="cf-btn cf-btn-ghost cf-btn-sm"
                  onClick={() => onPreviewSource(fileId, item.start_line || 1)}
                >
                  <FileCodeIcon size={13} />
                  <span>Preview source</span>
                </button>
                <button
                  type="button"
                  className="cf-btn cf-btn-ghost cf-btn-sm"
                  onClick={() => onOpenInArchitecture(fileId, false)}
                >
                  <NetworkIcon size={13} />
                  <span>Architecture</span>
                </button>
                <button
                  type="button"
                  className="cf-btn cf-btn-ghost cf-btn-sm"
                  onClick={() => onOpenInArchitecture(fileId, true)}
                >
                  <span>Impact</span>
                </button>
              </>
            )}
            {canNavSymbols && (
              <button
                type="button"
                className="cf-btn cf-btn-ghost cf-btn-sm"
                onClick={() => onOpenInSymbols(item.metadata?.name || '')}
              >
                <SymbolIcon size={13} />
                <span>Symbols</span>
              </button>
            )}
          </div>
        )}
      </div>
    );
  };

  return (
    <section className="cf-panel" aria-labelledby="gr-evidence-heading">
      <div className="cf-panel-header">
        <h2 id="gr-evidence-heading" className="cf-panel-title">
          Evidence explorer
        </h2>
        {analysisId && response && summary?.repository_indexed && (
          <button
            type="button"
            className="cf-btn cf-btn-secondary cf-btn-sm"
            onClick={onLoadEvidenceDetails}
            disabled={evidenceDetailsState?.status === 'loading'}
          >
            {evidenceDetailsState?.status === 'loading'
              ? 'Loading context...'
              : loadedItems.length > 0
                ? 'Refresh context details'
                : 'Load evidence details'}
          </button>
        )}
      </div>

      <div className="cf-panel-body cf-stack" style={{ gap: 'var(--space-3)' }}>
        {!response ? (
          <p className="cf-gr-hint" style={{ margin: 0 }}>
            Run a review to inspect evidence summary metadata, citation status, and optional read-only context details.
          </p>
        ) : (
          <>
            {summary && (
              <div className="cf-gr-meta-grid">
                <div className="cf-gr-stat">
                  <span className="cf-gr-stat-label">Evidence items</span>
                  <span className="cf-gr-stat-value">{summary.evidence_count}</span>
                </div>
                <div className="cf-gr-stat">
                  <span className="cf-gr-stat-label">Path resolution</span>
                  <span className="cf-gr-stat-value">{summary.path_resolution_status}</span>
                </div>
                <div className="cf-gr-stat">
                  <span className="cf-gr-stat-label">Retrieval mode</span>
                  <span className="cf-gr-stat-value">{summary.retrieval_mode}</span>
                </div>
                <div className="cf-gr-stat">
                  <span className="cf-gr-stat-label">Context chars</span>
                  <span className="cf-gr-stat-value">
                    {summary.context_chars} / {summary.max_context_chars}
                  </span>
                </div>
                <div className="cf-gr-stat">
                  <span className="cf-gr-stat-label">Semantic calls</span>
                  <span className="cf-gr-stat-value">{summary.semantic_calls_made}</span>
                </div>
                <div className="cf-gr-stat">
                  <span className="cf-gr-stat-label">Truncated</span>
                  <span className="cf-gr-stat-value">
                    {summary.truncated
                      ? summary.truncation_reasons?.length > 0
                        ? summary.truncation_reasons.join(', ')
                        : 'yes'
                      : 'no'}
                  </span>
                </div>
              </div>
            )}

            {analysisId && summary?.resolved_file_id && (
              <div className="cf-inline-actions">
                <button
                  type="button"
                  className="cf-btn cf-btn-secondary cf-btn-sm"
                  onClick={() => onPreviewSource(summary.resolved_file_id, 1)}
                >
                  <FileCodeIcon size={13} />
                  <span>Preview resolved file</span>
                </button>
                <button
                  type="button"
                  className="cf-btn cf-btn-secondary cf-btn-sm"
                  onClick={() => onOpenInArchitecture(summary.resolved_file_id, false)}
                >
                  <NetworkIcon size={13} />
                  <span>Open in Architecture</span>
                </button>
                <button
                  type="button"
                  className="cf-btn cf-btn-secondary cf-btn-sm"
                  onClick={() => onOpenInArchitecture(summary.resolved_file_id, true)}
                >
                  <span>Change Impact</span>
                </button>
              </div>
            )}

            {selectedFinding && (
              <div className="cf-gr-summary-box">
                <div className="cf-gr-label">
                  Citations for {selectedFinding.finding_id}
                </div>
                <div className="cf-gr-badges">
                  {citedIds.length > 0 ? (
                    citedIds.map((id) => (
                      <span key={id} className="cf-gr-cite-chip">
                        {id}
                      </span>
                    ))
                  ) : (
                    <span className="cf-gr-hint">No valid citations</span>
                  )}
                  {invalidIds.map((id) => (
                    <span key={id} className="cf-gr-cite-chip is-invalid">
                      {id} (invalid)
                    </span>
                  ))}
                </div>
                {citedIds.length > 0 && loadedItems.length === 0 && (
                  <p className="cf-gr-hint" style={{ margin: 0 }}>
                    The grounded review response returns evidence summary counts and cited IDs.{' '}
                    {analysisId && summary?.repository_indexed
                      ? 'Click "Load evidence details" to fetch read-only Phase 8A context items.'
                      : 'Repository evidence details are unavailable in standalone or unindexed mode.'}
                  </p>
                )}
              </div>
            )}

            {evidenceDetailsState?.status === 'error' && (
              <div className="cf-alert cf-alert-error" role="alert">
                {evidenceDetailsState.error}
              </div>
            )}

            {summary?.counts_by_kind && Object.keys(summary.counts_by_kind).length > 0 && (
              <div className="cf-gr-badges" aria-label="Evidence counts by category">
                {Object.entries(summary.counts_by_kind).map(([kind, count]) => (
                  <span key={kind} className="cf-gr-badge">
                    {kind}: {count}
                  </span>
                ))}
              </div>
            )}

            {loadedItems.length > 0 && (
              <div className="cf-gr-evidence-list">
                {evidenceDetailsState?.usedLexicalFallbackNote && (
                  <p className="cf-gr-hint" style={{ margin: 0 }}>
                    Context details were loaded read-only in lexical mode (no external embedding calls).
                  </p>
                )}

                {citedItems.some((c) => c.item) && (
                  <>
                    <div className="cf-gr-label">Cited by {selectedFinding?.finding_id}</div>
                    {citedItems
                      .filter((c) => c.item)
                      .map((c) => renderEvidenceCard(c.item, true))}
                  </>
                )}

                {otherItems.length > 0 && (
                  <>
                    <div className="cf-gr-label">
                      {citedItems.some((c) => c.item)
                        ? 'Other evidence in loaded context'
                        : 'Loaded context evidence'}
                    </div>
                    {otherItems.map((item) => renderEvidenceCard(item, false))}
                  </>
                )}
              </div>
            )}

            {sourcePreviewState?.status === 'loading' && (
              <div className="cf-alert cf-alert-info" role="status">
                Loading source window...
              </div>
            )}

            {sourcePreviewState?.status === 'error' && (
              <div className="cf-alert cf-alert-error" role="alert">
                {sourcePreviewState.error}
              </div>
            )}

            {sourcePreviewState?.status === 'ready' && sourcePreviewState.data && (
              <div className="cf-gr-summary-box">
                <div className="cf-gr-label">
                  Source preview: {sourcePreviewState.data.file_path} (L
                  {sourcePreviewState.data.start_line}–L{sourcePreviewState.data.end_line})
                  {sourcePreviewState.data.truncated ? ' · truncated' : ''}
                </div>
                <Suspense
                  fallback={<pre className="cf-gr-ev-pre">{sourcePreviewState.data.content || ''}</pre>}
                >
                  <LazyCodeBlock
                    language={sourcePreviewState.data.language || undefined}
                    showLineNumbers
                    startingLineNumber={sourcePreviewState.data.start_line || 1}
                    wrapLongLines={false}
                    customStyle={{ margin: 0, maxHeight: '260px', fontSize: '12px' }}
                  >
                    {sourcePreviewState.data.content || ''}
                  </LazyCodeBlock>
                </Suspense>
              </div>
            )}
          </>
        )}
      </div>
    </section>
  );
}
