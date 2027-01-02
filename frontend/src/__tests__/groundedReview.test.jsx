import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import axios from 'axios';
import CodeReviewer from '../components/CodeReviewer';
import GroundedReviewWorkspace from '../components/GroundedReviewWorkspace';
import GroundedReviewForm from '../components/GroundedReviewForm';
import { splitSubmittedLines } from '../utils/format';

vi.mock('axios', async () => {
  const actual = await vi.importActual('axios');
  return {
    ...actual,
    default: {
      ...actual.default,
      get: vi.fn(),
      post: vi.fn(),
      isCancel: actual.default.isCancel,
    },
  };
});

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const BASE_STATE = {
  code: '',
  language: '',
  filePath: '',
  query: '',
  maxEvidenceItems: 16,
  maxContextChars: 16000,
  allowSemantic: false,
  useStandalone: false,
  reviewStatus: 'idle',
  response: null,
  error: '',
  selectedFindingId: null,
  severityFilter: 'all',
  groundingFilter: 'all',
  evidenceDetailsState: { status: 'idle', data: null, error: '' },
  sourcePreviewState: { status: 'idle', data: null, error: '' },
};

const SAMPLE_PROJECTS = [
  {
    id: 1,
    project_name: 'codeforge-ai',
    source_type: 'local',
    source_locator: '.',
    created_at: '2026-12-25T10:00:00Z',
  },
];

const REPO_REVIEW_RESPONSE = {
  analysis_id: 1,
  status: 'completed_with_warnings',
  review_summary: 'Division lacks a zero-check and affects callers.',
  findings: [
    {
      finding_id: 'F1',
      title: 'Missing zero-division guard',
      severity: 'high',
      category: 'correctness',
      explanation: 'Callers invoke divide without validating b != 0.',
      suggested_fix: 'if b == 0: raise ValueError("divisor must be non-zero")',
      submitted_location: { file_path: 'core/calc.py', start_line: 1, end_line: 2 },
      evidence_ids: ['E1', 'E3', 'E4'],
      invalid_evidence_ids: [],
      confidence: 'high',
      grounding_status: 'repository_cited',
      validation_warnings: [],
    },
    {
      finding_id: 'F2',
      title: 'Hallucinated reference example',
      severity: 'low',
      category: 'general',
      explanation: 'Demonstrates invalid evidence reference warning.',
      suggested_fix: null,
      submitted_location: null,
      evidence_ids: ['E1'],
      invalid_evidence_ids: ['E999'],
      confidence: 'medium',
      grounding_status: 'partially_validated',
      validation_warnings: ['Removed unknown evidence ID(s): E999.'],
    },
  ],
  evidence_summary: {
    repository_indexed: true,
    symbols_available: true,
    architecture_available: true,
    submitted_file_resolved: true,
    resolved_file_id: 7,
    path_resolution_status: 'resolved',
    retrieval_mode: 'lexical',
    evidence_count: 4,
    counts_by_kind: {
      submitted_code: 1,
      dependent: 1,
      candidate_test: 1,
      symbol_definition: 1,
    },
    context_chars: 420,
    max_context_chars: 16000,
    truncated: false,
    truncation_reasons: [],
    fallback_reason: null,
    semantic_calls_made: 0,
  },
  warnings: [
    'One or more cited candidate test items were not executed; no test pass/fail result is verified.',
    'Citation validation verifies evidence ID existence and submitted-line bounds only; it does not prove semantic entailment or runtime behavior.',
  ],
  provider: {
    provider: 'openrouter',
    model: 'meta-llama/llama-3.1-70b-instruct',
    timeout_seconds: 35.0,
    max_tokens: 1400,
  },
  validation: {
    raw_findings_count: 2,
    validated_findings_count: 2,
    dropped_findings_count: 0,
    deduplicated_findings_count: 0,
    total_valid_citations: 4,
    total_invalid_citations: 1,
    counts_by_grounding_status: { repository_cited: 1, partially_validated: 1 },
    findings_truncated: false,
  },
};

