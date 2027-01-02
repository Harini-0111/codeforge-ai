import { useMemo } from 'react';
import GroundedFindingCard from './GroundedFindingCard';
import { ShieldCheckIcon } from './Icons';

const STATUS_BADGE = {
  completed: { label: 'Completed', cls: 'cf-gr-gnd-repository_cited' },
  completed_with_warnings: { label: 'Completed with warnings', cls: 'cf-gr-gnd-partially_validated' },
  submitted_only: { label: 'Submitted code only', cls: 'cf-gr-gnd-submitted_code_only' },
};

const SEVERITY_OPTIONS = ['all', 'critical', 'high', 'medium', 'low', 'info'];
const GROUNDING_OPTIONS = [
  { value: 'all', label: 'All grounding' },
  { value: 'repository_cited', label: 'Repository cited' },
  { value: 'submitted_code_only', label: 'Submitted code only' },
  { value: 'partially_validated', label: 'Partially validated' },
  { value: 'invalid_evidence', label: 'Invalid evidence' },
];

export default function GroundedReviewResults({
  reviewStatus,
  response,
  error,
  selectedFindingId,
  onSelectFinding,
  severityFilter,
  onSeverityFilterChange,
  groundingFilter,
  onGroundingFilterChange,
  onRetry,
  canRetry,
}) {
  const findings = useMemo(() => response?.findings || [], [response]);
  const filteredFindings = useMemo(
    () =>
      findings.filter((item) => {
        if (severityFilter !== 'all' && item.severity !== severityFilter) {
          return false;
        }
        if (groundingFilter !== 'all' && item.grounding_status !== groundingFilter) {
          return false;
        }
        return true;
      }),
    [findings, severityFilter, groundingFilter],
  );

  const statusMeta = response ? STATUS_BADGE[response.status] || STATUS_BADGE.completed_with_warnings : null;

  return (
    <section className="cf-panel" aria-labelledby="gr-findings-heading">
      <div className="cf-panel-header">
        <div className="cf-inline-actions">
          <h2 id="gr-findings-heading" className="cf-panel-title">
            Review findings
          </h2>
          {response && (
            <span className="cf-gr-badge">
              {filteredFindings.length} / {findings.length} shown
            </span>
          )}
        </div>
        {statusMeta && <span className={`cf-gr-badge ${statusMeta.cls}`}>{statusMeta.label}</span>}
      </div>

      <div className="cf-panel-body cf-stack" style={{ gap: 'var(--space-3)' }} aria-live="polite">
        {reviewStatus === 'reviewing' && (
          <div className="cf-skeleton-stack" role="status">
            <div className="cf-alert cf-alert-info">
              Review in progress. Repository evidence may be included when a repository is selected; large reviews can take some time.
            </div>
            <div className="cf-skeleton cf-skeleton-line is-short" />
            <div className="cf-skeleton cf-skeleton-line" />
            <div className="cf-skeleton cf-skeleton-line is-medium" />
          </div>
        )}

        {reviewStatus !== 'reviewing' && error && (
          <div className="cf-alert cf-alert-error cf-alert-row" role="alert">
            <span>{error}</span>
            {canRetry && (
              <button type="button" className="cf-btn cf-btn-secondary cf-btn-sm" onClick={onRetry}>
                Retry
              </button>
            )}
          </div>
        )}

        {reviewStatus === 'idle' && !response && !error && (
          <div className="cf-empty">
            <span className="cf-empty-icon" aria-hidden="true">
              <ShieldCheckIcon size={18} />
            </span>
            <p className="cf-empty-title">No grounded review yet</p>
            <p>
              Select an indexed repository (or stay in standalone mode), paste code, and click{' '}
              <strong>Run Grounded Review</strong> to inspect structured findings and evidence references.
            </p>
          </div>
        )}

        {reviewStatus !== 'reviewing' && response && (
          <>
            <div className="cf-gr-summary-box">
              <p className="cf-gr-summary-text">{response.review_summary}</p>
              <div className="cf-gr-meta-grid">
                <div className="cf-gr-stat">
                  <span className="cf-gr-stat-label">Valid refs</span>
                  <span className="cf-gr-stat-value">{response.validation?.total_valid_citations ?? 0}</span>
                </div>
                <div className="cf-gr-stat">
                  <span className="cf-gr-stat-label">Invalid refs</span>
                  <span className="cf-gr-stat-value">{response.validation?.total_invalid_citations ?? 0}</span>
                </div>
                <div className="cf-gr-stat">
                  <span className="cf-gr-stat-label">Model</span>
                  <span className="cf-gr-stat-value">{response.provider?.model || 'unknown'}</span>
                </div>
                <div className="cf-gr-stat">
                  <span className="cf-gr-stat-label">Dropped / dedup</span>
                  <span className="cf-gr-stat-value">
                    {response.validation?.dropped_findings_count ?? 0} / {response.validation?.deduplicated_findings_count ?? 0}
                  </span>
                </div>
              </div>
            </div>

            <p className="cf-gr-disclaimer">
              Citation validation checks evidence references, not whether the evidence fully proves the finding.
            </p>

            {findings.length > 0 && (
              <div className="cf-gr-filters" role="group" aria-label="Filter findings">
                <label htmlFor="gr-sev-filter" className="cf-gr-label">
                  Severity
                </label>
                <select
                  id="gr-sev-filter"
                  className="cf-select cf-select-compact"
                  value={severityFilter}
                  onChange={(event) => onSeverityFilterChange(event.target.value)}
                >
                  {SEVERITY_OPTIONS.map((sev) => (
                    <option key={sev} value={sev}>
                      {sev === 'all' ? 'All severities' : sev}
                    </option>
                  ))}
                </select>

                <label htmlFor="gr-gnd-filter" className="cf-gr-label">
                  Grounding
                </label>
                <select
                  id="gr-gnd-filter"
                  className="cf-select cf-select-compact"
                  value={groundingFilter}
                  onChange={(event) => onGroundingFilterChange(event.target.value)}
                >
                  {GROUNDING_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>
            )}

            {findings.length === 0 ? (
              <div className="cf-empty">
                <p className="cf-empty-title">No findings returned</p>
                <p>The review completed without reporting specific issues for the submitted snippet.</p>
              </div>
            ) : filteredFindings.length === 0 ? (
              <div className="cf-empty">
                <p className="cf-empty-title">No findings match the active filters</p>
                <button
                  type="button"
                  className="cf-btn cf-btn-secondary cf-btn-sm"
                  onClick={() => {
                    onSeverityFilterChange('all');
                    onGroundingFilterChange('all');
                  }}
                >
                  Clear filters
                </button>
              </div>
            ) : (
              <div className="cf-gr-findings-list">
                {filteredFindings.map((finding) => (
                  <GroundedFindingCard
                    key={finding.finding_id}
                    finding={finding}
                    isSelected={selectedFindingId === finding.finding_id}
                    onSelect={onSelectFinding}
                  />
                ))}
              </div>
            )}

            {Array.isArray(response.warnings) && response.warnings.length > 0 && (
              <div>
                <div className="cf-gr-label" style={{ marginBottom: 4 }}>
                  Review & validation warnings ({response.warnings.length})
                </div>
                <ul className="cf-gr-warning-list">
                  {response.warnings.map((w, idx) => (
                    <li key={idx}>{w}</li>
                  ))}
                </ul>
              </div>
            )}
          </>
        )}
      </div>
    </section>
  );
}
