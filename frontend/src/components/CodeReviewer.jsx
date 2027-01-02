import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import AppShell from './AppShell';
import CodeReviewWorkspace from './CodeReviewWorkspace';
import CommandPalette from './CommandPalette';
import {
  API_BASE_URL,
  extractActiveAnalysis,
  parseProjectReview,
} from '../utils/format';
import '../styles/workspace.css';

const OverviewWorkspace = lazy(() => import('./OverviewWorkspace'));
const GroundedReviewWorkspace = lazy(() => import('./GroundedReviewWorkspace'));
const ProjectsWorkspace = lazy(() => import('./ProjectsWorkspace'));
const ArchitectureWorkspace = lazy(() => import('./ArchitectureWorkspace'));
const SymbolsWorkspace = lazy(() => import('./SymbolsWorkspace'));
const AssistantWorkspace = lazy(() => import('./AssistantWorkspace'));
const HistoryWorkspace = lazy(() => import('./HistoryWorkspace'));

const GITHUB_URL_PATTERN = /^https?:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+(?:\/|\.git)?$/i;

const VIEW_META = {
  overview: {
    title: 'Overview',
    subtitle: 'Recent activity and quick actions across your local workspace',
  },
  review: {
    title: 'Code Review',
    subtitle: 'Submit code snippets for structured AI-assisted review',
  },
  grounded: {
    title: 'Grounded Review',
    subtitle: 'Evidence-grounded code review with citation validation and repository context',
  },
  projects: {
    title: 'Projects',
    subtitle: 'Analyze local directories, ZIP archives, and public GitHub repositories',
  },
  architecture: {
    title: 'Architecture Explorer',
    subtitle: 'Deterministic module symbols, resolved imports, and dependency graph',
  },
  symbols: {
    title: 'Symbols',
    subtitle: 'Search repository symbol definitions, source lines, and static references',
  },
  assistant: {
    title: 'Repository Assistant',
    subtitle: 'Ask questions grounded strictly in indexed repository evidence',
  },
  history: {
    title: 'History',
    subtitle: 'Browse saved code reviews and project analyses',
  },
};

function isCanceledError(err) {
  return axios.isCancel(err) || err?.code === 'ERR_CANCELED' || err?.name === 'CanceledError';
}

