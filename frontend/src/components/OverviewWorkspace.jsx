import SpotlightCard from './SpotlightCard';
import {
  ArrowRightIcon,
  AssistantIcon,
  CodeIcon,
  FolderIcon,
  SparkIcon,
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
      <section className="cf-hero" aria-labelledby="cf-hero-heading">
        <span className="cf-hero-eyebrow">
          <SparkIcon size={12} />
          <span>Codebase intelligence · Local studio</span>
        </span>
        <h2 id="cf-hero-heading" className="cf-hero-title">
          Understand and review any repository with verified source evidence.
        </h2>
        <p className="cf-hero-subtitle">
          Scan local directories, ZIP archives, or public GitHub repos, inspect real structural maps, and ask grounded questions backed directly by indexed code chunks.
        </p>
        <div className="cf-hero-actions">
          <button
            type="button"
            className="cf-btn cf-btn-primary"
            onClick={() => onNavigate('review')}
          >
            <CodeIcon size={15} />
            <span>New Code Review</span>
          </button>
          <button
            type="button"
            className="cf-btn cf-btn-secondary"
            onClick={() => onNavigate('projects')}
          >
            <FolderIcon size={15} />
            <span>Analyze Project</span>
          </button>
          <button
            type="button"
            className="cf-btn cf-btn-ghost"
            onClick={() => onNavigate('assistant')}
          >
            <span>Open Assistant</span>
            <ArrowRightIcon size={14} />
          </button>
        </div>
      </section>

      <section className="cf-metrics-strip" aria-label="Loaded workspace counts">
        <div className="cf-metric-cell">
          <span className="cf-stat-label">Loaded code reviews</span>
          <span className="cf-stat-value">{isHistoryLoading ? '—' : history.length}</span>
          <span className="cf-stat-meta">Saved in local SQLite history</span>
        </div>
        <div className="cf-metric-cell">
          <span className="cf-stat-label">Loaded project analyses</span>
          <span className="cf-stat-value">{isProjectHistoryLoading ? '—' : projectHistory.length}</span>
          <span className="cf-stat-meta">Local, ZIP, and GitHub sources</span>
        </div>
        {activeAnalysis ? (
          <button
            type="button"
            className="cf-metric-cell cf-metric-cell-btn"
            onClick={() => onNavigate('assistant')}
          >
            <span className="cf-stat-label">Selected repository</span>
            <span className="cf-stat-value cf-stat-value-sm">{activeAnalysis.project_name}</span>
            <span className="cf-stat-meta">
              {formatSourceTypeBadge(activeAnalysis.source_type)} · Open in Assistant
            </span>
          </button>
        ) : (
          <div className="cf-metric-cell">
            <span className="cf-stat-label">Selected repository</span>
            <span className="cf-stat-value cf-stat-value-sm">None selected</span>
            <span className="cf-stat-meta">Open Projects to analyze or select one</span>
          </div>
        )}
      </section>

      <section className="cf-action-grid" aria-label="Workspace actions">
        <SpotlightCard className="cf-panel">
          <button
            type="button"
            className="cf-action-tile is-primary"
            onClick={() => onNavigate('review')}
          >
            <div className="cf-action-tile-top">
              <span className="cf-action-tile-icon" aria-hidden="true">
                <CodeIcon size={16} />
              </span>
              <ArrowRightIcon size={14} className="cf-action-tile-arrow" />
            </div>
            <span className="cf-action-tile-title">Code Review Studio</span>
            <span className="cf-action-tile-desc">
              Split-pane snippet editor with language selection, shortcut execution, and syntax-highlighted feedback.
            </span>
          </button>
        </SpotlightCard>

        <SpotlightCard className="cf-panel">
          <button
            type="button"
            className="cf-action-tile"
            onClick={() => onNavigate('projects')}
          >
            <div className="cf-action-tile-top">
              <span className="cf-action-tile-icon" aria-hidden="true">
                <FolderIcon size={16} />
              </span>
              <ArrowRightIcon size={14} className="cf-action-tile-arrow" />
            </div>
            <span className="cf-action-tile-title">Repository Intelligence</span>
            <span className="cf-action-tile-desc">
              Scan local folders, ZIP uploads, or public GitHub URLs into structured project maps and reviews.
            </span>
          </button>
        </SpotlightCard>

        <SpotlightCard className="cf-panel">
          <button
            type="button"
            className="cf-action-tile"
            onClick={() => onNavigate('assistant')}
          >
            <div className="cf-action-tile-top">
              <span className="cf-action-tile-icon" aria-hidden="true">
                <AssistantIcon size={16} />
              </span>
              <ArrowRightIcon size={14} className="cf-action-tile-arrow" />
            </div>
            <span className="cf-action-tile-title">Grounded Assistant</span>
            <span className="cf-action-tile-desc">
              Index source chunks locally and inspect exact line-numbered evidence behind every answer.
            </span>
          </button>
        </SpotlightCard>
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
                <span className="cf-empty-icon" aria-hidden="true">
                  <CodeIcon size={18} />
                </span>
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
                <span className="cf-empty-icon" aria-hidden="true">
                  <FolderIcon size={18} />
                </span>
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
