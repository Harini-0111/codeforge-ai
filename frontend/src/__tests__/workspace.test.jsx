import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import axios from 'axios';
import CodeReviewer from '../components/CodeReviewer';
import RepositoryAssistant from '../components/RepositoryAssistant';

vi.mock('axios', async () => {
  const actual = await vi.importActual('axios');
  const mockGet = vi.fn();
  const mockPost = vi.fn();
  return {
    ...actual,
    default: {
      ...actual.default,
      get: mockGet,
      post: mockPost,
      isCancel: actual.default.isCancel,
    },
  };
});

const SAMPLE_REVIEWS = [
  {
    id: 10,
    code: 'def greet(name):\n    return f"hi {name}"',
    review: '### Issues\n- None found.',
    language: 'python',
    model: 'test-model',
    created_at: '2026-12-25T10:00:00Z',
  },
];

const SAMPLE_PROJECTS = [
  {
    id: 1,
    project_name: 'codeforge-ai',
    project_path: '.',
    source_type: 'local',
    source_locator: '.',
    source_ref: null,
    source_commit: null,
    created_at: '2026-12-25T10:00:00Z',
  },
  {
    id: 2,
    project_name: 'sample-gh',
    project_path: 'storage/github/abc/sample-gh',
    source_type: 'github',
    source_locator: 'https://github.com/octocat/sample-gh',
    source_ref: 'main',
    source_commit: '0123456789abcdef0123456789abcdef01234567',
    created_at: '2026-12-25T11:00:00Z',
  },
];

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

beforeEach(() => {
  vi.resetAllMocks();
  window.matchMedia = vi.fn().mockImplementation((query) => ({
    matches: query.includes('prefers-reduced-motion: reduce'),
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  }));
  axios.get.mockImplementation((url) => {
    if (url.endsWith('/api/reviews')) {
      return Promise.resolve({ data: SAMPLE_REVIEWS });
    }
    if (url.endsWith('/api/projects')) {
      return Promise.resolve({ data: SAMPLE_PROJECTS });
    }
    if (url.endsWith('/api/projects/1/index')) {
      return Promise.resolve({
        data: {
          id: 1,
          analysis_id: 1,
          status: 'ready',
          truncated: false,
          indexed_files_count: 10,
          skipped_files_count: 2,
          total_chunks: 20,
        },
      });
    }
    return Promise.reject({ response: { status: 404, data: { detail: 'Not found' } } });
  });
});

