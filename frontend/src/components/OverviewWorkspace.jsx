import SpotlightCard from './SpotlightCard';
import {
  ArrowRightIcon,
  AssistantIcon,
  CodeIcon,
  FolderIcon,
} from './Icons';
import {
  buildSnippet,
  formatSourceLabel,
  formatSourceTypeBadge,
  formatTimestamp,
} from '../utils/format';

export default function OverviewWorkspace({
  history,
  projectHistory,
  activeAnalysis,
  isHistoryLoading,
  isProjectHistoryLoading,
  onNavigate,
  onSelectReview,
  onSelectProject,
}) {
  const recentReviews = history.slice(0, 4);
  const recentProjects = projectHistory.slice(0, 4);

  return (
    <div className="cf-stack">
      <SpotlightCard className="cf-panel cf-overview-accent">
        <section aria-labelledby="cf-overview-actions-title">
          <div className="cf-panel-header">
            <h2 id="cf-overview-actions-title" className="cf-panel-title">Workspace actions</h2>
          </div>
          <div className="cf-panel-body">
            <div className="cf-action-grid">
              <button
                type="button"
                className="cf-action-tile is-primary"
                onClick={() => onNavigate('review')}
              >
                <span className="cf-action-tile-icon" aria-hidden="true">
                  <CodeIcon size={15} />
                </span>
                <span className="cf-action-tile-title">New Code Review</span>
                <span className="cf-action-tile-desc">Paste a snippet for structured AI review feedback.</span>
              </button>
              <button
                type="button"
                className="cf-action-tile"
                onClick={() => onNavigate('projects')}
              >
                <span className="cf-action-tile-icon" aria-hidden="true">
                  <FolderIcon size={15} />
                </span>
                <span className="cf-action-tile-title">Analyze Project</span>
                <span className="cf-action-tile-desc">Scan a local folder, ZIP archive, or public GitHub repo.</span>
              </button>
              <button
                type="button"
                className="cf-action-tile"
                onClick={() => onNavigate('assistant')}
              >
                <span className="cf-action-tile-icon" aria-hidden="true">
                  <AssistantIcon size={15} />
                </span>
                <span className="cf-action-tile-title">Repository Assistant</span>
                <span className="cf-action-tile-desc">Index source files and ask evidence-grounded questions.</span>
              </button>
            </div>
          </div>
        </section>
      </SpotlightCard>

      <section className="cf-stats-row" aria-label="Loaded workspace counts">
        <div className="cf-panel cf-stat-card">
          <span className="cf-stat-label">Loaded code reviews</span>
          <span className="cf-stat-value">{isHistoryLoading ? '—' : history.length}</span>
          <span className="cf-stat-meta">Most recent records from backend history</span>
        </div>
        <div className="cf-panel cf-stat-card">
          <span className="cf-stat-label">Loaded project analyses</span>
          <span className="cf-stat-value">{isProjectHistoryLoading ? '—' : projectHistory.length}</span>
          <span className="cf-stat-meta">Local, ZIP, and GitHub sources</span>
        </div>
        {activeAnalysis ? (
          <button
            type="button"
            className="cf-panel cf-stat-card cf-stat-card-interactive"
            onClick={() => onNavigate('assistant')}
          >
            <span className="cf-stat-label">Selected repository</span>
            <span className="cf-stat-value cf-stat-value-sm">{activeAnalysis.project_name}</span>
            <span className="cf-stat-meta">
              {formatSourceTypeBadge(activeAnalysis.source_type)} · Open in Assistant
            </span>
          </button>
        ) : (
          <div className="cf-panel cf-stat-card">
            <span className="cf-stat-label">Selected repository</span>
            <span className="cf-stat-value cf-stat-value-sm">None selected</span>
            <span className="cf-stat-meta">Open Projects to analyze or select one</span>
          </div>
        )}
      </section>

      <div className="cf-overview-grid">
        <section className="cf-panel" aria-labelledby="cf-recent-reviews-title">
          <div className="cf-panel-header">
            <h2 id="cf-recent-reviews-title" className="cf-panel-title">Recent code reviews</h2>
            <button
              type="button"
              className="cf-btn cf-btn-ghost cf-btn-sm"
              onClick={() => onNavigate('history')}
            >
              <span>View history</span>
              <ArrowRightIcon size={13} />
            </button>
          </div>
          <div className="cf-panel-body">
            {isHistoryLoading && (
              <div className="cf-skeleton-stack" role="status" aria-label="Loading recent reviews">
                <div className="cf-skeleton cf-skeleton-row" />
                <div className="cf-skeleton cf-skeleton-row" />
              </div>
            )}
            {!isHistoryLoading && recentReviews.length === 0 && (
              <div className="cf-empty">
                <p className="cf-empty-title">No code reviews yet</p>
                <p>Run your first snippet review to see it saved here.</p>
              </div>
            )}
            {!isHistoryLoading && recentReviews.length > 0 && (
              <ul className="cf-list">
                {recentReviews.map((item) => (
                  <li key={item.id}>
                    <button
                      type="button"
                      className="cf-list-btn"
                      onClick={() => onSelectReview(item)}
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

        <section className="cf-panel" aria-labelledby="cf-recent-projects-title">
          <div className="cf-panel-header">
            <h2 id="cf-recent-projects-title" className="cf-panel-title">Recent project analyses</h2>
            <button
              type="button"
              className="cf-btn cf-btn-ghost cf-btn-sm"
              onClick={() => onNavigate('projects')}
            >
              <span>Open Projects</span>
              <ArrowRightIcon size={13} />
            </button>
          </div>
          <div className="cf-panel-body">
            {isProjectHistoryLoading && (
              <div className="cf-skeleton-stack" role="status" aria-label="Loading recent analyses">
                <div className="cf-skeleton cf-skeleton-row" />
                <div className="cf-skeleton cf-skeleton-row" />
              </div>
            )}
            {!isProjectHistoryLoading && recentProjects.length === 0 && (
              <div className="cf-empty">
                <p className="cf-empty-title">No project analyses yet</p>
                <p>Analyze a local folder, ZIP archive, or public GitHub repository.</p>
              </div>
            )}
            {!isProjectHistoryLoading && recentProjects.length > 0 && (
              <ul className="cf-list">
                {recentProjects.map((item) => (
                  <li key={item.id}>
                    <button
                      type="button"
                      className="cf-list-btn"
                      onClick={() => onSelectProject(item.id, 'projects')}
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
      </div>
    </div>
  );
}
