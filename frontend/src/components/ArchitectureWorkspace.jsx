import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import ArchitectureGraph from './ArchitectureGraph';
import ArchitectureImpactPanel from './ArchitectureImpactPanel';
import { FileCodeIcon, NetworkIcon, SparkIcon } from './Icons';
import {
  formatSourceLabel,
  formatSourceTypeBadge,
  formatTimestamp,
} from '../utils/format';
import '../styles/architecture.css';

const LazyCodeBlock = lazy(() => import('./CodeBlock'));
const LazyMarkdownView = lazy(() => import('./MarkdownView'));

const PARSER_MODE_LABELS = {
  python_ast: 'Python AST',
  js_conservative: 'Conservative JS/TS',
  metadata_only: 'Metadata only',
};

function isCanceled(err) {
  return axios.isCancel(err) || err?.code === 'ERR_CANCELED' || err?.name === 'CanceledError';
}

function mapArchitectureError(err) {
  if (!err?.response) {
    return 'Unable to reach the backend. Ensure the server is running and try again.';
  }
  const status = err.response.status;
  if (status === 404) {
    return 'This repository has not been indexed yet. Index it in Repository Assistant first.';
  }
  return 'Could not load repository architecture data.';
}

export default function ArchitectureWorkspace({
  activeAnalysis,
  projectHistory,
  isProjectHistoryLoading,
  apiBaseUrl,
  onSelectProject,
  onOpenProjects,
  initialTarget = null,
}) {
  const analysisId = activeAnalysis?.id ?? null;
  const consumedTargetNonceRef = useRef(null);
  const initialTargetRef = useRef(initialTarget);
  useEffect(() => {
    initialTargetRef.current = initialTarget;
  }, [initialTarget]);

  const [archState, setArchState] = useState({
    key: null,
    overview: null,
    graphData: null,
    error: '',
  });
  const [retryTick, setRetryTick] = useState(0);

  const [selectedFile, setSelectedFile] = useState({ analysisId: null, fileId: null });
  const selectedFileId = selectedFile.analysisId === analysisId ? selectedFile.fileId : null;
  const setSelectedFileId = useCallback(
    (fileId) => setSelectedFile({ analysisId, fileId }),
    [analysisId],
  );
  const [fileState, setFileState] = useState({
    key: null,
    detail: null,
    error: '',
  });

  const [searchQuery, setSearchQuery] = useState('');
  const [roleFilter, setRoleFilter] = useState('all');

  const [sourcePreview, setSourcePreview] = useState(null); // { status, data, error }
  const [isSourceOpen, setIsSourceOpen] = useState(false);

  const [explainState, setExplainState] = useState({ status: 'idle', data: null, error: '' });
  const [impactDepth, setImpactDepth] = useState(3);
  const [impactState, setImpactState] = useState({
    key: null,
    status: 'idle',
    data: null,
    error: '',
  });
  const [isImpactOpen, setIsImpactOpen] = useState(false);

  const fileAbortRef = useRef(null);
  const chunkAbortRef = useRef(null);
  const impactAbortRef = useRef(null);

  const archKey = analysisId ? `${analysisId}:${retryTick}` : null;
  const overview = archState.key === archKey ? archState.overview : null;
  const graphData = archState.key === archKey ? archState.graphData : null;
  const loadError = archState.key === archKey ? archState.error : '';
  const isLoading = Boolean(archKey && archState.key !== archKey);

  const fileKey = analysisId && selectedFileId ? `${analysisId}:${selectedFileId}` : null;
  const fileDetail = fileState.key === fileKey ? fileState.detail : null;
  const fileError = fileState.key === fileKey ? fileState.error : '';
  const isFileLoading = Boolean(fileKey && fileState.key !== fileKey);

  const impactKey = analysisId && selectedFileId ? `${analysisId}:${selectedFileId}:${impactDepth}` : null;
  const activeImpactState = useMemo(() => {
    if (!isImpactOpen || !impactKey) {
      return { status: 'idle', data: null, error: '' };
    }
    if (impactState.key !== impactKey) {
      return { status: 'idle', data: null, error: '' };
    }
    return {
      status: impactState.status,
      data: impactState.data,
      error: impactState.error,
    };
  }, [isImpactOpen, impactKey, impactState]);
  const activeImpactData = isImpactOpen && activeImpactState.status === 'ready'
    ? activeImpactState.data
    : null;

  const clearImpact = useCallback(() => {
    impactAbortRef.current?.abort();
    setIsImpactOpen(false);
    setImpactState({ key: null, status: 'idle', data: null, error: '' });
  }, []);

  const handleSelectFile = useCallback((fileId) => {
    impactAbortRef.current?.abort();
    setIsImpactOpen(false);
    setImpactState({ key: null, status: 'idle', data: null, error: '' });
    setSelectedFileId(fileId);
  }, [setSelectedFileId]);

  const runImpactAnalysis = useCallback(async (depthOverride) => {
    const targetDepth = typeof depthOverride === 'number' ? depthOverride : impactDepth;
    if (!analysisId || !selectedFileId) return;
    const reqKey = `${analysisId}:${selectedFileId}:${targetDepth}`;
    impactAbortRef.current?.abort();
    const controller = new AbortController();
    impactAbortRef.current = controller;
    setIsImpactOpen(true);
    setImpactState({ key: reqKey, status: 'loading', data: null, error: '' });
    try {
      const res = await axios.get(
        `${apiBaseUrl}/api/projects/${analysisId}/architecture/files/${selectedFileId}/impact`,
        { params: { depth: targetDepth }, signal: controller.signal },
      );
      if (controller.signal.aborted) return;
      setImpactState({ key: reqKey, status: 'ready', data: res.data, error: '' });
    } catch (err) {
      if (isCanceled(err) || controller.signal.aborted) return;
      const status = err?.response?.status;
      const msg = status === 404
        ? 'Could not find this file in the indexed repository architecture.'
        : 'Could not compute change impact analysis for this file.';
      setImpactState({ key: reqKey, status: 'error', data: null, error: msg });
    }
  }, [analysisId, selectedFileId, impactDepth, apiBaseUrl]);

  const handleDepthChange = useCallback((newDepth) => {
    setImpactDepth(newDepth);
    if (isImpactOpen && analysisId && selectedFileId) {
      runImpactAnalysis(newDepth);
    }
  }, [isImpactOpen, analysisId, selectedFileId, runImpactAnalysis]);

  const loadArchitecture = useCallback(() => {
    impactAbortRef.current?.abort();
    setIsImpactOpen(false);
    setImpactState({ key: null, status: 'idle', data: null, error: '' });
    setRetryTick((n) => n + 1);
  }, []);

  useEffect(() => {
    if (!analysisId || !archKey) return undefined;
    const controller = new AbortController();
    Promise.all([
      axios.get(`${apiBaseUrl}/api/projects/${analysisId}/architecture`, { signal: controller.signal }),
      axios.get(`${apiBaseUrl}/api/projects/${analysisId}/architecture/dependencies`, { signal: controller.signal }),
    ])
      .then(([ovRes, depRes]) => {
        if (controller.signal.aborted) return;
        setArchState({
          key: archKey,
          overview: ovRes.data,
          graphData: depRes.data,
          error: '',
        });
        const pending = initialTargetRef.current;
        const hasPendingTarget = (
          pending
          && pending.analysisId === analysisId
          && pending.fileId
          && consumedTargetNonceRef.current !== pending.nonce
          && (ovRes.data?.files || []).some((f) => f.file_id === pending.fileId)
        );
        const firstImportant = hasPendingTarget
          ? pending.fileId
          : (ovRes.data?.important_modules?.[0]?.file_id
            ?? ovRes.data?.files?.[0]?.file_id
            ?? null);
        setSelectedFile({ analysisId, fileId: firstImportant });
        setSourcePreview(null);
        setIsSourceOpen(false);
        setExplainState({ status: 'idle', data: null, error: '' });

        if (hasPendingTarget && pending.openImpact) {
          consumedTargetNonceRef.current = pending.nonce;
          const reqDepth = 3;
          const reqKey = `${analysisId}:${firstImportant}:${reqDepth}`;
          impactAbortRef.current?.abort();
          const impController = new AbortController();
          impactAbortRef.current = impController;
          setImpactDepth(reqDepth);
          setIsImpactOpen(true);
          setImpactState({ key: reqKey, status: 'loading', data: null, error: '' });
          axios
            .get(`${apiBaseUrl}/api/projects/${analysisId}/architecture/files/${firstImportant}/impact`, {
              params: { depth: reqDepth },
              signal: impController.signal,
            })
            .then((impRes) => {
              if (!impController.signal.aborted) {
                setImpactState({ key: reqKey, status: 'ready', data: impRes.data, error: '' });
              }
            })
            .catch((impErr) => {
              if (isCanceled(impErr) || impController.signal.aborted) return;
              setImpactState({
                key: reqKey,
                status: 'error',
                data: null,
                error: 'Could not compute change impact analysis for this file.',
              });
            });
        } else {
          if (hasPendingTarget) consumedTargetNonceRef.current = pending.nonce;
          setIsImpactOpen(false);
          setImpactState({ key: null, status: 'idle', data: null, error: '' });
        }
      })
      .catch((err) => {
        if (isCanceled(err) || controller.signal.aborted) return;
        setArchState({
          key: archKey,
          overview: null,
          graphData: null,
          error: mapArchitectureError(err),
        });
        setSelectedFile({ analysisId, fileId: null });
      });
    return () => {
      controller.abort();
      fileAbortRef.current?.abort();
      chunkAbortRef.current?.abort();
      impactAbortRef.current?.abort();
    };
  }, [analysisId, archKey, apiBaseUrl]);

  useEffect(() => {
    if (!analysisId || !selectedFileId || !fileKey) {
      return undefined;
    }
    fileAbortRef.current?.abort();
    chunkAbortRef.current?.abort();
    const controller = new AbortController();
    fileAbortRef.current = controller;

    axios
      .get(`${apiBaseUrl}/api/projects/${analysisId}/architecture/files/${selectedFileId}`, {
        signal: controller.signal,
      })
      .then((res) => {
        if (!controller.signal.aborted) {
          setFileState({ key: fileKey, detail: res.data, error: '' });
          setSourcePreview(null);
          setIsSourceOpen(false);
        }
      })
      .catch((err) => {
        if (isCanceled(err) || controller.signal.aborted) return;
        setFileState({ key: fileKey, detail: null, error: 'Could not load details for this file.' });
        setSourcePreview(null);
        setIsSourceOpen(false);
      });

    return () => {
      controller.abort();
    };
  }, [analysisId, selectedFileId, fileKey, apiBaseUrl]);

  const handleToggleSourcePreview = async () => {
    if (isSourceOpen) {
      setIsSourceOpen(false);
      return;
    }
    const chunkId = fileDetail?.first_chunk_id;
    if (!analysisId || !chunkId) return;
    setIsSourceOpen(true);
    if (sourcePreview?.status === 'ready') return;

    chunkAbortRef.current?.abort();
    const controller = new AbortController();
    chunkAbortRef.current = controller;
    setSourcePreview({ status: 'loading', data: null, error: '' });
    try {
      const res = await axios.get(`${apiBaseUrl}/api/projects/${analysisId}/chunks/${chunkId}`, {
        signal: controller.signal,
      });
      if (!controller.signal.aborted) {
        setSourcePreview({ status: 'ready', data: res.data, error: '' });
      }
    } catch (err) {
      if (isCanceled(err) || controller.signal.aborted) return;
      setSourcePreview({ status: 'error', data: null, error: 'Source chunk preview unavailable.' });
    }
  };

  const handleExplain = async () => {
    if (!analysisId || explainState.status === 'loading') return;
    setExplainState({ status: 'loading', data: null, error: '' });
    try {
      const res = await axios.post(`${apiBaseUrl}/api/projects/${analysisId}/architecture/explain`);
      setExplainState({ status: 'ready', data: res.data, error: '' });
    } catch (err) {
      const status = err?.response?.status;
      const msg = status === 503
        ? 'AI explanation is unavailable because no LLM provider is configured.'
        : status === 504
          ? 'The architecture explanation request timed out. Try again.'
          : 'Could not generate an AI architecture explanation right now.';
      setExplainState({ status: 'error', data: null, error: msg });
    }
  };

  const availableRoles = useMemo(() => {
    if (!overview?.roles) return [];
    return Object.keys(overview.roles);
  }, [overview]);

  const filteredFiles = useMemo(() => {
    const list = overview?.files || [];
    const q = searchQuery.trim().toLowerCase();
    return list.filter((f) => {
      if (roleFilter !== 'all' && f.file_role !== roleFilter) return false;
      if (q && !f.file_path.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [overview, searchQuery, roleFilter]);

  if (!activeAnalysis) {
    return (
      <section className="cf-panel" aria-labelledby="cf-arch-select-title">
        <div className="cf-panel-header">
          <h2 id="cf-arch-select-title" className="cf-panel-title">Select a repository</h2>
          <button type="button" className="cf-btn cf-btn-primary cf-btn-sm" onClick={onOpenProjects}>
            Analyze new repository
          </button>
        </div>
        <div className="cf-panel-body">
          {isProjectHistoryLoading && (
            <div className="cf-skeleton-stack" role="status">
              <div className="cf-skeleton cf-skeleton-row" />
              <div className="cf-skeleton cf-skeleton-row" />
            </div>
          )}
          {!isProjectHistoryLoading && projectHistory.length === 0 && (
            <div className="cf-empty">
              <span className="cf-empty-icon" aria-hidden="true">
                <NetworkIcon size={18} />
              </span>
              <p className="cf-empty-title">No analyzed repositories available</p>
              <p>Analyze and index a repository first to explore its symbols and dependency graph.</p>
            </div>
          )}
          {!isProjectHistoryLoading && projectHistory.length > 0 && (
            <ul className="cf-list">
              {projectHistory.map((item) => (
                <li key={item.id}>
                  <button
                    type="button"
                    className="cf-list-btn"
                    onClick={() => onSelectProject(item.id, 'architecture')}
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
    );
  }

  return (
    <div className="cf-stack">
      <section className="cf-panel">
        <div className="cf-panel-header">
          <div className="cf-title-group">
            <span className="cf-status-dot" aria-hidden="true" />
            <span className="cf-panel-title">{activeAnalysis.project_name}</span>
            <span className="cf-badge">{formatSourceTypeBadge(activeAnalysis.source_type)}</span>
            {overview && (
              <span className="cf-badge">Deterministic · {overview.architecture_version}</span>
            )}
          </div>
          <div className="cf-inline-actions">
            {overview && overview.total_files > 0 && (
              <button
                type="button"
                className="cf-btn cf-btn-primary cf-btn-sm"
                onClick={handleExplain}
                disabled={explainState.status === 'loading'}
              >
                <SparkIcon size={13} />
                <span>{explainState.status === 'loading' ? 'Explaining...' : 'Explain with AI'}</span>
              </button>
            )}
            <button type="button" className="cf-btn cf-btn-secondary cf-btn-sm" onClick={onOpenProjects}>
              Change repository
            </button>
          </div>
        </div>
      </section>

      {isLoading && (
        <section className="cf-panel">
          <div className="cf-panel-body cf-skeleton-stack" role="status" aria-label="Loading architecture analysis">
            <div className="cf-alert cf-alert-info">Loading repository architecture and dependency graph...</div>
            <div className="cf-skeleton cf-skeleton-row" />
            <div className="cf-skeleton cf-skeleton-row" />
          </div>
        </section>
      )}

      {!isLoading && loadError && (
        <section className="cf-panel">
          <div className="cf-panel-body">
            <div className="cf-alert cf-alert-error cf-alert-row" role="alert">
              <span>{loadError}</span>
              <button
                type="button"
                className="cf-btn cf-btn-secondary cf-btn-sm"
                onClick={() => loadArchitecture()}
              >
                Retry
              </button>
            </div>
          </div>
        </section>
      )}

      {!isLoading && !loadError && overview && overview.total_files === 0 && (
        <section className="cf-panel">
          <div className="cf-empty">
            <span className="cf-empty-icon" aria-hidden="true">
              <NetworkIcon size={18} />
            </span>
            <p className="cf-empty-title">No indexed files available</p>
            <p>This repository index is empty, so no modules or dependencies could be extracted.</p>
          </div>
        </section>
      )}

      {!isLoading && !loadError && overview && overview.total_files > 0 && (
        <>
          <section className="cf-arch-metrics" aria-label="Architecture summary metrics">
            <div className="cf-arch-metric">
              <span className="cf-stat-label">Indexed files</span>
              <span className="cf-stat-value">{overview.total_files}</span>
              <span className="cf-stat-meta">
                {overview.index_truncated ? 'Partially indexed' : 'Complete index'}
              </span>
            </div>
            <div className="cf-arch-metric">
              <span className="cf-stat-label">Internal dependencies</span>
              <span className="cf-stat-value">{overview.total_dependencies}</span>
              <span className="cf-stat-meta">Resolved directed edges</span>
            </div>
            <div className="cf-arch-metric">
              <span className="cf-stat-label">Extracted definitions</span>
              <span className="cf-stat-value">{overview.total_definitions}</span>
              <span className="cf-stat-meta">Classes, functions & vars</span>
            </div>
            <div className="cf-arch-metric">
              <span className="cf-stat-label">Unresolved imports</span>
              <span className="cf-stat-value">{overview.total_unresolved_imports}</span>
              <span className="cf-stat-meta">External or dynamic refs</span>
            </div>
          </section>

          {explainState.status === 'error' && (
            <div className="cf-alert cf-alert-error" role="alert">{explainState.error}</div>
          )}

          {explainState.status === 'ready' && explainState.data && (
            <section className="cf-arch-explain-box" aria-label="Optional AI architecture explanation">
              <div className="cf-list-top" style={{ marginBottom: 'var(--space-2)' }}>
                <h2 className="cf-panel-title">AI Architecture Explanation</h2>
                <span className="cf-badge">Optional · Grounded in extracted facts</span>
              </div>
              <div className="cf-markdown">
                <Suspense fallback={<pre className="cf-pre-block">{explainState.data.explanation}</pre>}>
                  <LazyMarkdownView content={explainState.data.explanation} />
                </Suspense>
              </div>
            </section>
          )}

          <div className="cf-arch-overview-grid">
            <section className="cf-panel" aria-labelledby="cf-arch-lang-title">
              <div className="cf-panel-header">
                <h2 id="cf-arch-lang-title" className="cf-panel-title">Languages & indicators</h2>
              </div>
              <div className="cf-panel-body cf-stack" style={{ gap: 'var(--space-3)' }}>
                <div>
                  <span className="cf-label">Language breakdown</span>
                  <div className="cf-tag-cloud">
                    {Object.entries(overview.languages).map(([lang, count]) => (
                      <span key={lang} className="cf-badge">{lang} · {count}</span>
                    ))}
                  </div>
                </div>
                {overview.framework_indicators.length > 0 && (
                  <div>
                    <span className="cf-label">Detected frameworks</span>
                    <div className="cf-tag-cloud">
                      {overview.framework_indicators.map((fw) => (
                        <span key={fw.name} className="cf-badge cf-badge-accent">
                          {fw.name}
                          {typeof fw.confidence === 'number' ? ` ${Math.round(fw.confidence * 100)}%` : ''}
                        </span>
                      ))}
                    </div>
                  </div>
                )}
                <div>
                  <span className="cf-label">Top directories</span>
                  <div className="cf-tag-cloud">
                    {overview.important_directories.slice(0, 8).map((d) => (
                      <span key={d.directory} className="cf-badge cf-input-mono">
                        {d.directory} ({d.file_count})
                      </span>
                    ))}
                  </div>
                </div>
              </div>
            </section>

            <section className="cf-panel" aria-labelledby="cf-arch-modules-title">
              <div className="cf-panel-header">
                <h2 id="cf-arch-modules-title" className="cf-panel-title">Notable modules</h2>
                <span className="cf-editor-meta">Transparent indicators</span>
              </div>
              <div className="cf-panel-body">
                <div className="cf-list">
                  {overview.important_modules.slice(0, 6).map((mod) => (
                    <button
                      key={mod.file_id}
                      type="button"
                      className={`cf-arch-module-btn ${selectedFileId === mod.file_id ? 'is-selected' : ''}`}
                      onClick={() => handleSelectFile(mod.file_id)}
                    >
                      <div className="cf-list-top">
                        <span className="cf-arch-module-path">{mod.file_path}</span>
                        <span className="cf-badge">{mod.file_role}</span>
                      </div>
                      <div className="cf-arch-reasons">
                        {mod.reasons.map((r) => (
                          <span key={r} className="cf-evidence" style={{ marginTop: 0 }}>{r}</span>
                        ))}
                      </div>
                    </button>
                  ))}
                </div>
              </div>
            </section>
          </div>

          <section className="cf-panel" aria-labelledby="cf-arch-graph-title">
            <div className="cf-panel-header">
              <h2 id="cf-arch-graph-title" className="cf-panel-title">Dependency graph</h2>
              <div className="cf-inline-actions">
                <label htmlFor="archSearch" className="cf-sr-only">Filter architecture files</label>
                <input
                  id="archSearch"
                  type="search"
                  className="cf-input"
                  style={{ width: '210px', minHeight: 'var(--control-height-sm)' }}
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Filter files..."
                />
                <label htmlFor="archRole" className="cf-sr-only">Filter by role</label>
                <select
                  id="archRole"
                  className="cf-select cf-select-compact"
                  value={roleFilter}
                  onChange={(e) => setRoleFilter(e.target.value)}
                >
                  <option value="all">All roles</option>
                  {availableRoles.map((r) => (
                    <option key={r} value={r}>{r}</option>
                  ))}
                </select>
                {activeImpactData && (
                  <button
                    type="button"
                    className="cf-btn cf-btn-secondary cf-btn-sm"
                    onClick={clearImpact}
                  >
                    Exit impact view
                  </button>
                )}
                {selectedFileId && (
                  <button
                    type="button"
                    className="cf-btn cf-btn-ghost cf-btn-sm"
                    onClick={() => handleSelectFile(null)}
                  >
                    Clear selection
                  </button>
                )}
              </div>
            </div>
            <div className="cf-panel-body">
              {graphData && (
                <ArchitectureGraph
                  nodes={graphData.nodes}
                  edges={graphData.edges}
                  truncated={graphData.truncated}
                  selectedFileId={selectedFileId}
                  onSelectFile={handleSelectFile}
                  searchQuery={searchQuery}
                  roleFilter={roleFilter}
                  impactData={activeImpactData}
                />
              )}
            </div>
          </section>

          {isImpactOpen && selectedFileId && (
            <ArchitectureImpactPanel
              filePath={fileDetail?.file_path}
              depth={impactDepth}
              onDepthChange={handleDepthChange}
              impactState={activeImpactState}
              onRunImpact={() => runImpactAnalysis(impactDepth)}
              onClearImpact={clearImpact}
              onSelectFile={handleSelectFile}
            />
          )}

          <div className="cf-arch-split">
            <section className="cf-panel" aria-label="Architecture file list">
              <div className="cf-panel-header">
                <h2 className="cf-panel-title">Files ({filteredFiles.length})</h2>
              </div>
              <div className="cf-panel-body cf-arch-file-list">
                {filteredFiles.map((f) => (
                  <button
                    key={f.file_id}
                    type="button"
                    className={`cf-arch-file-row ${selectedFileId === f.file_id ? 'is-selected' : ''}`}
                    onClick={() => handleSelectFile(f.file_id)}
                  >
                    <div className="cf-arch-file-row-top">
                      <span className="cf-arch-file-name" title={f.file_path}>{f.file_path}</span>
                    </div>
                    <div className="cf-arch-file-sub">
                      <span>{f.file_role}</span>
                      <span>↓{f.incoming_count} ↑{f.outgoing_count} · {f.definition_count} defs</span>
                    </div>
                  </button>
                ))}
              </div>
            </section>

            <section className="cf-panel" aria-label="File intelligence details">
              <div className="cf-panel-header">
                <div className="cf-title-group">
                  <FileCodeIcon size={15} />
                  <h2 className="cf-panel-title">
                    {fileDetail ? fileDetail.file_path : 'File details'}
                  </h2>
                </div>
                {fileDetail && (
                  <div className="cf-inline-actions">
                    <button
                      type="button"
                      className={`cf-btn cf-btn-sm ${isImpactOpen ? 'cf-btn-primary' : 'cf-btn-secondary'}`}
                      onClick={() => (isImpactOpen ? clearImpact() : runImpactAnalysis(impactDepth))}
                    >
                      {isImpactOpen ? 'Hide impact' : 'Analyze impact'}
                    </button>
                    {fileDetail.first_chunk_id && (
                      <button
                        type="button"
                        className="cf-btn cf-btn-secondary cf-btn-sm"
                        onClick={handleToggleSourcePreview}
                      >
                        {isSourceOpen ? 'Hide source' : 'Inspect source'}
                      </button>
                    )}
                  </div>
                )}
              </div>

              <div className="cf-panel-body cf-stack" style={{ gap: 'var(--space-4)' }}>
                {!selectedFileId && (
                  <div className="cf-empty">
                    <p>Select a module from the graph or file list to inspect symbols and dependencies.</p>
                  </div>
                )}

                {selectedFileId && isFileLoading && (
                  <div className="cf-skeleton-stack" role="status">
                    <div className="cf-skeleton cf-skeleton-line is-short" />
                    <div className="cf-skeleton cf-skeleton-line" />
                    <div className="cf-skeleton cf-skeleton-line is-medium" />
                  </div>
                )}

                {fileError && <div className="cf-alert cf-alert-error" role="alert">{fileError}</div>}

                {!isFileLoading && fileDetail && (
                  <>
                    <div className="cf-tag-cloud">
                      <span className="cf-badge">{fileDetail.language}</span>
                      <span className="cf-badge">{fileDetail.file_role}</span>
                      <span className="cf-badge cf-badge-accent">
                        {PARSER_MODE_LABELS[fileDetail.parser_mode] || fileDetail.parser_mode}
                      </span>
                      <span className="cf-badge">{fileDetail.line_count} lines</span>
                      {fileDetail.is_entry_point && (
                        <span className="cf-badge cf-badge-success">Entry point candidate</span>
                      )}
                    </div>

                    {fileDetail.warnings.length > 0 && (
                      <div className="cf-alert cf-alert-warning">
                        {fileDetail.warnings.join(' ')}
                      </div>
                    )}

                    {isSourceOpen && (
                      <div className="repo-source-preview" role="region" aria-label="Source preview">
                        {sourcePreview?.status === 'loading' && (
                          <div className="cf-skeleton-stack" role="status">
                            <div className="cf-skeleton cf-skeleton-line is-short" />
                            <div className="cf-skeleton cf-skeleton-line" />
                          </div>
                        )}
                        {sourcePreview?.status === 'error' && (
                          <div className="cf-alert cf-alert-error">{sourcePreview.error}</div>
                        )}
                        {sourcePreview?.status === 'ready' && sourcePreview.data && (
                          <div className="repo-source-code-wrap">
                            <Suspense fallback={<pre className="cf-pre-block">{sourcePreview.data.content}</pre>}>
                              <LazyCodeBlock
                                language={sourcePreview.data.language}
                                showLineNumbers
                                startingLineNumber={sourcePreview.data.start_line}
                                customStyle={{ margin: 0, padding: '10px 12px', fontSize: '12px', lineHeight: 1.55, background: 'transparent' }}
                              >
                                {sourcePreview.data.content}
                              </LazyCodeBlock>
                            </Suspense>
                          </div>
                        )}
                      </div>
                    )}

                    <div className="cf-arch-symbol-grid">
                      <div className="cf-mini-card">
                        <h4>Classes ({fileDetail.classes.length})</h4>
                        {fileDetail.classes.length === 0 ? (
                          <span className="cf-field-hint">None extracted</span>
                        ) : (
                          <ul>
                            {fileDetail.classes.map((cls) => (
                              <li key={`${cls.name}-${cls.line}`}>
                                <span className="cf-input-mono">{cls.name}</span>
                                <span className="cf-editor-meta">L{cls.line}</span>
                              </li>
                            ))}
                          </ul>
                        )}
                      </div>

                      <div className="cf-mini-card">
                        <h4>Functions ({fileDetail.functions.length})</h4>
                        {fileDetail.functions.length === 0 ? (
                          <span className="cf-field-hint">None extracted</span>
                        ) : (
                          <ul>
                            {fileDetail.functions.slice(0, 20).map((fn) => (
                              <li key={`${fn.name}-${fn.line}`}>
                                <span className="cf-input-mono">{fn.is_async ? `async ${fn.name}` : fn.name}</span>
                                <span className="cf-editor-meta">L{fn.line}</span>
                              </li>
                            ))}
                          </ul>
                        )}
                      </div>
                    </div>

                    <div className="cf-arch-symbol-grid">
                      <div className="cf-mini-card">
                        <h4>Internal dependencies ({fileDetail.resolved_dependencies.length})</h4>
                        {fileDetail.resolved_dependencies.length === 0 ? (
                          <span className="cf-field-hint">None resolved</span>
                        ) : (
                          <ul style={{ gap: '6px' }}>
                            {fileDetail.resolved_dependencies.map((dep) => (
                              <li key={dep.file_id}>
                                <button
                                  type="button"
                                  className="cf-arch-dep-btn"
                                  onClick={() => handleSelectFile(dep.file_id)}
                                >
                                  <span>{dep.file_path}</span>
                                  <span>→</span>
                                </button>
                              </li>
                            ))}
                          </ul>
                        )}
                      </div>

                      <div className="cf-mini-card">
                        <h4>Imported by ({fileDetail.imported_by.length})</h4>
                        {fileDetail.imported_by.length === 0 ? (
                          <span className="cf-field-hint">No incoming imports</span>
                        ) : (
                          <ul style={{ gap: '6px' }}>
                            {fileDetail.imported_by.map((dep) => (
                              <li key={dep.file_id}>
                                <button
                                  type="button"
                                  className="cf-arch-dep-btn"
                                  onClick={() => handleSelectFile(dep.file_id)}
                                >
                                  <span>← {dep.file_path}</span>
                                  <span>{dep.file_role}</span>
                                </button>
                              </li>
                            ))}
                          </ul>
                        )}
                      </div>
                    </div>

                    {fileDetail.unresolved_imports.length > 0 && (
                      <div className="cf-mini-card">
                        <h4>Unresolved / external imports ({fileDetail.unresolved_imports.length})</h4>
                        <div className="cf-tag-cloud">
                          {fileDetail.unresolved_imports.slice(0, 24).map((imp, idx) => (
                            <span key={`${imp.raw}-${idx}`} className="cf-badge cf-input-mono">
                              {imp.raw}
                            </span>
                          ))}
                        </div>
                      </div>
                    )}
                  </>
                )}
              </div>
            </section>
          </div>
        </>
      )}
    </div>
  );
}
