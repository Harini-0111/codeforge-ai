import RepositoryAssistant from './RepositoryAssistant';
import {
  formatSourceLabel,
  formatSourceTypeBadge,
  formatTimestamp,
} from '../utils/format';

export default function AssistantWorkspace({
  activeAnalysis,
  projectHistory,
  isProjectHistoryLoading,
  apiBaseUrl,
  onSelectProject,
  onOpenProjects,
}) {
  if (!activeAnalysis) {
    return (
      <div className="cf-stack">
        <section className="cf-panel" aria-labelledby="cf-select-repo-title">
          <div className="cf-panel-header">
            <h2 id="cf-select-repo-title" className="cf-panel-title">Select a repository</h2>
            <button
              type="button"
              className="cf-btn cf-btn-primary cf-btn-sm"
              onClick={onOpenProjects}
            >
              Analyze new repository
            </button>
          </div>
          <div className="cf-panel-body">
            {isProjectHistoryLoading && (
              <div className="cf-skeleton-stack" role="status" aria-label="Loading analyzed repositories">
                <div className="cf-skeleton cf-skeleton-row" />
                <div className="cf-skeleton cf-skeleton-row" />
              </div>
            )}
            {!isProjectHistoryLoading && projectHistory.length === 0 && (
              <div className="cf-empty">
                <p className="cf-empty-title">No analyzed repositories available</p>
                <p>Analyze a local project, ZIP archive, or public GitHub repository first to ask evidence-grounded questions.</p>
              </div>
            )}
            {!isProjectHistoryLoading && projectHistory.length > 0 && (
              <>
                <p className="cf-field-hint cf-panel-hint-top">
                  Choose a saved project analysis to check its index status and ask evidence-grounded questions.
                </p>
                <ul className="cf-list">
                  {projectHistory.map((item) => (
                    <li key={item.id}>
                      <button
                        type="button"
                        className="cf-list-btn"
                        onClick={() => onSelectProject(item.id, 'assistant')}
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
              </>
            )}
          </div>
        </section>
      </div>
    );
  }

  return (
    <div className="cf-stack">
      <section className="cf-panel">
        <div className="cf-panel-header">
          <div className="cf-title-group">
            <span className="cf-panel-title">{activeAnalysis.project_name}</span>
            <span className="cf-badge cf-badge-accent">
              {formatSourceTypeBadge(activeAnalysis.source_type)}
            </span>
            {activeAnalysis.source_commit && (
              <span className="cf-badge cf-input-mono">
                {activeAnalysis.source_commit.substring(0, 7)}
              </span>
            )}
          </div>
          <button
            type="button"
            className="cf-btn cf-btn-secondary cf-btn-sm"
            onClick={onOpenProjects}
          >
            Change repository
          </button>
        </div>
      </section>

      <RepositoryAssistant
        key={`assistant-${activeAnalysis.id}`}
        analysis={activeAnalysis}
        apiBaseUrl={apiBaseUrl}
      />
    </div>
  );
}
