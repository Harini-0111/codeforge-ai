import { useState } from 'react';
import { AssistantIcon, FileCodeIcon, FolderIcon } from './Icons';
import RepositoryAssistant from './RepositoryAssistant';
import {
  formatConfidence,
  formatSourceTypeBadge,
} from '../utils/format';

const SOURCE_TABS = [
  { id: 'local', label: 'Local project' },
  { id: 'zip', label: 'ZIP upload' },
  { id: 'github', label: 'GitHub repository' },
];

export default function ProjectsWorkspace({
  projectPath,
  onProjectPathChange,
  projectZip,
  onProjectZipChange,
  githubUrl,
  onGithubUrlChange,
  githubRef,
  onGithubRefChange,
  isProjectLoading,
  projectError,
  zipError,
  githubError,
  onProjectScan,
  onZipUpload,
  onGithubAnalysis,
  projectScan,
  projectReview,
  projectReviewRaw,
  repositoryMetadata,
  activeAnalysis,
  apiBaseUrl,
  onOpenAssistant,
}) {
  const [sourceTab, setSourceTab] = useState('local');

  const renderReviewSection = (title, items) => {
    if (!items || items.length === 0) {
      return null;
    }
    return (
      <div className="cf-review-section">
        <h4>{title}</h4>
        <ul>
          {items.map((item, index) => (
            <li key={`${title}-${index}`}>
              <p>{item.statement}</p>
              {item.evidence && item.evidence.length > 0 && (
                <div className="cf-evidence">Evidence: {item.evidence.join(', ')}</div>
              )}
            </li>
          ))}
        </ul>
      </div>
    );
  };

  return (
    <div className="cf-stack">
      <section className="cf-panel" aria-labelledby="cf-project-source-heading">
        <div className="cf-panel-header">
          <h2 id="cf-project-source-heading" className="cf-panel-title">Analyze a repository</h2>
          <div className="cf-tabs" role="tablist" aria-label="Project source type">
            {SOURCE_TABS.map((tab) => (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={sourceTab === tab.id}
                className={`cf-tab ${sourceTab === tab.id ? 'is-active' : ''}`}
                onClick={() => setSourceTab(tab.id)}
              >
                {tab.label}
              </button>
            ))}
          </div>
        </div>

        <div className="cf-panel-body">
          {sourceTab === 'local' && (
            <form className="cf-form-stack" onSubmit={onProjectScan}>
              <div>
                <label htmlFor="projectPath" className="cf-label">
                  Local project path
                </label>
                <div className="cf-form-row">
                  <input
                    id="projectPath"
                    type="text"
                    className="cf-input cf-input-mono"
                    value={projectPath}
                    onChange={(event) => onProjectPathChange(event.target.value)}
                    placeholder="."
                    disabled={isProjectLoading}
                  />
                  <button
                    type="submit"
                    className="cf-btn cf-btn-primary"
                    disabled={isProjectLoading}
                  >
                    {isProjectLoading ? 'Analyzing...' : 'Scan Project'}
                  </button>
                </div>
                <p className="cf-field-hint">
                  Relative paths within the repository root, such as <code>.</code>, <code>backend</code>, or <code>frontend</code>.
                </p>
              </div>
              {projectError && (
                <div className="cf-alert cf-alert-error" role="alert">
                  {projectError}
                </div>
              )}
            </form>
          )}

          {sourceTab === 'zip' && (
            <form className="cf-form-stack" onSubmit={onZipUpload}>
              <div>
                <label htmlFor="projectZip" className="cf-label">
                  ZIP archive
                </label>
                <div className="cf-file-zone">
                  <div className="cf-form-row">
                    <input
                      id="projectZip"
                      type="file"
                      accept=".zip"
                      className="cf-file-input"
                      onChange={(event) => onProjectZipChange(event.target.files?.[0] || null)}
                      disabled={isProjectLoading}
                    />
                    <button
                      type="submit"
                      className="cf-btn cf-btn-primary"
                      disabled={isProjectLoading}
                    >
                      {isProjectLoading ? 'Uploading...' : 'Upload & Analyze'}
                    </button>
                  </div>
                  <p className="cf-field-hint" style={{ marginTop: 0 }}>
                    {projectZip
                      ? `Selected: ${projectZip.name} (${Math.max(1, Math.round(projectZip.size / 1024))} KB). `
                      : ''}
                    Only <code>.zip</code> archives are supported. Extraction enforces file-count, size, and path safety limits.
                  </p>
                </div>
              </div>
              {zipError && (
                <div className="cf-alert cf-alert-error" role="alert">
                  {zipError}
                </div>
              )}
            </form>
          )}

          {sourceTab === 'github' && (
            <form className="cf-form-stack" onSubmit={onGithubAnalysis}>
              <div>
                <label htmlFor="githubUrl" className="cf-label">
                  Public GitHub repository URL
                </label>
                <input
                  id="githubUrl"
                  type="url"
                  className="cf-input cf-input-mono"
                  value={githubUrl}
                  onChange={(event) => onGithubUrlChange(event.target.value)}
                  placeholder="https://github.com/owner/repository"
                  disabled={isProjectLoading}
                />
              </div>
              <div>
                <label htmlFor="githubRef" className="cf-label">
                  Branch or tag ref (optional)
                </label>
                <div className="cf-form-row">
                  <input
                    id="githubRef"
                    type="text"
                    className="cf-input cf-input-mono"
                    value={githubRef}
                    onChange={(event) => onGithubRefChange(event.target.value)}
                    placeholder="Uses the repository default branch"
                    disabled={isProjectLoading}
                  />
                  <button
                    type="submit"
                    className="cf-btn cf-btn-primary"
                    disabled={isProjectLoading}
                  >
                    {isProjectLoading ? 'Analyzing...' : 'Analyze GitHub'}
                  </button>
                </div>
              </div>
              {githubError && (
                <div className="cf-alert cf-alert-error" role="alert">
                  {githubError}
                </div>
              )}
            </form>
          )}

          {isProjectLoading && (
            <div className="cf-skeleton-stack cf-alert-row-spaced" role="status">
              <div className="cf-alert cf-alert-info">
                Analyzing repository structure and generating grounded project review...
              </div>
              <div className="cf-skeleton cf-skeleton-line is-medium" />
              <div className="cf-skeleton cf-skeleton-line" />
            </div>
          )}

          {sourceTab !== 'local' && projectError && (
            <div className="cf-alert cf-alert-error cf-alert-row-spaced" role="alert">
              {projectError}
            </div>
          )}
        </div>
      </section>

      {!isProjectLoading && !projectScan && (
        <section className="cf-panel">
          <div className="cf-empty">
            <span className="cf-empty-icon" aria-hidden="true">
              <FolderIcon size={18} />
            </span>
            <p className="cf-empty-title">No project selected</p>
            <p>Choose a source above to run a new analysis, or select an existing analysis from History or Overview.</p>
          </div>
        </section>
      )}

      {projectScan && (
        <>
          <section className="cf-panel" aria-labelledby="cf-project-summary-heading">
            <div className="cf-panel-header">
              <div className="cf-title-group">
                <h2 id="cf-project-summary-heading" className="cf-panel-title">
                  {projectScan.project_name}
                </h2>
                <span className="cf-badge">
                  {formatSourceTypeBadge(activeAnalysis?.source_type)}
                </span>
              </div>
              {activeAnalysis && (
                <button
                  type="button"
                  className="cf-btn cf-btn-secondary cf-btn-sm"
                  onClick={onOpenAssistant}
                >
                  <AssistantIcon size={14} />
                  <span>Open in Assistant</span>
                </button>
              )}
            </div>

            <div className="cf-panel-body cf-stack">
              {activeAnalysis && (
                <div className="cf-assistant-handoff">
                  <p>
                    Ready for deeper questions? Open this analysis in the dedicated Repository Assistant to manage indexing and cite source files.
                  </p>
                  <button
                    type="button"
                    className="cf-btn cf-btn-primary cf-btn-sm"
                    onClick={onOpenAssistant}
                  >
                    <AssistantIcon size={13} />
                    <span>Ask Assistant</span>
                  </button>
                </div>
              )}
              {repositoryMetadata && (
                <div className="cf-mini-card">
                  <h4>GitHub repository metadata</h4>
                  <div className="cf-repo-meta-grid">
                    <span><strong>Repository:</strong> {repositoryMetadata.owner}/{repositoryMetadata.repository_name}</span>
                    {repositoryMetadata.resolved_ref && (
                      <span>
                        <strong>Ref:</strong> {repositoryMetadata.resolved_ref}
                        {repositoryMetadata.commit_sha ? ` (${repositoryMetadata.commit_sha.substring(0, 7)})` : ''}
                      </span>
                    )}
                    {typeof repositoryMetadata.stars === 'number' && (
                      <span><strong>Stars:</strong> {repositoryMetadata.stars}</span>
                    )}
                    {typeof repositoryMetadata.forks === 'number' && (
                      <span><strong>Forks:</strong> {repositoryMetadata.forks}</span>
                    )}
                    {repositoryMetadata.description && (
                      <span><strong>Description:</strong> {repositoryMetadata.description}</span>
                    )}
                  </div>
                </div>
              )}

              <div className="cf-analysis-summary-grid">
                <div className="cf-mini-card">
                  <h4>Languages</h4>
                  {projectScan.languages?.length > 0 ? (
                    <div className="cf-tag-cloud">
                      {projectScan.languages.map((lang) => (
                        <span key={lang} className="cf-badge">{lang}</span>
                      ))}
                    </div>
                  ) : (
                    <span className="cf-field-hint">None detected</span>
                  )}
                </div>

                <div className="cf-mini-card">
                  <h4>Frameworks</h4>
                  {projectScan.framework_confidence?.length > 0 ? (
                    <ul>
                      {projectScan.framework_confidence.map((fw) => {
                        const pct = Math.max(0, Math.min(100, Math.round((fw.confidence || 0) * 100)));
                        return (
                          <li key={fw.name}>
                            <div className="cf-fw-item">
                              <div className="cf-fw-row">
                                <span>{fw.name}</span>
                                <span className="cf-badge cf-badge-accent">{formatConfidence(fw.confidence)}</span>
                              </div>
                              <div className="cf-progress-track" aria-hidden="true">
                                <div className="cf-progress-fill" style={{ width: `${pct}%` }} />
                              </div>
                            </div>
                          </li>
                        );
                      })}
                    </ul>
                  ) : (
                    <span className="cf-field-hint">None detected</span>
                  )}
                </div>

                <div className="cf-mini-card">
                  <h4>Package managers</h4>
                  {projectScan.package_managers?.length > 0 ? (
                    <div className="cf-tag-cloud">
                      {projectScan.package_managers.map((mgr) => (
                        <span key={mgr} className="cf-badge cf-input-mono">{mgr}</span>
                      ))}
                    </div>
                  ) : (
                    <span className="cf-field-hint">None detected</span>
                  )}
                </div>

                <div className="cf-mini-card">
                  <h4>Database signals</h4>
                  {projectScan.database_signals?.length > 0 ? (
                    <ul>
                      {projectScan.database_signals.map((sig) => (
                        <li key={sig.name}>
                          <span>{sig.name}</span>
                          <span className="cf-badge">{sig.evidence?.length || 0} files</span>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <span className="cf-field-hint">None detected</span>
                  )}
                </div>

                <div className="cf-mini-card">
                  <h4>Important files</h4>
                  {projectScan.important_files?.length > 0 ? (
                    <ul>
                      {projectScan.important_files.map((item) => (
                        <li key={item}>
                          <span className="cf-file-row">
                            <FileCodeIcon size={13} />
                            <span>{item}</span>
                          </span>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <span className="cf-field-hint">None detected</span>
                  )}
                </div>

                <div className="cf-mini-card">
                  <h4>Entry points</h4>
                  {projectScan.entry_points?.length > 0 ? (
                    <ul>
                      {projectScan.entry_points.map((entry) => (
                        <li key={entry}>
                          <span className="cf-file-row">
                            <FileCodeIcon size={13} />
                            <span>{entry}</span>
                          </span>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <span className="cf-field-hint">None detected</span>
                  )}
                </div>
              </div>
            </div>
          </section>

          <section className="cf-panel" aria-labelledby="cf-grounded-review-heading">
            <div className="cf-panel-header">
              <h2 id="cf-grounded-review-heading" className="cf-panel-title">Grounded project review</h2>
            </div>
            <div className="cf-panel-body">
              {projectReview ? (
                <>
                  {renderReviewSection('Overview', projectReview.overview)}
                  {renderReviewSection('Architecture Notes', projectReview.architecture_notes)}
                  {renderReviewSection('Risks', projectReview.risks)}
                  {renderReviewSection('Opportunities', projectReview.opportunities)}
                </>
              ) : (
                <pre className="cf-pre-block">{projectReviewRaw || 'No review content returned.'}</pre>
              )}
            </div>
          </section>

          {activeAnalysis && (
            <RepositoryAssistant
              key={`projects-${activeAnalysis.id}`}
              analysis={activeAnalysis}
              apiBaseUrl={apiBaseUrl}
            />
          )}
        </>
      )}
    </div>
  );
}