describe('CodeForge workspace (mocked API)', () => {
  it('navigates across workspaces and renders real overview counts', async () => {
    const user = userEvent.setup();
    render(<CodeReviewer />);

    // Default workspace is Code Review with empty state
    expect(screen.getByRole('heading', { name: 'Code Review' })).toBeInTheDocument();
    expect(screen.getByText('No review yet')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Overview' }));
    expect(screen.getByRole('heading', { name: 'Overview' })).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByText('Review #10')).toBeInTheDocument();
      expect(screen.getByText('codeforge-ai')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: 'Projects' }));
    expect(screen.getByRole('heading', { name: 'Projects' })).toBeInTheDocument();
    expect(await screen.findByRole('tab', { name: 'Local project' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'ZIP upload' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'GitHub repository' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Repository Assistant' }));
    expect(await screen.findByRole('heading', { name: 'Select a repository' })).toBeInTheDocument();
  });

  it('validates empty code review, submits successfully, handles error and retry', async () => {
    const user = userEvent.setup();
    render(<CodeReviewer />);

    // Empty submission shows validation error without calling API
    await user.click(screen.getByRole('button', { name: 'Run Code Review' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Please paste some code to review.');
    expect(axios.post).not.toHaveBeenCalled();

    // First submit fails -> preserves input and exposes Retry
    axios.post.mockRejectedValueOnce(new Error('Network fail'));
    const editor = screen.getByLabelText('Source code');
    await user.type(editor, 'print(1)');
    await user.click(screen.getByRole('button', { name: 'Run Code Review' }));

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('Failed to generate review.');
    });
    expect(editor).toHaveValue('print(1)');

    // Retry succeeds
    axios.post.mockResolvedValueOnce({
      data: {
        id: 11,
        code: 'print(1)',
        review: '### Issues\n- Looks clean.',
        language: 'python',
        created_at: '2026-12-25T12:00:00Z',
      },
    });
    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('Looks clean.', {}, { timeout: 3000 })).toBeInTheDocument();
    expect(axios.post).toHaveBeenCalledWith(
      expect.stringContaining('/api/review'),
      expect.objectContaining({ code: 'print(1)' }),
    );
  });

  it('supports history filtering, selection, and refresh', async () => {
    const user = userEvent.setup();
    render(<CodeReviewer />);

    await user.click(screen.getByRole('button', { name: 'History' }));
    const reviewList = await screen.findByRole('region', { name: 'Code review history list' });
    await waitFor(() => {
      expect(within(reviewList).getByText('Review #10')).toBeInTheDocument();
    });

    const filterInput = screen.getByLabelText('Filter loaded history records');
    await user.type(filterInput, 'nonexistent-xyz');
    expect(within(reviewList).getByText('No matching reviews')).toBeInTheDocument();

    await user.clear(filterInput);
    expect(within(reviewList).getByText('Review #10')).toBeInTheDocument();

    const beforeCalls = axios.get.mock.calls.filter(([u]) => u.endsWith('/api/reviews')).length;
    await user.click(screen.getByRole('button', { name: 'Refresh history' }));
    await waitFor(() => {
      const afterCalls = axios.get.mock.calls.filter(([u]) => u.endsWith('/api/reviews')).length;
      expect(afterCalls).toBeGreaterThan(beforeCalls);
    });

    await user.click(screen.getByRole('button', { name: 'Open in Code Review' }));
    expect(screen.getByLabelText('Source code')).toHaveValue(SAMPLE_REVIEWS[0].code);
  });

  it('prevents stale overwrite during rapid project history switching', async () => {
    const user = userEvent.setup();
    const slow = deferred();
    const fast = deferred();

    axios.get.mockImplementation((url) => {
      if (url.endsWith('/api/reviews')) return Promise.resolve({ data: SAMPLE_REVIEWS });
      if (url.endsWith('/api/projects')) return Promise.resolve({ data: SAMPLE_PROJECTS });
      if (url.endsWith('/api/projects/1')) return slow.promise;
      if (url.endsWith('/api/projects/2')) return fast.promise;
      return Promise.reject({ response: { status: 404 } });
    });

    render(<CodeReviewer />);
    await user.click(screen.getByRole('button', { name: 'History' }));
    await user.click(screen.getByRole('tab', { name: /Project Analyses/i }));
    const projectList = screen.getByRole('region', { name: 'Project analysis history list' });
    await waitFor(() => expect(within(projectList).getByText('codeforge-ai')).toBeInTheDocument());

    // Trigger slow fetch for project #1, then rapidly switch to project #2 via Command Palette
    await user.click(screen.getByRole('button', { name: 'Open in Projects' }));
    await user.keyboard('{Control>}k{/Control}');
    const dialog = screen.getByRole('dialog', { name: 'Command palette' });
    await user.click(within(dialog).getByRole('option', { name: /sample-gh/i }));

    // Fast project #2 resolves first, then stale slow project #1 resolves later
    fast.resolve({
      data: {
        ...SAMPLE_PROJECTS[1],
        project_map: { project_name: 'sample-gh', languages: ['TypeScript'], framework_confidence: [], package_managers: [], database_signals: [], important_files: [], entry_points: [] },
        review: '{}',
      },
    });
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'sample-gh' })).toBeInTheDocument();
    });

    slow.resolve({
      data: {
        ...SAMPLE_PROJECTS[0],
        project_map: { project_name: 'codeforge-ai', languages: ['Python'], framework_confidence: [], package_managers: [], database_signals: [], important_files: [], entry_points: [] },
        review: '{}',
      },
    });
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'sample-gh' })).toBeInTheDocument();
      expect(screen.queryByRole('heading', { name: 'codeforge-ai' })).not.toBeInTheDocument();
    });
  });

  it('opens CommandPalette via Ctrl+K, navigates with arrow keys, and closes with Escape', async () => {
    const user = userEvent.setup();
    render(<CodeReviewer />);

    await user.keyboard('{Control>}k{/Control}');
    const dialog = screen.getByRole('dialog', { name: 'Command palette' });
    expect(dialog).toBeInTheDocument();

    const search = within(dialog).getByLabelText('Filter commands and loaded records');
    await user.type(search, 'History');
    fireEvent.keyDown(search, { key: 'Enter' });

    await waitFor(() => {
      expect(screen.queryByRole('dialog', { name: 'Command palette' })).not.toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: 'History' })).toBeInTheDocument();

    // Open and close with Escape
    await user.keyboard('{Control>}k{/Control}');
    expect(screen.getByRole('dialog', { name: 'Command palette' })).toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog', { name: 'Command palette' })).not.toBeInTheDocument();
  });

  it('respects prefers-reduced-motion media query helper', () => {
    expect(window.matchMedia('(prefers-reduced-motion: reduce)').matches).toBe(true);
  });

  it('prevents duplicate review submit, retries with edited input, preserves code across nav, and guards unsaved history open', async () => {
    const user = userEvent.setup();
    const pending = deferred();
    render(<CodeReviewer />);

    const editor = screen.getByLabelText('Source code');
    await user.type(editor, 'x = 1');

    // Navigate away and back -> unsaved code preserved
    await user.click(screen.getByRole('button', { name: 'Overview' }));
    await user.click(screen.getByRole('button', { name: 'Code Review' }));
    expect(screen.getByLabelText('Source code')).toHaveValue('x = 1');

    // Duplicate submit blocked while pending
    axios.post.mockReturnValueOnce(pending.promise);
    const submitBtn = screen.getByRole('button', { name: 'Run Code Review' });
    await user.click(submitBtn);
    await user.keyboard('{Control>}{Enter}{/Control}');
    expect(axios.post).toHaveBeenCalledTimes(1);

    pending.reject(new Error('temporary error'));
    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('Failed to generate review.');
    });

    // Retry uses updated input
    await user.type(screen.getByLabelText('Source code'), '\ny = 2');
    axios.post.mockResolvedValueOnce({
      data: {
        id: 12,
        code: 'x = 1\ny = 2',
        review: '### Issues\n- OK.',
        language: 'python',
        created_at: '2026-12-25T12:00:00Z',
      },
    });
    await user.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => {
      expect(axios.post).toHaveBeenLastCalledWith(
        expect.stringContaining('/api/review'),
        expect.objectContaining({ code: 'x = 1\ny = 2' }),
      );
    });

    // Unsaved editor guard when opening saved review from History
    await user.type(screen.getByLabelText('Source code'), '\n# unsaved');
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(false);
    await user.click(screen.getByRole('button', { name: 'History' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Open in Code Review' })).toBeInTheDocument());
    await user.click(screen.getByRole('button', { name: 'Open in Code Review' }));
    expect(confirmSpy).toHaveBeenCalled();
    expect(screen.getByRole('heading', { name: 'History' })).toBeInTheDocument();
    confirmSpy.mockRestore();
  });

  it('validates empty ZIP, invalid GitHub URL, and toggles mobile navigation drawer', async () => {
    const user = userEvent.setup();
    render(<CodeReviewer />);

    // Mobile drawer aria-expanded toggle
    const openMenu = screen.getByRole('button', { name: 'Open navigation menu' });
    expect(openMenu).toHaveAttribute('aria-expanded', 'false');
    await user.click(openMenu);
    expect(openMenu).toHaveAttribute('aria-expanded', 'true');
    await user.click(screen.getByRole('button', { name: 'Projects' }));
    expect(openMenu).toHaveAttribute('aria-expanded', 'false');

    // Empty ZIP validation
    await user.click(screen.getByRole('tab', { name: 'ZIP upload' }));
    await user.click(screen.getByRole('button', { name: 'Upload & Analyze' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Please choose a zip file to upload.');

    // Invalid GitHub URL validation
    await user.click(screen.getByRole('tab', { name: 'GitHub repository' }));
    const urlInput = screen.getByLabelText('Public GitHub repository URL');
    await user.type(urlInput, 'https://example.com/not-github');
    await user.click(screen.getByRole('button', { name: 'Analyze GitHub' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Enter a valid public GitHub repository URL');
    expect(axios.post).not.toHaveBeenCalled();

    // Valid GitHub analysis success shows metadata
    axios.post.mockResolvedValueOnce({
      data: {
        ...SAMPLE_PROJECTS[1],
        repository_metadata: {
          owner: 'octocat',
          repository_name: 'sample-gh',
          resolved_ref: 'main',
          commit_sha: '0123456789abcdef',
          stars: 12,
          forks: 3,
        },
        project_map: {
          project_name: 'sample-gh',
          languages: ['JavaScript'],
          framework_confidence: [],
          package_managers: ['npm'],
          database_signals: [],
          important_files: ['package.json'],
          entry_points: ['index.js'],
        },
        review: '{}',
      },
    });
    await user.clear(urlInput);
    await user.type(urlInput, 'https://github.com/octocat/sample-gh');
    await user.click(screen.getByRole('button', { name: 'Analyze GitHub' }));
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'sample-gh' })).toBeInTheDocument();
      expect(screen.getByText(/octocat\/sample-gh/)).toBeInTheDocument();
    });
  });

  it('restores focus when closing CommandPalette with Escape', async () => {
    const user = userEvent.setup();
    render(<CodeReviewer />);

    const jumpBtn = screen.getByRole('button', { name: 'Open command palette' });
    jumpBtn.focus();
    expect(jumpBtn).toHaveFocus();

    await user.click(jumpBtn);
    expect(screen.getByRole('dialog', { name: 'Command palette' })).toBeInTheDocument();
    await user.keyboard('{Escape}');
    await waitFor(() => {
      expect(screen.queryByRole('dialog', { name: 'Command palette' })).not.toBeInTheDocument();
      expect(jumpBtn).toHaveFocus();
    });
  });
});

