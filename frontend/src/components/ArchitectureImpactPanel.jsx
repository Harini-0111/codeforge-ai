import { FileCodeIcon } from './Icons';

const DEPTH_OPTIONS = [1, 2, 3, 4, 5];

function ImpactPathLine({ path }) {
  if (!Array.isArray(path) || path.length === 0) return null;
  return (
    <div className="cf-impact-path" title={path.join(' → ')}>
      {path.map((segment, idx) => (
        <span key={`${segment}-${idx}`} className="cf-impact-path-seg">
          {idx > 0 && <span className="cf-impact-path-arrow" aria-hidden="true">→</span>}
          <span>{segment}</span>
        </span>
      ))}
    </div>
  );
}

export default function ArchitectureImpactPanel({
  filePath,
  depth,
  onDepthChange,
  impactState,
  onRunImpact,
  onClearImpact,
  onSelectFile,
}) {
  const { status, data, error } = impactState;
  const isLoading = status === 'loading';

  const connectedTests = data
    ? data.related_tests.filter((t) => t.match_type === 'dependency_connected')
    : [];
  const namingTests = data
    ? data.related_tests.filter((t) => t.match_type === 'naming_candidate')
    : [];

  return (
    <section className="cf-panel cf-impact-panel" aria-label="Change impact analysis">
      <div className="cf-panel-header">
        <div className="cf-title-group">
          <FileCodeIcon size={15} />
          <h2 className="cf-panel-title">
            Change impact {filePath ? `· ${filePath}` : ''}
          </h2>
        </div>

        <div className="cf-inline-actions">
          <label htmlFor="impactDepth" className="cf-sr-only">Traversal depth</label>
          <select
            id="impactDepth"
            className="cf-select cf-select-compact"
            value={depth}
            onChange={(e) => onDepthChange(Number(e.target.value))}
            disabled={isLoading}
          >
            {DEPTH_OPTIONS.map((d) => (
              <option key={d} value={d}>Depth {d}</option>
            ))}
          </select>
          <button
            type="button"
            className="cf-btn cf-btn-secondary cf-btn-sm"
            onClick={onRunImpact}
            disabled={isLoading}
          >
            {isLoading ? 'Analyzing...' : data ? 'Refresh' : 'Analyze'}
          </button>
          <button
            type="button"
            className="cf-btn cf-btn-ghost cf-btn-sm"
            onClick={onClearImpact}
          >
            Back to graph view
          </button>
        </div>
      </div>

      <div className="cf-panel-body cf-stack" style={{ gap: 'var(--space-4)' }}>
        {isLoading && (
          <div className="cf-skeleton-stack" role="status" aria-label="Analyzing change impact">
            <div className="cf-alert cf-alert-info">Traversing reverse dependency edges (BFS)...</div>
            <div className="cf-skeleton cf-skeleton-row" />
            <div className="cf-skeleton cf-skeleton-row" />
          </div>
        )}

        {status === 'error' && (
          <div className="cf-alert cf-alert-error cf-alert-row" role="alert">
            <span>{error}</span>
            <button
              type="button"
              className="cf-btn cf-btn-secondary cf-btn-sm"
              onClick={onRunImpact}
            >
              Retry
            </button>
          </div>
        )}

        {status === 'ready' && data && (
          <>
            <div className="cf-impact-summary" aria-label="Impact summary counts">
              <div className="cf-impact-stat">
                <span className="cf-stat-label">Direct dependents</span>
                <span className="cf-stat-value is-direct">{data.summary.direct_dependents_count}</span>
                <span className="cf-stat-meta">Distance 1 importers</span>
              </div>
              <div className="cf-impact-stat">
                <span className="cf-stat-label">Indirect dependents</span>
                <span className="cf-stat-value is-indirect">{data.summary.indirect_dependents_count}</span>
                <span className="cf-stat-meta">Distance 2–{data.requested_depth}</span>
              </div>
              <div className="cf-impact-stat">
                <span className="cf-stat-label">Connected tests</span>
                <span className="cf-stat-value is-test">{data.summary.dependency_connected_tests_count}</span>
                <span className="cf-stat-meta">
                  {data.summary.naming_candidate_tests_count > 0
                    ? `+ ${data.summary.naming_candidate_tests_count} naming match${data.summary.naming_candidate_tests_count === 1 ? '' : 'es'}`
                    : 'No naming-only matches'}
                </span>
              </div>
              <div className="cf-impact-stat">
                <span className="cf-stat-label">Max depth observed</span>
                <span className="cf-stat-value">{data.summary.max_observed_depth}</span>
                <span className="cf-stat-meta">
                  {data.summary.graph_total_files} files · {data.summary.graph_total_edges} edges scanned
                </span>
              </div>
            </div>

            {data.truncated && (
              <div className="cf-alert cf-alert-warning" role="status">
                Impact results were truncated to the closest files. Narrow the depth or inspect the repository graph directly.
              </div>
            )}

            {data.summary.total_dependents_count === 0 ? (
              <div className="cf-empty cf-impact-empty">
                <p className="cf-empty-title">No static reverse dependents found</p>
                <p>
                  No indexed files import <span className="cf-input-mono">{data.selected_file.file_path}</span> within depth {data.requested_depth}.
                  Absence of dependents does not guarantee a change is safe.
                </p>
              </div>
            ) : (
              <div className="cf-arch-symbol-grid">
                <div className="cf-mini-card cf-impact-card-direct">
                  <h4>Direct dependents ({data.direct_dependents.length})</h4>
                  {data.direct_dependents.length === 0 ? (
                    <span className="cf-field-hint">None found</span>
                  ) : (
                    <ul className="cf-impact-list">
                      {data.direct_dependents.map((dep) => (
                        <li key={dep.file_id}>
                          <button
                            type="button"
                            className="cf-arch-dep-btn"
                            onClick={() => onSelectFile(dep.file_id)}
                          >
                            <span className="cf-impact-item-main">
                              <span className="cf-impact-file">{dep.file_path}</span>
                              <span className="cf-impact-meta-row">
                                <span className="cf-badge cf-impact-badge-direct">d=1</span>
                                {dep.is_test && <span className="cf-badge cf-badge-success">test</span>}
                                <span className="cf-editor-meta">{dep.file_role}</span>
                              </span>
                            </span>
                            <span aria-hidden="true">→</span>
                          </button>
                          <ImpactPathLine path={dep.path} />
                        </li>
                      ))}
                    </ul>
                  )}
                </div>

                <div className="cf-mini-card cf-impact-card-indirect">
                  <h4>Indirect dependents ({data.indirect_dependents.length})</h4>
                  {data.indirect_dependents.length === 0 ? (
                    <span className="cf-field-hint">None within depth {data.requested_depth}</span>
                  ) : (
                    <ul className="cf-impact-list">
                      {data.indirect_dependents.map((dep) => (
                        <li key={dep.file_id}>
                          <button
                            type="button"
                            className="cf-arch-dep-btn"
                            onClick={() => onSelectFile(dep.file_id)}
                          >
                            <span className="cf-impact-item-main">
                              <span className="cf-impact-file">{dep.file_path}</span>
                              <span className="cf-impact-meta-row">
                                <span className="cf-badge cf-impact-badge-indirect">d={dep.distance}</span>
                                {dep.is_test && <span className="cf-badge cf-badge-success">test</span>}
                                <span className="cf-editor-meta">{dep.file_role}</span>
                              </span>
                            </span>
                            <span aria-hidden="true">→</span>
                          </button>
                          <ImpactPathLine path={dep.path} />
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </div>
            )}

            {(connectedTests.length > 0 || namingTests.length > 0) && (
              <div className="cf-mini-card">
                <h4>Potentially relevant tests ({connectedTests.length + namingTests.length})</h4>
                <ul className="cf-impact-list">
                  {connectedTests.map((t) => (
                    <li key={`conn-${t.file_id}`}>
                      <button
                        type="button"
                        className="cf-arch-dep-btn"
                        onClick={() => onSelectFile(t.file_id)}
                      >
                        <span className="cf-impact-item-main">
                          <span className="cf-impact-file">{t.file_path}</span>
                          <span className="cf-impact-meta-row">
                            <span className="cf-badge cf-badge-success">Dependency-connected</span>
                            <span className="cf-editor-meta">d={t.distance}</span>
                          </span>
                        </span>
                        <span aria-hidden="true">→</span>
                      </button>
                      <ImpactPathLine path={t.path} />
                    </li>
                  ))}
                  {namingTests.map((t) => (
                    <li key={`name-${t.file_id}`}>
                      <button
                        type="button"
                        className="cf-arch-dep-btn"
                        onClick={() => onSelectFile(t.file_id)}
                      >
                        <span className="cf-impact-item-main">
                          <span className="cf-impact-file">{t.file_path}</span>
                          <span className="cf-impact-meta-row">
                            <span className="cf-badge">Naming match only</span>
                            <span className="cf-editor-meta">No static import confirmed</span>
                          </span>
                        </span>
                        <span aria-hidden="true">→</span>
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <div className="cf-impact-coverage">
              <div className="cf-tag-cloud">
                <span className="cf-badge">Python AST · {data.coverage.python_ast_files}</span>
                <span className="cf-badge">Conservative JS/TS · {data.coverage.js_conservative_files}</span>
                <span className="cf-badge">Metadata only · {data.coverage.metadata_only_files}</span>
                {data.coverage.partial_or_error_files > 0 && (
                  <span className="cf-badge cf-impact-badge-direct">
                    Partial / error · {data.coverage.partial_or_error_files}
                  </span>
                )}
                {data.coverage.total_unresolved_imports > 0 && (
                  <span className="cf-badge">
                    Unresolved imports · {data.coverage.total_unresolved_imports}
                  </span>
                )}
              </div>
              {data.warnings.length > 0 && (
                <div className="cf-alert cf-alert-warning" role="note">
                  <ul className="cf-impact-warnings">
                    {data.warnings.map((w, idx) => (
                      <li key={idx}>{w}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          </>
        )}
      </div>
    </section>
  );
}
