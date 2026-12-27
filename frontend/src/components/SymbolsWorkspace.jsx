import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import SymbolDetailPanel from './SymbolDetailPanel';
import { RefreshIcon, SearchIcon, SymbolIcon } from './Icons';
import {
  formatSourceLabel,
  formatSourceTypeBadge,
  formatTimestamp,
} from '../utils/format';
import '../styles/symbols.css';

const SEARCH_DEBOUNCE_MS = 250;

function isCanceled(err) {
  return axios.isCancel(err) || err?.code === 'ERR_CANCELED' || err?.name === 'CanceledError';
}

function mapStatusError(err) {
  if (!err?.response) {
    return 'Unable to reach the backend. Ensure the server is running and try again.';
  }
  if (err.response.status === 404) {
    return 'This repository has not been indexed yet. Index it in Repository Assistant first.';
  }
  return 'Could not load symbol index status.';
}

export default function SymbolsWorkspace({
  activeAnalysis,
  projectHistory,
  isProjectHistoryLoading,
  apiBaseUrl,
  onSelectProject,
  onOpenProjects,
  onOpenInArchitecture,
}) {
  const analysisId = activeAnalysis?.id ?? null;

  const [statusState, setStatusState] = useState({
    analysisId: null,
    status: 'idle',
    data: null,
    error: '',
  });
  const [statusTick, setStatusTick] = useState(0);
  const [isRebuilding, setIsRebuilding] = useState(false);
  const [rebuildError, setRebuildError] = useState('');

  const [queryInput, setQueryInput] = useState('');
  const [languageFilter, setLanguageFilter] = useState('all');
  const [kindFilter, setKindFilter] = useState('all');

  const [searchState, setSearchState] = useState({
    analysisId: null,
    queryKey: '',
    status: 'idle',
    data: null,
    error: '',
  });

  const [selectedSymbol, setSelectedSymbol] = useState({ analysisId: null, symbol: null });
  const [refsState, setRefsState] = useState({ key: null, status: 'idle', data: null, error: '' });
  const [sourceTarget, setSourceTarget] = useState({ analysisId: null, fileId: null, line: null });
  const [sourceState, setSourceState] = useState({ key: null, status: 'idle', data: null, error: '' });
  const [refsRetryTick, setRefsRetryTick] = useState(0);

  const searchAbortRef = useRef(null);
  const searchSeqRef = useRef(0);
  const refsAbortRef = useRef(null);
  const sourceAbortRef = useRef(null);
  const resultRefs = useRef([]);

  const currentStatus = statusState.analysisId === analysisId
    ? statusState
    : { status: analysisId ? 'loading' : 'idle', data: null, error: '' };
  const activeSymbol = selectedSymbol.analysisId === analysisId ? selectedSymbol.symbol : null;
  const activeSourceFileId = sourceTarget.analysisId === analysisId ? sourceTarget.fileId : null;
  const activeSourceLine = sourceTarget.analysisId === analysisId ? sourceTarget.line : null;
  const activeSourceTarget = useMemo(
    () => (activeSourceFileId ? { fileId: activeSourceFileId, line: activeSourceLine } : null),
    [activeSourceFileId, activeSourceLine],
  );

  // Load symbol index status for the active analysis
  useEffect(() => {
    if (!analysisId) return undefined;
    const controller = new AbortController();
    axios
      .get(`${apiBaseUrl}/api/projects/${analysisId}/symbols/status`, { signal: controller.signal })
      .then((res) => {
        if (controller.signal.aborted) return;
        setStatusState({ analysisId, status: 'ready', data: res.data, error: '' });
      })
      .catch((err) => {
        if (isCanceled(err) || controller.signal.aborted) return;
        setStatusState({ analysisId, status: 'error', data: null, error: mapStatusError(err) });
      });

    return () => {
      controller.abort();
      searchAbortRef.current?.abort();
      refsAbortRef.current?.abort();
      sourceAbortRef.current?.abort();
    };
  }, [analysisId, apiBaseUrl, statusTick]);

  const trimmedQuery = queryInput.trim();
  const effectiveQueryKey = analysisId
    ? `${analysisId}|${trimmedQuery}|${languageFilter}|${kindFilter}`
    : '';

  // Debounced symbol search with cancellation & out-of-order protection
  useEffect(() => {
    if (!analysisId || currentStatus.status !== 'ready' || currentStatus.data?.status !== 'ready') {
      return undefined;
    }
    if (!trimmedQuery) {
      searchAbortRef.current?.abort();
      return undefined;
    }

    const reqSeq = ++searchSeqRef.current;
    const timer = window.setTimeout(() => {
      searchAbortRef.current?.abort();
      const controller = new AbortController();
      searchAbortRef.current = controller;

      setSearchState({
        analysisId,
        queryKey: effectiveQueryKey,
        status: 'loading',
        data: null,
        error: '',
      });

      const params = { q: trimmedQuery, limit: 50 };
      if (languageFilter !== 'all') params.language = languageFilter;
      if (kindFilter !== 'all') params.kind = kindFilter;

      axios
        .get(`${apiBaseUrl}/api/projects/${analysisId}/symbols/search`, {
          params,
          signal: controller.signal,
        })
        .then((res) => {
          if (controller.signal.aborted || reqSeq !== searchSeqRef.current) return;
          setSearchState({
            analysisId,
            queryKey: effectiveQueryKey,
            status: 'ready',
            data: res.data,
            error: '',
          });
        })
        .catch((err) => {
          if (isCanceled(err) || controller.signal.aborted || reqSeq !== searchSeqRef.current) return;
          setSearchState({
            analysisId,
            queryKey: effectiveQueryKey,
            status: 'error',
            data: null,
            error: 'Could not search symbols for this repository.',
          });
        });
    }, SEARCH_DEBOUNCE_MS);

    return () => {
      window.clearTimeout(timer);
    };
  }, [
    analysisId,
    apiBaseUrl,
    currentStatus.status,
    currentStatus.data?.status,
    trimmedQuery,
    languageFilter,
    kindFilter,
    effectiveQueryKey,
  ]);

  const currentSearch = useMemo(() => {
    if (!trimmedQuery) return { status: 'idle', data: null, error: '' };
    if (searchState.analysisId !== analysisId || searchState.queryKey !== effectiveQueryKey) {
      return { status: 'idle', data: null, error: '' };
    }
    return searchState;
  }, [analysisId, effectiveQueryKey, searchState, trimmedQuery]);

  // Fetch references when a symbol is selected
  const refsKey = analysisId && activeSymbol
    ? `${analysisId}:${activeSymbol.symbol_id}:${refsRetryTick}`
    : null;
  useEffect(() => {
    if (!analysisId || !activeSymbol || !refsKey) return undefined;
    refsAbortRef.current?.abort();
    const controller = new AbortController();
    refsAbortRef.current = controller;

    axios
      .get(`${apiBaseUrl}/api/projects/${analysisId}/symbols/${activeSymbol.symbol_id}/references`, {
        signal: controller.signal,
      })
      .then((res) => {
        if (controller.signal.aborted) return;
        setRefsState({ key: refsKey, status: 'ready', data: res.data, error: '' });
      })
      .catch((err) => {
        if (isCanceled(err) || controller.signal.aborted) return;
        setRefsState({
          key: refsKey,
          status: 'error',
          data: null,
          error: 'Could not load static references for this symbol.',
        });
      });

    return () => controller.abort();
  }, [analysisId, activeSymbol, apiBaseUrl, refsKey]);

  const activeRefsState = useMemo(() => {
    if (!refsKey) return { status: 'idle', data: null, error: '' };
    if (refsState.key !== refsKey) return { status: 'loading', data: null, error: '' };
    return refsState;
  }, [refsKey, refsState]);

  // Fetch bounded source preview window around target line
  const sourceKey = analysisId && activeSourceFileId
    ? `${analysisId}:${activeSourceFileId}:${activeSourceLine}`
    : null;
  useEffect(() => {
    if (!analysisId || !activeSourceFileId || !sourceKey) return undefined;
    sourceAbortRef.current?.abort();
    const controller = new AbortController();
    sourceAbortRef.current = controller;

    axios
      .get(`${apiBaseUrl}/api/projects/${analysisId}/architecture/files/${activeSourceFileId}/source`, {
        params: { line: activeSourceLine, radius: 12 },
        signal: controller.signal,
      })
      .then((res) => {
        if (controller.signal.aborted) return;
        setSourceState({ key: sourceKey, status: 'ready', data: res.data, error: '' });
      })
      .catch((err) => {
        if (isCanceled(err) || controller.signal.aborted) return;
        setSourceState({
          key: sourceKey,
          status: 'error',
          data: null,
          error: 'Source preview unavailable for this file.',
        });
      });

    return () => controller.abort();
  }, [analysisId, activeSourceFileId, activeSourceLine, apiBaseUrl, sourceKey]);

  const activeSourceState = useMemo(() => {
    if (!sourceKey) return { status: 'idle', data: null, error: '' };
    if (sourceState.key !== sourceKey) return { status: 'loading', data: null, error: '' };
    return sourceState;
  }, [sourceKey, sourceState]);

  const handleSelectSymbol = useCallback((symbol) => {
    setSelectedSymbol({ analysisId, symbol });
    setSourceTarget({ analysisId, fileId: symbol.file_id, line: symbol.start_line });
  }, [analysisId]);

  const handleSelectSourceLine = useCallback((fileId, line) => {
    setSourceTarget({ analysisId, fileId, line });
  }, [analysisId]);

  const handleRebuildSymbols = async () => {
    if (!analysisId || isRebuilding) return;
    setIsRebuilding(true);
    setRebuildError('');
    try {
      const res = await axios.post(`${apiBaseUrl}/api/projects/${analysisId}/symbols/index`);
      setStatusState({ analysisId, status: 'ready', data: res.data, error: '' });
      setSelectedSymbol({ analysisId, symbol: null });
      setSourceTarget({ analysisId, fileId: null, line: null });
    } catch {
      setRebuildError('Could not rebuild symbol index for this repository.');
    } finally {
      setIsRebuilding(false);
    }
  };

  const handleResultKeyDown = (event, index, results) => {
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      const next = Math.min(results.length - 1, index + 1);
      resultRefs.current[next]?.focus();
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      const prev = Math.max(0, index - 1);
      resultRefs.current[prev]?.focus();
    }
  };

  const availableLanguages = useMemo(
    () => Object.keys(currentStatus.data?.by_language || {}),
    [currentStatus.data?.by_language],
  );
  const availableKinds = useMemo(
    () => Object.keys(currentStatus.data?.by_kind || {}),
    [currentStatus.data?.by_kind],
  );

  if (!activeAnalysis) {
    return (
      <section className="cf-panel" aria-labelledby="cf-sym-select-title">
        <div className="cf-panel-header">
          <h2 id="cf-sym-select-title" className="cf-panel-title">Select a repository</h2>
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
                <SymbolIcon size={18} />
              </span>
              <p className="cf-empty-title">No analyzed repositories available</p>
              <p>Analyze and index a repository first to search its symbols and static references.</p>
            </div>
          )}
          {!isProjectHistoryLoading && projectHistory.length > 0 && (
            <ul className="cf-list">
              {projectHistory.map((item) => (
                <li key={item.id}>
                  <button
                    type="button"
                    className="cf-list-btn"
                    onClick={() => onSelectProject(item.id, 'symbols')}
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

  const results = currentSearch.data?.results || [];

  return (
    <div className="cf-stack">
      <section className="cf-panel">
        <div className="cf-panel-header">
          <div className="cf-symbols-header-bar" style={{ width: '100%' }}>
            <div className="cf-title-group">
              <span className="cf-status-dot" aria-hidden="true" />
              <span className="cf-panel-title">{activeAnalysis.project_name}</span>
              <span className="cf-badge">{formatSourceTypeBadge(activeAnalysis.source_type)}</span>
              {currentStatus.data && (
                <span className="cf-badge">
                  {currentStatus.data.total_symbols} symbols · {currentStatus.data.indexed_files} files
                </span>
              )}
            </div>
            <div className="cf-inline-actions">
              <button
                type="button"
                className="cf-btn cf-btn-secondary cf-btn-sm"
                onClick={handleRebuildSymbols}
                disabled={isRebuilding || currentStatus.status === 'loading'}
              >
                <RefreshIcon size={13} />
                <span>{isRebuilding ? 'Rebuilding...' : 'Rebuild symbols'}</span>
              </button>
              <button type="button" className="cf-btn cf-btn-ghost cf-btn-sm" onClick={onOpenProjects}>
                Change repository
              </button>
            </div>
          </div>
        </div>
        {rebuildError && (
          <div className="cf-panel-body">
            <div className="cf-alert cf-alert-error" role="alert">{rebuildError}</div>
          </div>
        )}
      </section>

      {currentStatus.status === 'loading' && (
        <section className="cf-panel">
          <div className="cf-panel-body cf-skeleton-stack" role="status" aria-label="Loading symbol index status">
            <div className="cf-alert cf-alert-info">Loading repository symbol index...</div>
            <div className="cf-skeleton cf-skeleton-row" />
          </div>
        </section>
      )}

      {currentStatus.status === 'error' && (
        <section className="cf-panel">
          <div className="cf-panel-body">
            <div className="cf-alert cf-alert-error cf-alert-row" role="alert">
              <span>{currentStatus.error}</span>
              <button
                type="button"
                className="cf-btn cf-btn-secondary cf-btn-sm"
                onClick={() => setStatusTick((n) => n + 1)}
              >
                Retry
              </button>
            </div>
          </div>
        </section>
      )}

      {currentStatus.status === 'ready' && currentStatus.data?.status === 'failed' && (
        <section className="cf-panel">
          <div className="cf-panel-body">
            <div className="cf-alert cf-alert-error cf-alert-row" role="alert">
              <span>Symbol indexing failed for this repository. Try rebuilding the symbol index.</span>
              <button type="button" className="cf-btn cf-btn-secondary cf-btn-sm" onClick={handleRebuildSymbols}>
                Rebuild symbols
              </button>
            </div>
          </div>
        </section>
      )}

      {currentStatus.status === 'ready' && (currentStatus.data?.status === 'empty' || currentStatus.data?.status === 'not_built') && (
        <section className="cf-panel">
          <div className="cf-empty">
            <span className="cf-empty-icon" aria-hidden="true">
              <SymbolIcon size={18} />
            </span>
            <p className="cf-empty-title">
              {currentStatus.data.status === 'empty' ? 'No extractable symbols found' : 'Symbol index not built'}
            </p>
            <p>
              {currentStatus.data.status === 'empty'
                ? 'This repository was scanned cleanly but contains no supported Python or JS/TS symbol definitions.'
                : 'Click Rebuild symbols above to extract symbols from the indexed repository chunks.'}
            </p>
          </div>
        </section>
      )}

      {currentStatus.status === 'ready' && currentStatus.data?.status === 'ready' && (
        <div className="cf-symbols-grid">
          <section className="cf-panel" aria-label="Search symbols">
            <div className="cf-panel-header">
              <h2 className="cf-panel-title">Search symbols</h2>
              <span className="cf-editor-meta">{currentStatus.data.total_symbols} indexed</span>
            </div>
            <div className="cf-panel-body cf-symbols-search-panel">
              <div className="cf-symbols-search-input-wrap">
                <label htmlFor="cfSymbolQuery" className="cf-sr-only">Search symbols by name</label>
                <span className="cf-symbols-search-icon" aria-hidden="true">
                  <SearchIcon size={14} />
                </span>
                <input
                  id="cfSymbolQuery"
                  type="search"
                  className="cf-input cf-symbols-search-input"
                  value={queryInput}
                  onChange={(e) => setQueryInput(e.target.value)}
                  placeholder="Search functions, classes, methods..."
                  autoComplete="off"
                />
              </div>

              <div className="cf-symbols-filters">
                <div>
                  <label htmlFor="cfSymbolLang" className="cf-sr-only">Filter by language</label>
                  <select
                    id="cfSymbolLang"
                    className="cf-select cf-select-compact"
                    style={{ width: '100%' }}
                    value={languageFilter}
                    onChange={(e) => setLanguageFilter(e.target.value)}
                  >
                    <option value="all">All languages</option>
                    {availableLanguages.map((lang) => (
                      <option key={lang} value={lang}>
                        {lang} ({currentStatus.data.by_language[lang]})
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="cfSymbolKind" className="cf-sr-only">Filter by symbol kind</label>
                  <select
                    id="cfSymbolKind"
                    className="cf-select cf-select-compact"
                    style={{ width: '100%' }}
                    value={kindFilter}
                    onChange={(e) => setKindFilter(e.target.value)}
                  >
                    <option value="all">All kinds</option>
                    {availableKinds.map((k) => (
                      <option key={k} value={k}>
                        {k} ({currentStatus.data.by_kind[k]})
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              {!trimmedQuery && (
                <div className="cf-empty" style={{ padding: '24px 12px' }}>
                  <p className="cf-empty-title">Type a symbol name</p>
                  <p>Search exact, prefix, or partial Python and JS/TS symbol names scoped to this repository.</p>
                </div>
              )}

              {trimmedQuery && currentSearch.status === 'loading' && (
                <div className="cf-skeleton-stack" role="status" aria-label="Searching symbols">
                  <div className="cf-skeleton cf-skeleton-row" />
                  <div className="cf-skeleton cf-skeleton-row" />
                </div>
              )}

              {trimmedQuery && currentSearch.status === 'error' && (
                <div className="cf-alert cf-alert-error" role="alert">{currentSearch.error}</div>
              )}

              {trimmedQuery && currentSearch.status === 'ready' && (
                <>
                  <div className="cf-symbols-result-meta" role="status">
                    <span>
                      {currentSearch.data.total_matches} match{currentSearch.data.total_matches === 1 ? '' : 'es'}
                      {currentSearch.data.total_matches > results.length
                        ? ` (showing ${results.length})`
                        : ''}
                    </span>
                    {results.length > 0 && <span>↑↓ to navigate</span>}
                  </div>

                  {results.length === 0 ? (
                    <div className="cf-empty" style={{ padding: '24px 12px' }}>
                      <p className="cf-empty-title">No matching symbols</p>
                      <p>No symbols matched &ldquo;{trimmedQuery}&rdquo; with the selected filters.</p>
                    </div>
                  ) : (
                    <ul className="cf-symbols-results" aria-label="Symbol search results">
                      {results.map((sym, idx) => {
                        const isSelected = activeSymbol?.symbol_id === sym.symbol_id;
                        return (
                          <li key={sym.symbol_id}>
                            <button
                              ref={(el) => { resultRefs.current[idx] = el; }}
                              type="button"
                              className={`cf-symbol-row ${isSelected ? 'is-selected' : ''}`}
                              onClick={() => handleSelectSymbol(sym)}
                              onKeyDown={(e) => handleResultKeyDown(e, idx, results)}
                              aria-pressed={isSelected}
                            >
                              <div className="cf-symbol-row-top">
                                <span className="cf-symbol-name" title={sym.qualified_name}>
                                  {sym.name}
                                </span>
                                <span className="cf-symbol-kind-label">{sym.kind}</span>
                              </div>
                              <span className="cf-symbol-row-path" title={`${sym.file_path}:${sym.start_line}`}>
                                {sym.file_path}:{sym.start_line}
                              </span>
                              <div className="cf-symbol-row-foot">
                                <span>{sym.language} · {sym.confidence}</span>
                                <span className={sym.match_type === 'exact' ? 'cf-symbol-match-exact' : ''}>
                                  {sym.match_type}
                                </span>
                              </div>
                            </button>
                          </li>
                        );
                      })}
                    </ul>
                  )}
                </>
              )}
            </div>
          </section>

          <SymbolDetailPanel
            symbol={activeSymbol}
            refsState={activeRefsState}
            sourceState={activeSourceState}
            activeSourceTarget={activeSourceTarget}
            onSelectSourceLine={handleSelectSourceLine}
            onRetryRefs={() => setRefsRetryTick((n) => n + 1)}
            onOpenInArchitecture={(fileId) => onOpenInArchitecture(fileId, false)}
            onAnalyzeImpact={(fileId) => onOpenInArchitecture(fileId, true)}
          />
        </div>
      )}
    </div>
  );
}
