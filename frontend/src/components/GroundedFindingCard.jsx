import { useState } from 'react';

const SEVERITY_LABELS = {
  critical: 'Critical',
  high: 'High',
  medium: 'Medium',
  low: 'Low',
  info: 'Info',
};

const GROUNDING_LABELS = {
  repository_cited: 'Repository cited',
  submitted_code_only: 'Submitted code only',
  partially_validated: 'Partially validated',
  invalid_evidence: 'Invalid evidence',
};

function formatLocation(loc) {
  if (!loc) {
    return 'No valid submitted location';
  }
  const lines =
    loc.end_line > loc.start_line
      ? `L${loc.start_line}–L${loc.end_line}`
      : `L${loc.start_line}`;
  return loc.file_path ? `${loc.file_path}:${lines}` : lines;
}

export default function GroundedFindingCard({
  finding,
  isSelected,
  onSelect,
}) {
  const [isExpanded, setIsExpanded] = useState(isSelected);

  const handleToggle = () => {
    const next = !isExpanded;
    setIsExpanded(next);
    onSelect(finding);
  };

  const sev = finding.severity || 'info';
  const gnd = finding.grounding_status || 'submitted_code_only';
  const hasInvalid = Array.isArray(finding.invalid_evidence_ids) && finding.invalid_evidence_ids.length > 0;
  const hasWarnings = Array.isArray(finding.validation_warnings) && finding.validation_warnings.length > 0;

  return (
    <article
      className={`cf-gr-finding ${isSelected ? 'is-selected' : ''}`}
      aria-label={`${SEVERITY_LABELS[sev] || sev} finding: ${finding.title}`}
    >
      <button
        type="button"
        className="cf-gr-finding-head"
        aria-expanded={isExpanded}
        onClick={handleToggle}
      >
        <div className="cf-gr-finding-title-row">
          <span className="cf-gr-finding-title">{finding.title}</span>
          <span className="cf-gr-finding-id">{finding.finding_id}</span>
        </div>
        <div className="cf-gr-badges">
          <span className={`cf-gr-badge cf-gr-sev-${sev}`}>
            Severity: {SEVERITY_LABELS[sev] || sev}
          </span>
          <span className={`cf-gr-badge cf-gr-gnd-${gnd}`}>
            {GROUNDING_LABELS[gnd] || gnd}
          </span>
          <span className="cf-gr-badge">{finding.category || 'general'}</span>
          {finding.confidence && (
            <span className="cf-gr-badge">Confidence: {finding.confidence}</span>
          )}
          {hasInvalid && (
            <span className="cf-gr-badge cf-gr-sev-critical">
              {finding.invalid_evidence_ids.length} invalid ref
              {finding.invalid_evidence_ids.length === 1 ? '' : 's'}
            </span>
          )}
        </div>
      </button>

      {isExpanded && (
        <div className="cf-gr-finding-body">
          <p className="cf-gr-finding-text">{finding.explanation}</p>

          <div className="cf-gr-hint">
            Submitted location:{' '}
            <strong style={{ color: 'var(--text-primary)', fontFamily: 'var(--font-mono)' }}>
              {formatLocation(finding.submitted_location)}
            </strong>
          </div>

          {finding.suggested_fix && (
            <div>
              <div className="cf-gr-label" style={{ marginBottom: 4 }}>
                Suggested fix (not automatically applied)
              </div>
              <pre className="cf-gr-fix-block">{finding.suggested_fix}</pre>
            </div>
          )}

          <div className="cf-gr-badges" aria-label="Evidence citations">
            <span className="cf-gr-label">Valid refs:</span>
            {finding.evidence_ids?.length > 0 ? (
              finding.evidence_ids.map((id) => (
                <span key={id} className="cf-gr-cite-chip">
                  {id}
                </span>
              ))
            ) : (
              <span className="cf-gr-hint">None</span>
            )}
            {hasInvalid && (
              <>
                <span className="cf-gr-label" style={{ marginLeft: 8 }}>
                  Invalid refs:
                </span>
                {finding.invalid_evidence_ids.map((id) => (
                  <span key={id} className="cf-gr-cite-chip is-invalid">
                    {id}
                  </span>
                ))}
              </>
            )}
          </div>

          {hasWarnings && (
            <ul className="cf-gr-warning-list" aria-label="Finding validation warnings">
              {finding.validation_warnings.map((w, idx) => (
                <li key={idx}>{w}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </article>
  );
}
