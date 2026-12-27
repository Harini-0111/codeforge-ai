import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import axios from 'axios';
import SymbolsWorkspace from '../components/SymbolsWorkspace';

vi.mock('axios', () => {
  const get = vi.fn();
  const post = vi.fn();
  return {
    default: {
      get,
      post,
      isCancel: (err) => err?.name === 'CanceledError' || err?.code === 'ERR_CANCELED',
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

const STATUS_READY = {
  analysis_id: 1,
  index_id: 10,
  symbol_index_version: 'v1',
  status: 'ready',
  total_symbols: 2,
  indexed_files: 2,
  by_language: { python: 1, javascript: 1 },
  by_kind: { function: 2 },
  by_confidence: { high: 1, conservative: 1 },
  limitations: ['Static analysis cannot prove runtime behavior.'],
};

const PY_SYMBOL = {
  symbol_id: 101,
  analysis_id: 1,
  file_id: 11,
  file_path: 'backend/services/core.py',
  name: 'compute_total',
  kind: 'function',
  language: 'python',
  start_line: 10,
  end_line: 22,
  parent_name: null,
  qualified_name: 'compute_total',
  is_exported: true,
  confidence: 'high',
  parser_mode: 'python_ast',
  parser_status: 'ok',
  match_type: 'exact',
};

const JS_SYMBOL = {
  symbol_id: 102,
  analysis_id: 1,
  file_id: 12,
  file_path: 'frontend/src/Widget.jsx',
  name: 'Widget',
  kind: 'function',
  language: 'javascript',
  start_line: 5,
  end_line: null,
  parent_name: null,
  qualified_name: 'Widget',
  is_exported: true,
  confidence: 'conservative',
  parser_mode: 'js_conservative',
  parser_status: 'ok',
  match_type: 'exact',
};

const PY_REFS = {
  analysis_id: 1,
  symbol: PY_SYMBOL,
  support_status: 'supported',
  total_references: 2,
  counts_by_classification: {
    definition: 1,
    exact_syntactic_reference: 1,
    possible_attribute_reference: 1,
  },
  references: [
    { classification: 'definition', file_id: 11, file_path: 'backend/services/core.py', line: 10, column: null, context: 'def compute_total(x):', reason: 'function definition' },
    { classification: 'exact_syntactic_reference', file_id: 15, file_path: 'backend/routes/pay.py', line: 42, column: 8, context: 'return compute_total(amount)', reason: 'Imported directly' },
    { classification: 'possible_attribute_reference', file_id: 16, file_path: 'backend/services/other.py', line: 19, column: 4, context: 'svc.compute_total()', reason: 'Attribute match by name only' },
  ],
  truncated: true,
  warnings: ['Static symbol and reference analysis cannot prove runtime behavior.'],
};

const JS_REFS = {
  analysis_id: 1,
  symbol: JS_SYMBOL,
  support_status: 'unsupported',
  total_references: 0,
  counts_by_classification: { definition: 1 },
  references: [
    { classification: 'definition', file_id: 12, file_path: 'frontend/src/Widget.jsx', line: 5, column: null, context: 'export function Widget() {}', reason: 'function definition' },
  ],
  truncated: false,
  warnings: ['Scope-aware JavaScript/TypeScript reference resolution is not supported.'],
};

describe('SymbolsWorkspace', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders repository selector when no activeAnalysis is set', () => {
    const onSelectProject = vi.fn();
    render(
      <SymbolsWorkspace
        activeAnalysis={null}
        projectHistory={[{ id: 7, project_name: 'demo-proj', source_type: 'local', created_at: '2026-12-27T00:00:00Z' }]}
        isProjectHistoryLoading={false}
        apiBaseUrl="http://127.0.0.1:8000"
        onSelectProject={onSelectProject}
        onOpenProjects={() => {}}
        onOpenInArchitecture={() => {}}
      />,
    );
    expect(screen.getByText('Select a repository')).toBeInTheDocument();
    expect(screen.getByText('demo-proj')).toBeInTheDocument();
  });

  it('handles empty and failed index states plus explicit rebuild', async () => {
    const user = userEvent.setup();
    axios.get.mockResolvedValueOnce({ data: { ...STATUS_READY, status: 'empty', total_symbols: 0 } });
    const { rerender } = render(
      <SymbolsWorkspace
        activeAnalysis={{ id: 1, project_name: 'empty-repo', source_type: 'local' }}
        projectHistory={[]}
        isProjectHistoryLoading={false}
        apiBaseUrl="http://127.0.0.1:8000"
        onSelectProject={() => {}}
        onOpenProjects={() => {}}
        onOpenInArchitecture={() => {}}
      />,
    );
    expect(await screen.findByText('No extractable symbols found')).toBeInTheDocument();

    axios.get.mockResolvedValueOnce({ data: { ...STATUS_READY, status: 'failed', total_symbols: 0 } });
    axios.post.mockResolvedValueOnce({ data: STATUS_READY });
    rerender(
      <SymbolsWorkspace
        activeAnalysis={{ id: 2, project_name: 'broken-repo', source_type: 'local' }}
        projectHistory={[]}
        isProjectHistoryLoading={false}
        apiBaseUrl="http://127.0.0.1:8000"
        onSelectProject={() => {}}
        onOpenProjects={() => {}}
        onOpenInArchitecture={() => {}}
      />,
    );
    expect(await screen.findByText(/Symbol indexing failed/i)).toBeInTheDocument();
    const rebuildButtons = screen.getAllByRole('button', { name: 'Rebuild symbols' });
    await user.click(rebuildButtons[0]);
    expect(await screen.findByLabelText('Search symbols by name')).toBeInTheDocument();
  });

  it('searches with debounce, filters, keyboard navigation, source preview, Python/JS references, cross-feature links, and repo switch cleanup', async () => {
    const user = userEvent.setup();
    const onOpenInArchitecture = vi.fn();

    axios.get.mockImplementation((url, cfg) => {
      if (url.includes('/projects/2/symbols/status')) {
        return Promise.resolve({ data: { ...STATUS_READY, analysis_id: 2, status: 'empty', total_symbols: 0 } });
      }
      if (url.endsWith('/symbols/status')) return Promise.resolve({ data: STATUS_READY });
      if (url.endsWith('/symbols/search')) {
        const q = cfg?.params?.q || '';
        const lang = cfg?.params?.language;
        const all = [PY_SYMBOL, JS_SYMBOL].filter(
          (s) => s.name.toLowerCase().includes(q.toLowerCase()) && (!lang || s.language === lang),
        );
        return Promise.resolve({
          data: {
            analysis_id: 1,
            query: q,
            total_matches: all.length,
            returned_count: all.length,
            limit: 50,
            results: all,
            warnings: [],
          },
        });
      }
      if (url.endsWith('/symbols/101/references')) return Promise.resolve({ data: PY_REFS });
      if (url.endsWith('/symbols/102/references')) return Promise.resolve({ data: JS_REFS });
      if (url.endsWith('/files/11/source')) {
        return Promise.resolve({
          data: { analysis_id: 1, file_id: 11, file_path: PY_SYMBOL.file_path, language: 'python', start_line: 8, end_line: 14, highlight_line: 10, total_lines: 30, content: 'def compute_total(x):\n    return x', truncated: false },
        });
      }
      if (url.endsWith('/files/15/source')) {
        return Promise.resolve({
          data: { analysis_id: 1, file_id: 15, file_path: 'backend/routes/pay.py', language: 'python', start_line: 40, end_line: 46, highlight_line: 42, total_lines: 60, content: 'return compute_total(amount)', truncated: false },
        });
      }
      if (url.endsWith('/files/12/source')) {
        return Promise.resolve({
          data: { analysis_id: 1, file_id: 12, file_path: JS_SYMBOL.file_path, language: 'javascript', start_line: 1, end_line: 10, highlight_line: 5, total_lines: 10, content: 'export function Widget() {}', truncated: false },
        });
      }
      return Promise.reject(new Error(`Unexpected URL: ${url}`));
    });

    const { rerender } = render(
      <SymbolsWorkspace
        activeAnalysis={{ id: 1, project_name: 'codeforge', source_type: 'local' }}
        projectHistory={[]}
        isProjectHistoryLoading={false}
        apiBaseUrl="http://127.0.0.1:8000"
        onSelectProject={() => {}}
        onOpenProjects={() => {}}
        onOpenInArchitecture={onOpenInArchitecture}
      />,
    );

    const searchInput = await screen.findByLabelText('Search symbols by name');
    // Whitespace-only must NOT trigger search API call
    await user.type(searchInput, '   ');
    await new Promise((r) => setTimeout(r, 320));
    expect(axios.get).not.toHaveBeenCalledWith(expect.stringContaining('/symbols/search'), expect.anything());

    // Real query triggers debounced search
    await user.clear(searchInput);
    await user.type(searchInput, 'compute');
    expect(await screen.findByText('compute_total')).toBeInTheDocument();

    // Filter change preserves query
    await user.selectOptions(screen.getByLabelText('Filter by language'), 'python');
    await waitFor(() => {
      expect(axios.get).toHaveBeenCalledWith(
        'http://127.0.0.1:8000/api/projects/1/symbols/search',
        expect.objectContaining({ params: expect.objectContaining({ q: 'compute', language: 'python' }) }),
      );
    });

    // Select Python symbol -> definition, source preview, exact/attribute refs, truncation notice
    const symBtn = screen.getByRole('button', { name: /compute_total/i });
    symBtn.focus();
    await user.keyboard('{ArrowDown}'); // safely bounded
    await user.click(symBtn);

    expect(await screen.findByText('L10–L22')).toBeInTheDocument();
    expect((await screen.findAllByText(/Exact syntactic/i)).length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText(/Possible attribute/i).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/Reference list was truncated/i)).toBeInTheDocument();

    // Click reference row to jump source preview to line 42
    await user.click(screen.getByRole('button', { name: /backend\/routes\/pay\.py:42/i }));
    await waitFor(() => {
      expect(axios.get).toHaveBeenCalledWith(
        'http://127.0.0.1:8000/api/projects/1/architecture/files/15/source',
        expect.objectContaining({ params: { line: 42, radius: 12 } }),
      );
    });

    // Cross-feature actions use exact file_id
    await user.click(screen.getByRole('button', { name: 'Open in Architecture' }));
    expect(onOpenInArchitecture).toHaveBeenCalledWith(11, false);
    await user.click(screen.getByRole('button', { name: 'Analyze impact' }));
    expect(onOpenInArchitecture).toHaveBeenCalledWith(11, true);

    // Search JS symbol -> verify honest unsupported message (NOT "No references")
    await user.selectOptions(screen.getByLabelText('Filter by language'), 'all');
    await user.clear(searchInput);
    await user.type(searchInput, 'Widget');
    const jsBtn = await screen.findByRole('button', { name: /Widget/i });
    await user.click(jsBtn);
    expect(
      await screen.findByText('Reference analysis is not available for JavaScript/TypeScript in this version.'),
    ).toBeInTheDocument();
    expect(screen.queryByText('No static references found')).not.toBeInTheDocument();

    // Switching repository clears stale symbol selection & shows empty state
    rerender(
      <SymbolsWorkspace
        activeAnalysis={{ id: 2, project_name: 'empty-two', source_type: 'local' }}
        projectHistory={[]}
        isProjectHistoryLoading={false}
        apiBaseUrl="http://127.0.0.1:8000"
        onSelectProject={() => {}}
        onOpenProjects={() => {}}
        onOpenInArchitecture={onOpenInArchitecture}
      />,
    );
    expect(await screen.findByText('No extractable symbols found')).toBeInTheDocument();
    expect(screen.queryByText('Widget')).not.toBeInTheDocument();
  });

  it('ignores out-of-order stale search responses', async () => {
    const user = userEvent.setup();
    const slowReq = deferred();
    axios.get.mockImplementation((url, cfg) => {
      if (url.endsWith('/symbols/status')) return Promise.resolve({ data: STATUS_READY });
      if (url.endsWith('/symbols/search')) {
        if (cfg?.params?.q === 'comp') return slowReq.promise;
        return Promise.resolve({
          data: { analysis_id: 1, query: 'Widget', total_matches: 1, returned_count: 1, limit: 50, results: [JS_SYMBOL], warnings: [] },
        });
      }
      return Promise.reject(new Error(`Unexpected URL: ${url}`));
    });

    render(
      <SymbolsWorkspace
        activeAnalysis={{ id: 1, project_name: 'codeforge', source_type: 'local' }}
        projectHistory={[]}
        isProjectHistoryLoading={false}
        apiBaseUrl="http://127.0.0.1:8000"
        onSelectProject={() => {}}
        onOpenProjects={() => {}}
        onOpenInArchitecture={() => {}}
      />,
    );

    const searchInput = await screen.findByLabelText('Search symbols by name');
    await user.type(searchInput, 'comp');
    await waitFor(() => {
      expect(axios.get).toHaveBeenCalledWith(
        expect.stringContaining('/symbols/search'),
        expect.objectContaining({ params: expect.objectContaining({ q: 'comp' }) }),
      );
    });

    await user.clear(searchInput);
    await user.type(searchInput, 'Widget');
    expect(await screen.findByText('Widget')).toBeInTheDocument();

    // Now resolve the stale earlier request — must NOT replace Widget
    slowReq.resolve({
      data: { analysis_id: 1, query: 'comp', total_matches: 1, returned_count: 1, limit: 50, results: [PY_SYMBOL], warnings: [] },
    });
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.getByText('Widget')).toBeInTheDocument();
    expect(screen.queryByText('compute_total')).not.toBeInTheDocument();
  });

  it('cancels stale references on rapid symbol switching, switches repos with pending search, and handles rebuild', async () => {
    const user = userEvent.setup();
    const slowRefs101 = deferred();
    const slowSearch = deferred();

    axios.get.mockImplementation((url, cfg) => {
      if (url.includes('/projects/2/symbols/status')) {
        return Promise.resolve({ data: { ...STATUS_READY, analysis_id: 2, total_symbols: 1, indexed_files: 1, by_language: { javascript: 1 }, by_kind: { function: 1 } } });
      }
      if (url.endsWith('/symbols/status')) return Promise.resolve({ data: STATUS_READY });
      if (url.endsWith('/symbols/search')) {
        if (cfg?.params?.q === 'pending') return slowSearch.promise;
        return Promise.resolve({
          data: { analysis_id: 1, query: 'w', total_matches: 2, returned_count: 2, limit: 50, results: [PY_SYMBOL, JS_SYMBOL], warnings: [] },
        });
      }
      if (url.endsWith('/symbols/101/references')) return slowRefs101.promise;
      if (url.endsWith('/symbols/102/references')) return Promise.resolve({ data: JS_REFS });
      if (url.includes('/source')) {
        return Promise.resolve({
          data: { analysis_id: 1, file_id: 12, file_path: JS_SYMBOL.file_path, language: 'javascript', start_line: 1, end_line: 8, highlight_line: 5, total_lines: 8, content: 'export function Widget() {}', truncated: false },
        });
      }
      return Promise.reject(new Error(`Unexpected URL: ${url}`));
    });
    axios.post.mockResolvedValueOnce({ data: STATUS_READY });

    const { rerender } = render(
      <SymbolsWorkspace
        activeAnalysis={{ id: 1, project_name: 'repo-one', source_type: 'local' }}
        projectHistory={[]}
        isProjectHistoryLoading={false}
        apiBaseUrl="http://127.0.0.1:8000"
        onSelectProject={() => {}}
        onOpenProjects={() => {}}
        onOpenInArchitecture={() => {}}
      />,
    );

    const searchInput = await screen.findByLabelText('Search symbols by name');
    await user.type(searchInput, 'w');
    const pyBtn = await screen.findByRole('button', { name: /compute_total/i });
    const jsBtn = await screen.findByRole('button', { name: /Widget/i });

    // Select Python symbol (slow refs), then immediately switch to JS symbol
    await user.click(pyBtn);
    await user.click(jsBtn);
    expect(await screen.findByText('Reference analysis is not available for JavaScript/TypeScript in this version.')).toBeInTheDocument();

    // Now resolve stale Python refs — must NOT overwrite JS unsupported panel!
    slowRefs101.resolve({ data: PY_REFS });
    await new Promise((r) => setTimeout(r, 40));
    expect(screen.getByText('Reference analysis is not available for JavaScript/TypeScript in this version.')).toBeInTheDocument();
    expect(screen.queryByText(/Exact syntactic/i)).not.toBeInTheDocument();

    // Rebuild symbols while workspace is open clears stale selection
    await user.click(screen.getByRole('button', { name: 'Rebuild symbols' }));
    expect(await screen.findByText('Select a symbol')).toBeInTheDocument();

    // Trigger pending search and switch repository before resolution
    await user.clear(searchInput);
    await user.type(searchInput, 'pending');
    await waitFor(() => {
      expect(axios.get).toHaveBeenCalledWith(
        expect.stringContaining('/projects/1/symbols/search'),
        expect.objectContaining({ params: expect.objectContaining({ q: 'pending' }) }),
      );
    });
    rerender(
      <SymbolsWorkspace
        activeAnalysis={{ id: 2, project_name: 'repo-two', source_type: 'local' }}
        projectHistory={[]}
        isProjectHistoryLoading={false}
        apiBaseUrl="http://127.0.0.1:8000"
        onSelectProject={() => {}}
        onOpenProjects={() => {}}
        onOpenInArchitecture={() => {}}
      />,
    );
    slowSearch.resolve({
      data: { analysis_id: 1, query: 'pending', total_matches: 1, returned_count: 1, limit: 50, results: [PY_SYMBOL], warnings: [] },
    });
    expect(await screen.findByText('repo-two')).toBeInTheDocument();
    expect(screen.queryByText('compute_total')).not.toBeInTheDocument();
  });
});