export default function CodeReviewer() {
  const [activeView, setActiveView] = useState('review');
  const [architectureTarget, setArchitectureTarget] = useState(null);
  const [isPaletteOpen, setIsPaletteOpen] = useState(false);
  const [theme, setTheme] = useState(() => {
    try {
      const saved = window.localStorage.getItem('cf-theme');
      return saved === 'light' ? 'light' : 'dark';
    } catch {
      return 'dark';
    }
  });

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    try {
      window.localStorage.setItem('cf-theme', theme);
    } catch {
      // ignore storage errors in restricted contexts
    }
  }, [theme]);

  const handleToggleTheme = () => {
    setTheme((prev) => (prev === 'light' ? 'dark' : 'light'));
  };

  // Code review state
  const [code, setCode] = useState('');
  const [language, setLanguage] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [review, setReview] = useState(null);
  const [error, setError] = useState('');

  // Grounded review workspace state (kept in memory across workspace switches; never persisted to localStorage)
  const [groundedState, setGroundedState] = useState({
    code: '',
    language: '',
    filePath: '',
    query: '',
    maxEvidenceItems: 16,
    maxContextChars: 16000,
    allowSemantic: false,
    useStandalone: true,
    reviewStatus: 'idle',
    response: null,
    error: '',
    selectedFindingId: null,
    severityFilter: 'all',
    groundingFilter: 'all',
    evidenceDetailsState: { status: 'idle', data: null, error: '' },
    sourcePreviewState: { status: 'idle', data: null, error: '' },
  });

  // History state
  const [history, setHistory] = useState([]);
  const [isHistoryLoading, setIsHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState('');

  // Project analysis state
  const [projectPath, setProjectPath] = useState('.');
  const [projectZip, setProjectZip] = useState(null);
  const [githubUrl, setGithubUrl] = useState('');
  const [githubRef, setGithubRef] = useState('');
  const [projectScan, setProjectScan] = useState(null);
  const [projectReview, setProjectReview] = useState(null);
  const [projectReviewRaw, setProjectReviewRaw] = useState('');
  const [repositoryMetadata, setRepositoryMetadata] = useState(null);
  const [activeAnalysis, setActiveAnalysis] = useState(null);
  const [isProjectLoading, setIsProjectLoading] = useState(false);
  const [projectError, setProjectError] = useState('');
  const [zipError, setZipError] = useState('');
  const [githubError, setGithubError] = useState('');

  // Project history state
  const [projectHistory, setProjectHistory] = useState([]);
  const [isProjectHistoryLoading, setIsProjectHistoryLoading] = useState(false);
  const [projectHistoryError, setProjectHistoryError] = useState('');

  const historySelectAbortRef = useRef(null);
  const historySelectSeqRef = useRef(0);

  const loadHistory = async () => {
    setIsHistoryLoading(true);
    setHistoryError('');
    try {
      const response = await axios.get(`${API_BASE_URL}/api/reviews`);
      setHistory(response.data || []);
    } catch (err) {
      setHistoryError('Failed to load review history.');
      console.error(err);
    } finally {
      setIsHistoryLoading(false);
    }
  };

  const loadProjectHistory = async () => {
    setIsProjectHistoryLoading(true);
    setProjectHistoryError('');
    try {
      const response = await axios.get(`${API_BASE_URL}/api/projects`);
      setProjectHistory(response.data || []);
    } catch (err) {
      setProjectHistoryError('Failed to load project analysis history.');
      console.error(err);
    } finally {
      setIsProjectHistoryLoading(false);
    }
  };

  useEffect(() => {
    // Initial history synchronization with the backend.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    loadHistory();
    loadProjectHistory();

    return () => {
      historySelectAbortRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    const handleGlobalKeyDown = (event) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k' && !event.isComposing) {
        event.preventDefault();
        setIsPaletteOpen((prev) => !prev);
      }
    };
    window.addEventListener('keydown', handleGlobalKeyDown);
    return () => window.removeEventListener('keydown', handleGlobalKeyDown);
  }, []);

  const resetProjectResultState = () => {
    setProjectScan(null);
    setProjectReview(null);
    setProjectReviewRaw('');
    setRepositoryMetadata(null);
    setActiveAnalysis(null);
  };

  const applyProjectAnalysisResponse = (data) => {
    const projectMap = data?.project_map || null;
    const reviewText = data?.review || '';
    setProjectScan(projectMap);
    setProjectReviewRaw(reviewText);
    setProjectReview(parseProjectReview(reviewText));
    setRepositoryMetadata(data?.repository_metadata || null);
    setActiveAnalysis(extractActiveAnalysis(data));
  };

  const handleReviewSubmit = async (event) => {
    event.preventDefault();
    if (isLoading) {
      return;
    }
    if (!code.trim()) {
      setError('Please paste some code to review.');
      return;
    }

    setIsLoading(true);
    setError('');
    setReview(null);

    try {
      const payload = { code };
      if (language) {
        payload.language = language;
      }
      const response = await axios.post(`${API_BASE_URL}/api/review`, payload);
      setReview(response.data);
      await loadHistory();
    } catch (err) {
      setError('Failed to generate review. Please try again.');
      console.error(err);
    } finally {
      setIsLoading(false);
    }
  };

  const handleClearReview = () => {
    setCode('');
    setReview(null);
    setError('');
  };

  const handleOpenReviewFromHistory = (item) => {
    if (!item) {
      return;
    }
    const hasUnsavedChanges = code.trim().length > 0 && (!review || code !== review.code);
    if (
      hasUnsavedChanges
      && typeof window.confirm === 'function'
      && !window.confirm('Replace your unsaved code in the editor with this saved review?')
    ) {
      return;
    }
    setReview(item);
    setCode(item.code || '');
    setLanguage(item.language && item.language !== 'unknown' ? item.language : '');
    setError('');
    setActiveView('review');
  };

  const handleProjectScan = async (event) => {
    event.preventDefault();
    if (!projectPath.trim()) {
      setProjectError('Please provide a project path to scan.');
      return;
    }

    historySelectAbortRef.current?.abort();
    historySelectSeqRef.current += 1;
    setIsProjectLoading(true);
    setProjectError('');
    setZipError('');
    setGithubError('');
    resetProjectResultState();

    try {
      const response = await axios.post(`${API_BASE_URL}/api/projects/scan`, {
        root_path: projectPath.trim(),
      });
      applyProjectAnalysisResponse(response.data);
      await loadProjectHistory();
    } catch (scanError) {
      setProjectError('Failed to scan the project. Please try again.');
      console.error(scanError);
    } finally {
      setIsProjectLoading(false);
    }
  };

  const handleZipUpload = async (event) => {
    event.preventDefault();
    if (!projectZip) {
      setZipError('Please choose a zip file to upload.');
      return;
    }

    historySelectAbortRef.current?.abort();
    historySelectSeqRef.current += 1;
    setIsProjectLoading(true);
    setZipError('');
    setProjectError('');
    setGithubError('');
    resetProjectResultState();

    try {
      const formData = new FormData();
      formData.append('file', projectZip);
      const response = await axios.post(`${API_BASE_URL}/api/projects/upload`, formData, {
        headers: {
          'Content-Type': 'multipart/form-data',
        },
      });
      applyProjectAnalysisResponse(response.data);
      await loadProjectHistory();
    } catch (uploadError) {
      setZipError('Failed to upload the zip file. Please try again.');
      console.error(uploadError);
    } finally {
      setIsProjectLoading(false);
    }
  };

  const handleGithubAnalysis = async (event) => {
    event.preventDefault();
    if (!githubUrl.trim()) {
      setGithubError('Please provide a public GitHub repository URL.');
      return;
    }
    if (!GITHUB_URL_PATTERN.test(githubUrl.trim())) {
      setGithubError('Enter a valid public GitHub repository URL (https://github.com/owner/repository).');
      return;
    }

    historySelectAbortRef.current?.abort();
    historySelectSeqRef.current += 1;
    setIsProjectLoading(true);
    setGithubError('');
    setProjectError('');
    setZipError('');
    resetProjectResultState();

    try {
      const response = await axios.post(`${API_BASE_URL}/api/projects/github`, {
        repository_url: githubUrl.trim(),
        ref: githubRef.trim() || null,
      });
      applyProjectAnalysisResponse(response.data);
      await loadProjectHistory();
    } catch (githubAnalysisError) {
      const detail = githubAnalysisError.response?.data?.detail;
      setGithubError(
        typeof detail === 'string' && detail.trim()
          ? detail
          : 'Failed to analyze the GitHub repository.',
      );
      console.error(githubAnalysisError);
    } finally {
      setIsProjectLoading(false);
    }
  };

  const handleProjectHistorySelect = async (analysisId, targetView = 'projects') => {
    if (!analysisId) {
      return;
    }

    // Cancel any earlier in-flight history fetch to prevent stale cross-repo overwrites.
    historySelectAbortRef.current?.abort();
    const controller = new AbortController();
    historySelectAbortRef.current = controller;
    const seq = ++historySelectSeqRef.current;

    setActiveView(targetView);
    setIsProjectLoading(true);
    setProjectError('');
    setZipError('');
    setGithubError('');
    resetProjectResultState();

    try {
      const response = await axios.get(`${API_BASE_URL}/api/projects/${analysisId}`, {
        signal: controller.signal,
      });
      if (controller.signal.aborted || historySelectSeqRef.current !== seq) {
        return;
      }
      applyProjectAnalysisResponse(response.data);
      if (response.data?.source_type === 'github' && response.data?.source_locator) {
        setGithubUrl(response.data.source_locator);
        setGithubRef(response.data.source_ref || '');
      }
    } catch (err) {
      if (isCanceledError(err) || historySelectSeqRef.current !== seq) {
        return;
      }
      setProjectError('Failed to load the project analysis.');
      console.error(err);
    } finally {
      if (historySelectSeqRef.current === seq) {
        setIsProjectLoading(false);
      }
    }
  };

  const meta = VIEW_META[activeView] || VIEW_META.review;

  return (
    <AppShell
      activeView={activeView}
      onSelectView={setActiveView}
      title={meta.title}
      subtitle={meta.subtitle}
      activeAnalysis={activeAnalysis}
      onOpenCommandPalette={() => setIsPaletteOpen(true)}
      theme={theme}
      onToggleTheme={handleToggleTheme}
    >
      {activeView === 'overview' && (
        <Suspense fallback={<div className="cf-alert cf-alert-info" role="status">Loading overview...</div>}>
          <OverviewWorkspace
            history={history}
            projectHistory={projectHistory}
            activeAnalysis={activeAnalysis}
            isHistoryLoading={isHistoryLoading}
            isProjectHistoryLoading={isProjectHistoryLoading}
            onNavigate={setActiveView}
            onSelectReview={handleOpenReviewFromHistory}
            onSelectProject={handleProjectHistorySelect}
          />
        </Suspense>
      )}

      {activeView === 'review' && (
        <CodeReviewWorkspace
          code={code}
          onCodeChange={setCode}
          language={language}
          onLanguageChange={setLanguage}
          isLoading={isLoading}
          error={error}
          review={review}
          onSubmit={handleReviewSubmit}
          onClear={handleClearReview}
        />
      )}

      {activeView === 'grounded' && (
        <Suspense fallback={<div className="cf-alert cf-alert-info" role="status">Loading grounded review...</div>}>
          <GroundedReviewWorkspace
            state={groundedState}
            onStateChange={setGroundedState}
            activeAnalysis={activeAnalysis}
            projectHistory={projectHistory}
            isProjectHistoryLoading={isProjectHistoryLoading}
            apiBaseUrl={API_BASE_URL}
            onSelectProject={handleProjectHistorySelect}
            onOpenProjects={() => setActiveView('projects')}
            onOpenInArchitecture={(fileId, openImpact = false) => {
              if (activeAnalysis?.id && fileId) {
                setArchitectureTarget({
                  analysisId: activeAnalysis.id,
                  fileId,
                  openImpact: Boolean(openImpact),
                  nonce: Date.now(),
                });
              }
              setActiveView('architecture');
            }}
            onOpenInSymbols={() => setActiveView('symbols')}
          />
        </Suspense>
      )}

      {activeView === 'projects' && (
        <Suspense fallback={<div className="cf-alert cf-alert-info" role="status">Loading projects workspace...</div>}>
          <ProjectsWorkspace
            projectPath={projectPath}
            onProjectPathChange={setProjectPath}
            projectZip={projectZip}
            onProjectZipChange={setProjectZip}
            githubUrl={githubUrl}
            onGithubUrlChange={setGithubUrl}
            githubRef={githubRef}
            onGithubRefChange={setGithubRef}
            isProjectLoading={isProjectLoading}
            projectError={projectError}
            zipError={zipError}
            githubError={githubError}
            onProjectScan={handleProjectScan}
            onZipUpload={handleZipUpload}
            onGithubAnalysis={handleGithubAnalysis}
            projectScan={projectScan}
            projectReview={projectReview}
            projectReviewRaw={projectReviewRaw}
            repositoryMetadata={repositoryMetadata}
            activeAnalysis={activeAnalysis}
            apiBaseUrl={API_BASE_URL}
            onOpenAssistant={() => setActiveView('assistant')}
          />
        </Suspense>
      )}

      {activeView === 'architecture' && (
        <Suspense fallback={<div className="cf-alert cf-alert-info" role="status">Loading architecture explorer...</div>}>
          <ArchitectureWorkspace
            activeAnalysis={activeAnalysis}
            projectHistory={projectHistory}
            isProjectHistoryLoading={isProjectHistoryLoading}
            apiBaseUrl={API_BASE_URL}
            onSelectProject={handleProjectHistorySelect}
            onOpenProjects={() => setActiveView('projects')}
            initialTarget={architectureTarget}
          />
        </Suspense>
      )}

      {activeView === 'symbols' && (
        <Suspense fallback={<div className="cf-alert cf-alert-info" role="status">Loading symbols workspace...</div>}>
          <SymbolsWorkspace
            activeAnalysis={activeAnalysis}
            projectHistory={projectHistory}
            isProjectHistoryLoading={isProjectHistoryLoading}
            apiBaseUrl={API_BASE_URL}
            onSelectProject={handleProjectHistorySelect}
            onOpenProjects={() => setActiveView('projects')}
            onOpenInArchitecture={(fileId, openImpact = false) => {
              if (activeAnalysis?.id && fileId) {
                setArchitectureTarget({
                  analysisId: activeAnalysis.id,
                  fileId,
                  openImpact: Boolean(openImpact),
                  nonce: Date.now(),
                });
              }
              setActiveView('architecture');
            }}
          />
        </Suspense>
      )}

      {activeView === 'assistant' && (
        <Suspense fallback={<div className="cf-alert cf-alert-info" role="status">Loading repository assistant...</div>}>
          <AssistantWorkspace
            activeAnalysis={activeAnalysis}
            projectHistory={projectHistory}
            isProjectHistoryLoading={isProjectHistoryLoading}
            apiBaseUrl={API_BASE_URL}
            onSelectProject={handleProjectHistorySelect}
            onOpenProjects={() => setActiveView('projects')}
          />
        </Suspense>
      )}

      {activeView === 'history' && (
        <Suspense fallback={<div className="cf-alert cf-alert-info" role="status">Loading history...</div>}>
          <HistoryWorkspace
            history={history}
            isHistoryLoading={isHistoryLoading}
            historyError={historyError}
            projectHistory={projectHistory}
            isProjectHistoryLoading={isProjectHistoryLoading}
            projectHistoryError={projectHistoryError}
            onOpenReview={handleOpenReviewFromHistory}
            onSelectProject={handleProjectHistorySelect}
            onRefreshReviews={loadHistory}
            onRefreshProjects={loadProjectHistory}
          />
        </Suspense>
      )}

      <CommandPalette
        isOpen={isPaletteOpen}
        onClose={() => setIsPaletteOpen(false)}
        onNavigate={setActiveView}
        projects={projectHistory}
        reviews={history}
        onSelectProject={handleProjectHistorySelect}
        onSelectReview={handleOpenReviewFromHistory}
      />
    </AppShell>
  );
}