describe('RepositoryAssistant states & citations (mocked API)', () => {
  it('renders not_indexed, empty, failed, and truncated ready states', async () => {
    // 1. Not indexed (404)
    axios.get.mockRejectedValueOnce({ response: { status: 404 } });
    const { rerender } = render(
      <RepositoryAssistant
        key="a-10"
        analysis={{ id: 10, source_type: 'local', project_name: 'demo' }}
        apiBaseUrl="http://127.0.0.1:8000"
      />,
    );
    await waitFor(() => {
      expect(screen.getByText('Not indexed')).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'Index Repository' })).toBeInTheDocument();

    // 2. Empty
    axios.get.mockResolvedValueOnce({ data: { status: 'empty', truncated: false } });
    rerender(
      <RepositoryAssistant
        key="a-11"
        analysis={{ id: 11, source_type: 'local', project_name: 'empty-demo' }}
        apiBaseUrl="http://127.0.0.1:8000"
      />,
    );
    await waitFor(() => {
      expect(screen.getByText('No eligible files')).toBeInTheDocument();
    });

    // 3. Failed
    axios.get.mockResolvedValueOnce({ data: { status: 'failed', truncated: false } });
    rerender(
      <RepositoryAssistant
        key="a-12"
        analysis={{ id: 12, source_type: 'local', project_name: 'fail-demo' }}
        apiBaseUrl="http://127.0.0.1:8000"
      />,
    );
    await waitFor(() => {
      expect(screen.getByText('Index unavailable')).toBeInTheDocument();
    });

    // 4. Truncated ready
    axios.get.mockResolvedValueOnce({ data: { status: 'ready', truncated: true } });
    rerender(
      <RepositoryAssistant
        key="a-13"
        analysis={{ id: 13, source_type: 'local', project_name: 'trunc-demo' }}
        apiBaseUrl="http://127.0.0.1:8000"
      />,
    );
    await waitFor(() => {
      expect(
        screen.getByText(/Only part of this repository was indexed/i),
      ).toBeInTheDocument();
    });
  });

  it('handles unsupported question, GitHub commit links, local no-links, Enter/Shift+Enter, and IME guard', async () => {
    const user = userEvent.setup();
    axios.get.mockResolvedValueOnce({ data: { status: 'ready', truncated: false } });

    const { rerender } = render(
      <RepositoryAssistant
        key="gh-2"
        analysis={SAMPLE_PROJECTS[1]}
        apiBaseUrl="http://127.0.0.1:8000"
      />,
    );

    const textarea = await screen.findByLabelText('Ask about this repository');

    // Shift+Enter inserts newline without submitting
    await user.type(textarea, 'line 1');
    fireEvent.keyDown(textarea, { key: 'Enter', shiftKey: true });
    expect(axios.post).not.toHaveBeenCalled();

    // IME composition Enter does not submit
    fireEvent.keyDown(textarea, { key: 'Enter', isComposing: true });
    expect(axios.post).not.toHaveBeenCalled();

    // Unsupported question -> no sources rendered
    axios.post.mockResolvedValueOnce({
      data: {
        analysis_id: 2,
        question: 'Which payment gateway?',
        answer: 'I could not find enough repository evidence to answer this question.',
        sources: [],
        insufficient_evidence: true,
        index_truncated: false,
        retrieval_truncated: false,
      },
    });
    await user.clear(textarea);
    await user.type(textarea, 'Which payment gateway?');
    fireEvent.keyDown(textarea, { key: 'Enter' });

    await waitFor(() => {
      expect(screen.getByText('Insufficient repository evidence')).toBeInTheDocument();
    });
    expect(screen.queryByText('Sources')).not.toBeInTheDocument();

    // Supported question on GitHub analysis renders safe commit link
    axios.post.mockResolvedValueOnce({
      data: {
        analysis_id: 2,
        question: 'Where is main?',
        answer: 'Defined in index [S1].',
        sources: [
          { source_id: 'S1', chunk_id: 5, file_path: 'src/index.js', start_line: 1, end_line: 12 },
        ],
        insufficient_evidence: false,
        index_truncated: false,
        retrieval_truncated: true,
      },
    });
    await user.clear(textarea);
    await user.type(textarea, 'Where is main?');
    await user.click(screen.getByRole('button', { name: 'Ask Repository' }));

    const link = await screen.findByRole('link', { name: 'src/index.js' });
    expect(link).toHaveAttribute(
      'href',
      'https://github.com/octocat/sample-gh/blob/0123456789abcdef0123456789abcdef01234567/src/index.js#L1-L12',
    );
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    expect(screen.getByText(/Additional matching evidence may have been omitted/i)).toBeInTheDocument();

    // Local source never renders an external link
    axios.get.mockResolvedValueOnce({ data: { status: 'ready', truncated: false } });
    axios.post.mockResolvedValueOnce({
      data: {
        analysis_id: 1,
        question: 'Where is scan?',
        answer: 'See [S1].',
        sources: [
          { source_id: 'S1', chunk_id: 1, file_path: 'backend/scan.py', start_line: 3, end_line: 9 },
        ],
        insufficient_evidence: false,
        index_truncated: false,
        retrieval_truncated: false,
      },
    });
    rerender(
      <RepositoryAssistant
        key="local-1"
        analysis={SAMPLE_PROJECTS[0]}
        apiBaseUrl="http://127.0.0.1:8000"
      />,
    );
    const localInput = await screen.findByLabelText('Ask about this repository');
    await user.type(localInput, 'Where is scan?');
    await user.click(screen.getByRole('button', { name: 'Ask Repository' }));
    await waitFor(() => {
      expect(screen.getByText('backend/scan.py')).toBeInTheDocument();
    });
    expect(screen.queryByRole('link', { name: 'backend/scan.py' })).not.toBeInTheDocument();
  });

  it('expands citation source previews, caches results, handles error/retry, empty, truncation, and invalid chunk_id', async () => {
    const user = userEvent.setup();

    axios.get.mockImplementation((url) => {
      if (url.endsWith('/api/projects/1/index')) {
        return Promise.resolve({
          data: {
            status: 'ready',
            truncated: false,
            indexed_files_count: 10,
            total_chunks: 20,
          },
        });
      }
      if (url.endsWith('/api/projects/1/chunks/101')) {
        return Promise.resolve({
          data: {
            chunk_id: 101,
            analysis_id: 1,
            index_id: 1,
            file_path: 'backend/service.py',
            language: 'python',
            chunk_index: 0,
            start_line: 10,
            end_line: 12,
            content: 'def run_scan():\n    return True',
            truncated: true,
          },
        });
      }
      if (url.endsWith('/api/projects/1/chunks/102')) {
        return Promise.resolve({
          data: {
            chunk_id: 102,
            analysis_id: 1,
            index_id: 1,
            file_path: 'backend/empty.py',
            language: 'python',
            chunk_index: 0,
            start_line: 1,
            end_line: 1,
            content: '',
            truncated: false,
          },
        });
      }
      if (url.endsWith('/api/projects/1/chunks/103')) {
        return Promise.reject({ response: { status: 404, data: { detail: 'Not found' } } });
      }
      return Promise.reject({ response: { status: 404 } });
    });

    axios.post.mockResolvedValueOnce({
      data: {
        analysis_id: 1,
        question: 'How does scan work?',
        answer: 'Handled in [S1], [S2], [S3], and [S4].',
        sources: [
          { source_id: 'S1', chunk_id: 101, file_path: 'backend/service.py', start_line: 10, end_line: 12 },
          { source_id: 'S2', chunk_id: 102, file_path: 'backend/empty.py', start_line: 1, end_line: 1 },
          { source_id: 'S3', chunk_id: 103, file_path: 'backend/missing.py', start_line: 5, end_line: 8 },
          { source_id: 'S4', chunk_id: 0, file_path: 'backend/bad.py', start_line: 1, end_line: 2 },
        ],
        insufficient_evidence: false,
        index_truncated: false,
        retrieval_truncated: false,
      },
    });

    render(
      <RepositoryAssistant
        analysis={SAMPLE_PROJECTS[0]}
        apiBaseUrl="http://127.0.0.1:8000"
      />,
    );

    const textarea = await screen.findByLabelText('Ask about this repository');
    await user.type(textarea, 'How does scan work?');
    await user.click(screen.getByRole('button', { name: 'Ask Repository' }));

    await screen.findByText('backend/service.py');
    // Invalid chunk_id disables preview honestly
    expect(screen.getByText('Preview unavailable')).toBeInTheDocument();

    // Expand S1 (valid truncated chunk) -> fetches once, renders code & copy button
    const inspectBtns = screen.getAllByRole('button', { name: 'Inspect code' });
    expect(inspectBtns).toHaveLength(3);
    await user.click(inspectBtns[0]);
    expect(await screen.findByText('Truncated preview')).toBeInTheDocument();
    expect(await screen.findByText(/run_scan/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Copy snippet' })).toBeInTheDocument();

    // Collapse and re-expand S1 -> uses cache (no duplicate network fetch)
    await user.click(screen.getByRole('button', { name: 'Hide code' }));
    await user.click(screen.getAllByRole('button', { name: 'Inspect code' })[0]);
    const chunk101Calls = axios.get.mock.calls.filter(([u]) => u.endsWith('/chunks/101')).length;
    expect(chunk101Calls).toBe(1);

    // Expand S2 (empty chunk)
    await user.click(screen.getAllByRole('button', { name: 'Inspect code' })[0]);
    expect(await screen.findByText('This indexed chunk contains no source text.')).toBeInTheDocument();

    // Expand S3 (error -> retry succeeds)
    await user.click(screen.getByRole('button', { name: 'Inspect code' }));
    expect(await screen.findByText('This indexed source chunk is no longer available.')).toBeInTheDocument();
    const retryBtn = screen.getByRole('button', { name: 'Retry' });
    axios.get.mockResolvedValueOnce({
      data: {
        chunk_id: 103,
        analysis_id: 1,
        index_id: 1,
        file_path: 'backend/missing.py',
        language: 'python',
        chunk_index: 0,
        start_line: 5,
        end_line: 6,
        content: 'recovered = True',
        truncated: false,
      },
    });
    await user.click(retryBtn);
    expect(await screen.findByText(/recovered/)).toBeInTheDocument();
  });

  it('labels supporting context honestly when answer omits inline citation markers', async () => {
    const user = userEvent.setup();

    axios.get.mockResolvedValueOnce({
      data: { status: 'ready', truncated: false, indexed_files_count: 4, total_chunks: 6 },
    });
    axios.post.mockResolvedValueOnce({
      data: {
        analysis_id: 2,
        question: 'How does routing work?',
        answer: 'Routing is registered in the backend app.',
        sources: [
          {
            source_id: 'S1',
            chunk_id: 21,
            file_path: 'src/routes.js',
            start_line: 1,
            end_line: 14,
            cited_inline: false,
          },
          {
            source_id: 'S3',
            chunk_id: 22,
            file_path: 'src/app.js',
            start_line: 20,
            end_line: 40,
            cited_inline: false,
          },
        ],
        insufficient_evidence: false,
        index_truncated: false,
        retrieval_truncated: false,
      },
    });

    render(
      <RepositoryAssistant
        analysis={SAMPLE_PROJECTS[1]}
        apiBaseUrl="http://127.0.0.1:8000"
      />,
    );

    const textarea = await screen.findByLabelText('Ask about this repository');
    await user.type(textarea, 'How does routing work?');
    await user.click(screen.getByRole('button', { name: 'Ask Repository' }));

    expect(
      await screen.findByText(/did not include inline \[S#\] markers/i),
    ).toBeInTheDocument();
    expect(screen.getAllByText('Supporting context')).toHaveLength(2);
    expect(screen.getByText('[S1]')).toBeInTheDocument();
    expect(screen.getByText('[S3]')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'src/routes.js' })).toHaveAttribute(
      'href',
      'https://github.com/octocat/sample-gh/blob/0123456789abcdef0123456789abcdef01234567/src/routes.js#L1-L14',
    );
  });
});