const CONTEXT_DETAILS_RESPONSE = {
  analysis_id: 1,
  status: 'ready',
  submitted_file: 'core/calc.py',
  evidence: [
    {
      id: 'E1',
      kind: 'submitted_code',
      source: 'submitted_code',
      file_path: 'core/calc.py',
      start_line: 1,
      end_line: 2,
      content: 'def divide(a, b):\n    return a / b\n',
      relevance_score: null,
      retrieval_reason: 'User-submitted code snippet',
      confidence: 'submitted',
      metadata: { language: 'python' },
    },
    {
      id: 'E3',
      kind: 'symbol_definition',
      source: 'repository',
      file_path: 'core/calc.py',
      start_line: 1,
      end_line: 2,
      content: 'function divide defined in core/calc.py (L1-L2)',
      relevance_score: null,
      retrieval_reason: 'Symbol defined in submitted file',
      confidence: 'high',
      metadata: { file_id: 7, symbol_id: 42, name: 'divide' },
    },
    {
      id: 'E4',
      kind: 'candidate_test',
      source: 'repository',
      file_path: 'tests/test_calc.py',
      start_line: 1,
      end_line: 4,
      content: 'Candidate test tests/test_calc.py (direct dependency link; not executed)',
      relevance_score: null,
      retrieval_reason: 'Direct static import detected',
      confidence: 'supported',
      metadata: { file_id: 12, relationship: 'direct', executed: false },
    },
  ],
  context_summary: REPO_REVIEW_RESPONSE.evidence_summary,
  warnings: [],
};

function renderControlled(overrides = {}, props = {}) {
  let current = { ...BASE_STATE, ...overrides };
  const onStateChange = vi.fn((updater) => {
    current = typeof updater === 'function' ? updater(current) : updater;
    utils.rerender(
      <GroundedReviewWorkspace
        state={current}
        onStateChange={onStateChange}
        activeAnalysis={{ id: 1, project_name: 'codeforge-ai', source_type: 'local' }}
        projectHistory={SAMPLE_PROJECTS}
        isProjectHistoryLoading={false}
        apiBaseUrl="http://127.0.0.1:8000"
        onSelectProject={vi.fn()}
        onOpenProjects={vi.fn()}
        onOpenInArchitecture={vi.fn()}
        onOpenInSymbols={vi.fn()}
        {...props}
      />,
    );
  });

  const utils = render(
    <GroundedReviewWorkspace
      state={current}
      onStateChange={onStateChange}
      activeAnalysis={{ id: 1, project_name: 'codeforge-ai', source_type: 'local' }}
      projectHistory={SAMPLE_PROJECTS}
      isProjectHistoryLoading={false}
      apiBaseUrl="http://127.0.0.1:8000"
      onSelectProject={vi.fn()}
      onOpenProjects={vi.fn()}
      onOpenInArchitecture={vi.fn()}
      onOpenInSymbols={vi.fn()}
      {...props}
    />,
  );
  return { ...utils, getState: () => current, onStateChange };
}

