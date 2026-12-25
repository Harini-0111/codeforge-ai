import { lazy, Suspense, useMemo, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { RefreshIcon } from './Icons';
import {
  buildSnippet,
  formatSourceLabel,
  formatSourceTypeBadge,
  formatTimestamp,
} from '../utils/format';

const LazyCodeBlock = lazy(() => import('./CodeBlock'));

export default function HistoryWorkspace({
  history,
  isHistoryLoading,
  historyError,
  projectHistory,
  isProjectHistoryLoading,
  projectHistoryError,
  onOpenReview,
  onSelectProject,
  onRefreshReviews,
  onRefreshProjects,
}) {
  const [tab, setTab] = useState('reviews');
  const [filterText, setFilterText] = useState('');
  const [selectedReviewId, setSelectedReviewId] = useState(null);
  const [selectedProjectId, setSelectedProjectId] = useState(null);

  const normalizedFilter = filterText.trim().toLowerCase();

  const filteredReviews = useMemo(() => {
    if (!normalizedFilter) {
      return history;
    }
    return history.filter((item) => {
      const haystack = `${item.id} ${item.language || ''} ${item.code || ''} ${item.review || ''}`.toLowerCase();
      return haystack.includes(normalizedFilter);
    });
  }, [history, normalizedFilter]);

  const filteredProjects = useMemo(() => {
    if (!normalizedFilter) {
      return projectHistory;
    }
    return projectHistory.filter((item) => {
      const haystack = `${item.project_name || ''} ${item.source_type || ''} ${item.source_locator || ''} ${item.source_ref || ''}`.toLowerCase();
      return haystack.includes(normalizedFilter);
    });
  }, [projectHistory, normalizedFilter]);

  const selectedReview =
    filteredReviews.find((item) => item.id === selectedReviewId) || filteredReviews[0] || null;
  const selectedProject =
    filteredProjects.find((item) => item.id === selectedProjectId) || filteredProjects[0] || null;

  return (
    <div className="cf-stack">
      <div className="cf-panel">
        <div className="cf-panel-header">
          <div className="cf-tabs" role="tablist" aria-label="History type">
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'reviews'}
              className={`cf-tab ${tab === 'reviews' ? 'is-active' : ''}`}
              onClick={() => setTab('reviews')}
            >
              Code Reviews ({history.length})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'projects'}
              className={`cf-tab ${tab === 'projects' ? 'is-active' : ''}`}
              onClick={() => setTab('projects')}
            >
              Project Analyses ({projectHistory.length})
            </button>
          </div>
          <div className="cf-history-controls">
            <label htmlFor="historyFilter" className="cf-sr-only">
              Filter loaded history records
            </label>
            <input
              id="historyFilter"
              type="search"
              className="cf-input"
              value={filterText}
              onChange={(event) => setFilterText(event.target.value)}
              placeholder="Filter loaded records..."
              aria-label="Filter loaded history records"
            />
            <button
              type="button"
              className="cf-btn cf-btn-secondary cf-btn-sm"
              onClick={tab === 'reviews' ? onRefreshReviews : onRefreshProjects}
              disabled={tab === 'reviews' ? isHistoryLoading : isProjectHistoryLoading}
              aria-label="Refresh history"
            >
              <RefreshIcon size={13} />
              <span>Refresh</span>
            </button>
          </div>
        </div>
      </div>

      {tab === 'reviews' && (
        <div className="cf-history-grid">
          <section className="cf-panel" aria-label="Code review history list">
            <div className="cf-panel-body cf-history-scroll">
              {isHistoryLoading && (
                <div className="cf-skeleton-stack" role="status" aria-label="Loading review history">
                  <div className="cf-skeleton cf-skeleton-row" />
                  <div className="cf-skeleton cf-skeleton-row" />
                  <div className="cf-skeleton cf-skeleton-row" />
                </div>
              )}
              {historyError && <div className="cf-alert cf-alert-error" role="alert">{historyError}</div>}
              {!isHistoryLoading && !historyError && filteredReviews.length === 0 && (
                <div className="cf-empty">
                  <p className="cf-empty-title">No matching reviews</p>
                  <p>Filters apply only to loaded history records.</p>
                </div>
              )}
              {!isHistoryLoading && filteredReviews.length > 0 && (
                <ul className="cf-list">
                  {filteredReviews.map((item) => (
                    <li key={item.id}>
                      <button
                        type="button"
                        className={`cf-list-btn ${selectedReview?.id === item.id ? 'is-selected' : ''}`}
                        onClick={() => setSelectedReviewId(item.id)}
                      >
                        <div className="cf-list-top">
                          <span className="cf-list-title">Review #{item.id}</span>
                          <span className="cf-badge cf-badge-accent">{item.language || 'unknown'}</span>
                        </div>
                        <span className="cf-list-meta">{formatTimestamp(item.created_at)}</span>
                        <span className="cf-list-snippet">{buildSnippet(item.code)}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </section>

          <section className="cf-panel" aria-label="Selected code review details">
            <div className="cf-panel-header">
              <h2 className="cf-panel-title">
                {selectedReview ? `Review #${selectedReview.id}` : 'Review details'}
              </h2>
              {selectedReview && (
                <button
                  type="button"
                  className="cf-btn cf-btn-primary cf-btn-sm"
                  onClick={() => onOpenReview(selectedReview)}
                >
                  Open in Code Review
                </button>
              )}
            </div>
            <div className="cf-panel-body cf-stack">
              {!selectedReview ? (
                <div className="cf-empty">
                  <p>Select a review from the list to inspect its details.</p>
                </div>
              ) : (
                <>
                  <div className="cf-repo-meta-grid">
                    <span><strong>Language:</strong> {selectedReview.language || 'unknown'}</span>
                    <span><strong>Created:</strong> {formatTimestamp(selectedReview.created_at)}</span>
                  </div>
                  <div>
                    <p className="cf-label">Submitted code</p>
                    <pre className="cf-pre-block">{selectedReview.code}</pre>
                  </div>
                  <div>
                    <p className="cf-label">Review output</p>
                    <div className="cf-markdown-box cf-markdown">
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
                        {selectedReview.review || 'No review content returned.'}
                      </ReactMarkdown>
                    </div>
                  </div>
                </>
              )}
            </div>
          </section>
        </div>
      )}

      {tab === 'projects' && (
        <div className="cf-history-grid">
          <section className="cf-panel" aria-label="Project analysis history list">
            <div className="cf-panel-body cf-history-scroll">
              {isProjectHistoryLoading && (
                <div className="cf-skeleton-stack" role="status" aria-label="Loading project analyses">
                  <div className="cf-skeleton cf-skeleton-row" />
                  <div className="cf-skeleton cf-skeleton-row" />
                </div>
              )}
              {projectHistoryError && <div className="cf-alert cf-alert-error" role="alert">{projectHistoryError}</div>}
              {!isProjectHistoryLoading && !projectHistoryError && filteredProjects.length === 0 && (
                <div className="cf-empty">
                  <p className="cf-empty-title">No matching project analyses</p>
                  <p>Filters apply only to loaded history records.</p>
                </div>
              )}
              {!isProjectHistoryLoading && filteredProjects.length > 0 && (
                <ul className="cf-list">
                  {filteredProjects.map((item) => (
                    <li key={item.id}>
                      <button
                        type="button"
                        className={`cf-list-btn ${selectedProject?.id === item.id ? 'is-selected' : ''}`}
                        onClick={() => setSelectedProjectId(item.id)}
                      >
                        <div className="cf-list-top">
                          <span className="cf-list-title">{item.project_name}</span>
                          <span className="cf-badge">{formatSourceTypeBadge(item.source_type)}</span>
                        </div>
                        <span className="cf-list-meta">{formatTimestamp(item.created_at)}</span>
                        <span className="cf-list-snippet">{formatSourceLabel(item)}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </section>

          <section className="cf-panel" aria-label="Selected project analysis details">
            <div className="cf-panel-header">
              <h2 className="cf-panel-title">
                {selectedProject ? selectedProject.project_name : 'Analysis details'}
              </h2>
              {selectedProject && (
                <div className="cf-quick-actions">
                  <button
                    type="button"
                    className="cf-btn cf-btn-secondary cf-btn-sm"
                    onClick={() => onSelectProject(selectedProject.id, 'assistant')}
                  >
                    Open in Assistant
                  </button>
                  <button
                    type="button"
                    className="cf-btn cf-btn-primary cf-btn-sm"
                    onClick={() => onSelectProject(selectedProject.id, 'projects')}
                  >
                    Open in Projects
                  </button>
                </div>
              )}
            </div>
            <div className="cf-panel-body">
              {!selectedProject ? (
                <div className="cf-empty">
                  <p>Select a project analysis from the list to inspect its metadata.</p>
                </div>
              ) : (
                <div className="cf-repo-meta-grid">
                  <span><strong>Analysis ID:</strong> #{selectedProject.id}</span>
                  <span><strong>Source:</strong> {formatSourceTypeBadge(selectedProject.source_type)}</span>
                  <span><strong>Recorded:</strong> {formatTimestamp(selectedProject.created_at)}</span>
                  {selectedProject.source_ref && (
                    <span><strong>Ref:</strong> {selectedProject.source_ref}</span>
                  )}
                  {selectedProject.source_commit && (
                    <span><strong>Commit:</strong> {selectedProject.source_commit.substring(0, 7)}</span>
                  )}
                  {selectedProject.source_type === 'github' && selectedProject.source_locator && (
                    <span><strong>Repository:</strong> {selectedProject.source_locator}</span>
                  )}
                  {selectedProject.source_type === 'zip' && selectedProject.source_locator && (
                    <span><strong>Archive:</strong> {selectedProject.source_locator}</span>
                  )}
                </div>
              )}
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