describe('Grounded Review Workspace', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    axios.get.mockResolvedValue({ data: [] });
    axios.post.mockResolvedValue({ data: REPO_REVIEW_RESPONSE });
  });

  it('splits submitted lines identically across LF, CRLF, blank lines, trailing newline, single-line, and empty input', () => {
    expect(splitSubmittedLines('')).toEqual([]);
    expect(splitSubmittedLines('x = 1')).toEqual(['x = 1']);
    expect(splitSubmittedLines('a\nb\n')).toEqual(['a', 'b']);
    expect(splitSubmittedLines('a\r\nb\r\n')).toEqual(['a', 'b']);
    expect(splitSubmittedLines('a\n\nb\n')).toEqual(['a', '', 'b']);
  });

  it('validates required code and keeps semantic retrieval disabled by default', async () => {
    const user = userEvent.setup();
    renderControlled({ code: '   ' });

    await user.click(screen.getByRole('button', { name: 'Run Grounded Review' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/enter source code/i);
    expect(axios.post).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: /advanced context options/i }));
    const semanticCheckbox = screen.getByLabelText(/enable semantic retrieval/i);
    expect(semanticCheckbox).not.toBeChecked();
  });

  it('submits exact payload to repository endpoint and renders findings, filters, and disclaimer', async () => {
    const user = userEvent.setup();
    renderControlled({
      code: 'def divide(a, b):\n    return a / b\n',
      language: 'python',
      filePath: 'core/calc.py',
      query: 'zero check',
    });

    await user.click(screen.getByRole('button', { name: 'Run Grounded Review' }));

    await waitFor(() => {
      expect(axios.post).toHaveBeenCalledWith(
        'http://127.0.0.1:8000/api/projects/1/grounded-review',
        expect.objectContaining({
          code: 'def divide(a, b):\n    return a / b\n',
          language: 'python',
          file_path: 'core/calc.py',
          query: 'zero check',
          max_evidence_items: 16,
          max_context_chars: 16000,
          allow_semantic: false,
        }),
        expect.objectContaining({ signal: expect.any(Object) }),
      );
    });

    expect(await screen.findByText(/division lacks a zero-check/i)).toBeInTheDocument();
    expect(
      screen.getByText(/citation validation checks evidence references, not whether the evidence fully proves the finding/i),
    ).toBeInTheDocument();
    expect(screen.getByText('2 / 2 shown')).toBeInTheDocument();
    expect(screen.getByText('Missing zero-division guard')).toBeInTheDocument();
    expect(screen.getByText('Hallucinated reference example')).toBeInTheDocument();

    // Severity filter operates locally without discarding original findings
    await user.selectOptions(screen.getByLabelText('Severity'), 'low');
    expect(screen.getByText('1 / 2 shown')).toBeInTheDocument();
    expect(screen.queryByText('Missing zero-division guard')).not.toBeInTheDocument();
    expect(screen.getByText('Hallucinated reference example')).toBeInTheDocument();

    // Grounding filter
    await user.selectOptions(screen.getByLabelText('Severity'), 'all');
    await user.selectOptions(screen.getByLabelText('Grounding'), 'partially_validated');
    expect(screen.getByText('1 / 2 shown')).toBeInTheDocument();
  });

  it('uses standalone endpoint and shows submitted-code-only state cleanly', async () => {
    const user = userEvent.setup();
    axios.post.mockResolvedValueOnce({
      data: {
        ...REPO_REVIEW_RESPONSE,
        analysis_id: null,
        status: 'submitted_only',
        findings: [
          {
            ...REPO_REVIEW_RESPONSE.findings[0],
            evidence_ids: ['E1'],
            grounding_status: 'submitted_code_only',
          },
        ],
        evidence_summary: {
          ...REPO_REVIEW_RESPONSE.evidence_summary,
          repository_indexed: false,
          submitted_file_resolved: false,
          resolved_file_id: null,
          path_resolution_status: 'unsupported',
          retrieval_mode: 'none',
        },
      },
    });

    renderControlled({
      useStandalone: true,
      code: 'def add(a, b):\n    return a + b\n',
    });

    await user.click(screen.getByRole('button', { name: 'Run Grounded Review' }));

    await waitFor(() => {
      expect(axios.post).toHaveBeenCalledWith(
        'http://127.0.0.1:8000/api/review/grounded',
        expect.objectContaining({ allow_semantic: false }),
        expect.any(Object),
      );
    });
    const badges = await screen.findAllByText('Submitted code only');
    expect(badges.length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByRole('button', { name: /load evidence details/i })).not.toBeInTheDocument();
  });

  it('ignores stale out-of-order responses and handles empty findings state cleanly', async () => {
    const user = userEvent.setup();
    const first = deferred();
    axios.post.mockReturnValueOnce(first.promise);

    renderControlled({ code: 'first()' });
    await user.click(screen.getByRole('button', { name: 'Run Grounded Review' }));
    expect(axios.post).toHaveBeenCalledTimes(1);

    // Switching context mode cancels and invalidates the in-flight request sequence
    await user.selectOptions(screen.getByLabelText('Context source'), 'standalone');
    first.resolve({
      data: {
        ...REPO_REVIEW_RESPONSE,
        review_summary: 'STALE RESPONSE MUST NOT RENDER',
      },
    });
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText('STALE RESPONSE MUST NOT RENDER')).not.toBeInTheDocument();

    // Empty findings state on subsequent clean review
    axios.post.mockResolvedValueOnce({
      data: {
        ...REPO_REVIEW_RESPONSE,
        status: 'submitted_only',
        review_summary: 'Clean snippet, no findings.',
        findings: [],
      },
    });
    await user.click(screen.getByRole('button', { name: 'Run Grounded Review' }));
    expect(await screen.findByText('No findings returned')).toBeInTheDocument();
    expect(screen.getByText('Clean snippet, no findings.')).toBeInTheDocument();
  });

  it('loads read-only evidence details only on explicit click, labels candidate tests honestly, and enables safe navigation', async () => {
    const user = userEvent.setup();
    const onOpenInArchitecture = vi.fn();
    const onOpenInSymbols = vi.fn();

    axios.post.mockResolvedValueOnce({ data: CONTEXT_DETAILS_RESPONSE });
    axios.get.mockResolvedValueOnce({
      data: {
        analysis_id: 1,
        file_id: 7,
        file_path: 'core/calc.py',
        language: 'python',
        start_line: 1,
        end_line: 2,
        total_lines: 2,
        content: 'def divide(a, b):\n    return a / b',
        truncated: false,
      },
    });

    renderControlled(
      {
        code: 'def divide(a, b):\n    return a / b\n',
        reviewStatus: 'completed_with_warnings',
        response: REPO_REVIEW_RESPONSE,
        selectedFindingId: 'F1',
      },
      { onOpenInArchitecture, onOpenInSymbols },
    );

    // Zero automatic requests fired on mount
    expect(axios.post).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: /load evidence details/i }));

    await waitFor(() => {
      expect(axios.post).toHaveBeenCalledWith(
        'http://127.0.0.1:8000/api/projects/1/review-context',
        expect.objectContaining({ allow_semantic: false }),
        expect.any(Object),
      );
    });

    expect(
      await screen.findByText(/potentially relevant tests\. not executed as part of this review\./i),
    ).toBeInTheDocument();

    // Direct navigation actions backed by real metadata.file_id / metadata.symbol_id
    await user.click(screen.getByRole('button', { name: 'Symbols' }));
    expect(onOpenInSymbols).toHaveBeenCalledWith('divide');

    await user.click(screen.getByRole('button', { name: 'Open in Architecture' }));
    expect(onOpenInArchitecture).toHaveBeenCalledWith(7, false);

    // Inline source preview uses real FileSourceWindowResponse.content
    await user.click(screen.getByRole('button', { name: /preview resolved file/i }));
    await waitFor(() => {
      expect(axios.get).toHaveBeenCalledWith(
        'http://127.0.0.1:8000/api/projects/1/architecture/files/7/source',
        expect.objectContaining({ params: { line: 1, radius: 12 } }),
      );
    });
    expect(await screen.findByText(/Source preview: core\/calc\.py/i)).toBeInTheDocument();
  });

  it('prevents duplicate submissions, guards stale responses, and preserves input on error/timeout', async () => {
    const user = userEvent.setup();
    const first = deferred();
    axios.post.mockReturnValueOnce(first.promise);

    renderControlled({ code: 'def risky(): pass\n' });
    await user.click(screen.getByRole('button', { name: 'Run Grounded Review' }));

    expect(screen.getByRole('button', { name: 'Running review...' })).toBeDisabled();
    expect(axios.post).toHaveBeenCalledTimes(1);

    first.reject({ response: { status: 504 } });
    expect(await screen.findByRole('alert')).toHaveTextContent(/timed out/i);
    // Input preserved after error
    expect(screen.getByLabelText('Submitted code')).toHaveValue('def risky(): pass\n');

    // Malformed response rejected safely
    axios.post.mockResolvedValueOnce({ data: { unexpected: true } });
    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/malformed/i);
  });

  it('highlights only validated submitted line ranges in Lines view and handles long lines', async () => {
    const user = userEvent.setup();
    const longLine = `const s = "${'x'.repeat(200)}";`;
    const { rerender } = render(
      <GroundedReviewForm
        code={`line1\n\n${longLine}\n`}
        onCodeChange={vi.fn()}
        language="javascript"
        onLanguageChange={vi.fn()}
        filePath=""
        onFilePathChange={vi.fn()}
        query=""
        onQueryChange={vi.fn()}
        maxEvidenceItems={16}
        onMaxEvidenceItemsChange={vi.fn()}
        maxContextChars={16000}
        onMaxContextCharsChange={vi.fn()}
        allowSemantic={false}
        onAllowSemanticChange={vi.fn()}
        selectedAnalysisId={1}
        highlightedRange={{ file_path: 'a.js', start_line: 2, end_line: 3 }}
        isReviewing={false}
        hasResults={false}
        onSubmit={vi.fn()}
        onClearEditor={vi.fn()}
        onResetResults={vi.fn()}
      />,
    );

    await user.click(screen.getByRole('tab', { name: 'Lines' }));
    const preview = screen.getByRole('region', { name: /line-numbered submitted code preview/i });
    expect(preview.querySelector('[data-line="2"]')).toHaveAttribute('data-highlighted', 'true');
    expect(preview.querySelector('[data-line="3"]')).toHaveAttribute('data-highlighted', 'true');
    expect(preview.querySelector('[data-line="1"]')).not.toHaveAttribute('data-highlighted');

    // Invalid out-of-range highlight must not highlight any line
    rerender(
      <GroundedReviewForm
        code={`line1\n\n${longLine}\n`}
        onCodeChange={vi.fn()}
        language="javascript"
        onLanguageChange={vi.fn()}
        filePath=""
        onFilePathChange={vi.fn()}
        query=""
        onQueryChange={vi.fn()}
        maxEvidenceItems={16}
        onMaxEvidenceItemsChange={vi.fn()}
        maxContextChars={16000}
        onMaxContextCharsChange={vi.fn()}
        allowSemantic={false}
        onAllowSemanticChange={vi.fn()}
        selectedAnalysisId={1}
        highlightedRange={{ file_path: 'a.js', start_line: 1, end_line: 99 }}
        isReviewing={false}
        hasResults={false}
        onSubmit={vi.fn()}
        onClearEditor={vi.fn()}
        onResetResults={vi.fn()}
      />,
    );
    expect(preview.querySelector('[data-highlighted="true"]')).toBeNull();
  });

  it('integrates into sidebar and command palette and preserves state across workspace switching', async () => {
    const user = userEvent.setup();
    axios.get.mockImplementation((url) => {
      if (url.endsWith('/api/projects')) return Promise.resolve({ data: SAMPLE_PROJECTS });
      return Promise.resolve({ data: [] });
    });

    render(<CodeReviewer />);

    // Open via Sidebar
    await user.click(screen.getByRole('button', { name: 'Grounded Review' }));
    const codeInput = await screen.findByLabelText('Submitted code');
    await user.type(codeInput, 'def keep_me(): return 42');

    // Switch away to Code Review and back — state preserved!
    await user.click(screen.getByRole('button', { name: 'Code Review' }));
    expect(screen.getByRole('button', { name: 'Run Code Review' })).toBeInTheDocument();

    // Return via Command Palette (Ctrl+K)
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true });
    const palette = await screen.findByRole('dialog', { name: 'Command palette' });
    await user.click(within(palette).getByRole('option', { name: /open grounded review/i }));

    expect(await screen.findByLabelText('Submitted code')).toHaveValue('def keep_me(): return 42');
  });
});
