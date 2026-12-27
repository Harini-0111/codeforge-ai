import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import axios from 'axios';
import ArchitectureWorkspace from '../components/ArchitectureWorkspace';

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

const OVERVIEW_A = {
  analysis_id: 1,
  index_id: 10,
  project_name: 'demo-repo',
  architecture_version: 'v1',
  index_truncated: false,
  total_files: 4,
  total_dependencies: 3,
  total_unresolved_imports: 2,
  total_definitions: 5,
  languages: { python: 4 },
  roles: { service: 2, route: 1, test: 1 },
  important_directories: [{ directory: 'services', file_count: 2 }],
  framework_indicators: [{ name: 'FastAPI', confidence: 0.9 }],
  entry_points: [],
  important_modules: [
    {
      file_id: 1,
      file_path: 'services/core.py',
      language: 'python',
      file_role: 'service',
      incoming_count: 1,
      outgoing_count: 0,
      definition_count: 2,
      is_entry_point: false,
      reasons: ['imported by 1 file'],
    },
  ],
  files: [
    { file_id: 1, file_path: 'services/core.py', language: 'python', file_role: 'service', parser_mode: 'python_ast', parser_status: 'ok', is_entry_point: false, line_count: 20, definition_count: 2, incoming_count: 1, outgoing_count: 0, first_chunk_id: 101 },
    { file_id: 2, file_path: 'services/billing.py', language: 'python', file_role: 'service', parser_mode: 'python_ast', parser_status: 'ok', is_entry_point: false, line_count: 30, definition_count: 1, incoming_count: 2, outgoing_count: 1, first_chunk_id: 102 },
    { file_id: 3, file_path: 'routes/pay.py', language: 'python', file_role: 'route', parser_mode: 'python_ast', parser_status: 'ok', is_entry_point: false, line_count: 25, definition_count: 1, incoming_count: 0, outgoing_count: 1, first_chunk_id: 103 },
    { file_id: 4, file_path: 'tests/test_billing.py', language: 'python', file_role: 'test', parser_mode: 'python_ast', parser_status: 'ok', is_entry_point: false, line_count: 15, definition_count: 1, incoming_count: 0, outgoing_count: 1, first_chunk_id: 104 },
  ],
  parser_warnings_count: 1,
};

const GRAPH_A = {
  analysis_id: 1,
  total_nodes: 4,
  total_edges: 3,
  truncated: false,
  nodes: [
    { id: 1, file_path: 'services/core.py', label: 'core.py', directory: 'services', language: 'python', file_role: 'service', is_entry_point: false, incoming_count: 1, outgoing_count: 0, definition_count: 2 },
    { id: 2, file_path: 'services/billing.py', label: 'billing.py', directory: 'services', language: 'python', file_role: 'service', is_entry_point: false, incoming_count: 2, outgoing_count: 1, definition_count: 1 },
    { id: 3, file_path: 'routes/pay.py', label: 'pay.py', directory: 'routes', language: 'python', file_role: 'route', is_entry_point: false, incoming_count: 0, outgoing_count: 1, definition_count: 1 },
    { id: 4, file_path: 'tests/test_billing.py', label: 'test_billing.py', directory: 'tests', language: 'python', file_role: 'test', is_entry_point: false, incoming_count: 0, outgoing_count: 1, definition_count: 1 },
  ],
  edges: [
    { id: 10, source: 2, target: 1, import_raw: 'services.core', import_kind: 'from_import' },
    { id: 11, source: 3, target: 2, import_raw: 'services.billing', import_kind: 'from_import' },
    { id: 12, source: 4, target: 2, import_raw: 'services.billing', import_kind: 'from_import' },
  ],
};

function makeFileDetail(id, path) {
  return {
    analysis_id: 1,
    file_id: id,
    file_path: path,
    language: 'python',
    file_role: id === 3 ? 'route' : id === 4 ? 'test' : 'service',
    parser_mode: 'python_ast',
    parser_status: 'ok',
    is_entry_point: false,
    line_count: 20,
    definition_count: 1,
    incoming_count: id === 1 ? 1 : 0,
    outgoing_count: 0,
    first_chunk_id: 100 + id,
    classes: [],
    functions: [{ name: 'run', line: 1, kind: 'function', is_async: false, bases: [], methods: [] }],
    module_definitions: [],
    imports: [],
    resolved_dependencies: [],
    imported_by: [],
    unresolved_imports: [],
    warnings: [],
  };
}

const IMPACT_FULL = {
  analysis_id: 1,
  selected_file: { file_id: 1, file_path: 'services/core.py', language: 'python', file_role: 'service', distance: 0, classification: 'selected', is_test: false, first_chunk_id: 101, path: ['services/core.py'], reason: 'Selected' },
  requested_depth: 3,
  direct_dependents: [
    { file_id: 2, file_path: 'services/billing.py', language: 'python', file_role: 'service', distance: 1, classification: 'direct', is_test: false, first_chunk_id: 102, path: ['services/core.py', 'services/billing.py'], reason: 'Direct import' },
  ],
  indirect_dependents: [
    { file_id: 3, file_path: 'routes/pay.py', language: 'python', file_role: 'route', distance: 2, classification: 'indirect', is_test: false, first_chunk_id: 103, path: ['services/core.py', 'services/billing.py', 'routes/pay.py'], reason: 'Transitive' },
    { file_id: 4, file_path: 'tests/test_billing.py', language: 'python', file_role: 'test', distance: 2, classification: 'indirect', is_test: true, first_chunk_id: 104, path: ['services/core.py', 'services/billing.py', 'tests/test_billing.py'], reason: 'Transitive test' },
  ],
  related_tests: [
    { file_id: 4, file_path: 'tests/test_billing.py', language: 'python', match_type: 'dependency_connected', distance: 2, path: ['services/core.py', 'services/billing.py', 'tests/test_billing.py'], reason: 'Transitive import' },
    { file_id: 99, file_path: 'tests/test_core_unit.py', language: 'python', match_type: 'naming_candidate', distance: null, path: [], reason: 'Naming match only' },
  ],
  dependency_paths: [],
  impact_edges: [
    { source: 2, target: 1, import_raw: 'services.core' },
    { source: 3, target: 2, import_raw: 'services.billing' },
    { source: 4, target: 2, import_raw: 'services.billing' },
  ],
  summary: {
    direct_dependents_count: 1,
    indirect_dependents_count: 2,
    total_dependents_count: 3,
    dependency_connected_tests_count: 1,
    naming_candidate_tests_count: 1,
    max_observed_depth: 2,
    cycles_encountered: 0,
    has_more_beyond_depth: false,
    graph_total_files: 4,
    graph_total_edges: 3,
  },
  coverage: {
    python_ast_files: 3,
    js_conservative_files: 1,
    metadata_only_files: 0,
    partial_or_error_files: 1,
    total_unresolved_imports: 2,
    index_truncated: false,
  },
  warnings: [
    'Absence of dependents does not prove a change is safe.',
    '1 file had partial parsing or syntax errors (e.g., dynamic imports).',
  ],
  truncated: false,
};

const IMPACT_EMPTY = {
  ...IMPACT_FULL,
  direct_dependents: [],
  indirect_dependents: [],
  related_tests: [],
  impact_edges: [],
  summary: {
    ...IMPACT_FULL.summary,
    direct_dependents_count: 0,
    indirect_dependents_count: 0,
    total_dependents_count: 0,
    dependency_connected_tests_count: 0,
    naming_candidate_tests_count: 0,
    max_observed_depth: 0,
  },
};

describe('ArchitectureWorkspace Change Impact Analysis', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('analyzes impact, highlights graph, distinguishes tests, changes depth, navigates, and exits impact view', async () => {
    const user = userEvent.setup();
    axios.get.mockImplementation((url, cfg) => {
      if (url.endsWith('/architecture')) return Promise.resolve({ data: OVERVIEW_A });
      if (url.endsWith('/architecture/dependencies')) return Promise.resolve({ data: GRAPH_A });
      if (url.endsWith('/architecture/files/1')) return Promise.resolve({ data: makeFileDetail(1, 'services/core.py') });
      if (url.endsWith('/architecture/files/2')) return Promise.resolve({ data: makeFileDetail(2, 'services/billing.py') });
      if (url.endsWith('/architecture/files/1/impact')) {
        if (cfg?.params?.depth === 1) {
          return Promise.resolve({
            data: { ...IMPACT_FULL, requested_depth: 1, indirect_dependents: [], summary: { ...IMPACT_FULL.summary, indirect_dependents_count: 0, total_dependents_count: 1, max_observed_depth: 1, has_more_beyond_depth: true } },
          });
        }
        return Promise.resolve({ data: IMPACT_FULL });
      }
      return Promise.reject(new Error(`Unexpected URL: ${url}`));
    });

    const { container } = render(
      <ArchitectureWorkspace
        activeAnalysis={{ id: 1, project_name: 'demo-repo', source_type: 'local' }}
        projectHistory={[]}
        isProjectHistoryLoading={false}
        apiBaseUrl="http://127.0.0.1:8000"
        onSelectProject={() => {}}
        onOpenProjects={() => {}}
      />,
    );

    const analyzeBtn = await screen.findByRole('button', { name: 'Analyze impact' });
    await user.click(analyzeBtn);

    expect(await screen.findByText('Direct dependents (1)')).toBeInTheDocument();
    expect(screen.getByText('Indirect dependents (2)')).toBeInTheDocument();
    expect(screen.getByText('Dependency-connected')).toBeInTheDocument();
    expect(screen.getByText('Naming match only')).toBeInTheDocument();
    expect(screen.getByText(/partial parsing or syntax errors/i)).toBeInTheDocument();

    // Graph highlighting classes applied
    expect(container.querySelectorAll('.cf-graph-node.is-impact-direct')).toHaveLength(1);
    expect(container.querySelectorAll('.cf-graph-node.is-impact-indirect')).toHaveLength(2);
    expect(container.querySelectorAll('.cf-graph-node.is-impact-test')).toHaveLength(1);
    expect(screen.getByText('Direct dependent (d=1)')).toBeInTheDocument();

    // Depth change re-queries API
    await user.selectOptions(screen.getByLabelText('Traversal depth'), '1');
    await waitFor(() => {
      expect(axios.get).toHaveBeenCalledWith(
        'http://127.0.0.1:8000/api/projects/1/architecture/files/1/impact',
        expect.objectContaining({ params: { depth: 1 } }),
      );
    });
    expect(await screen.findByText('Indirect dependents (0)')).toBeInTheDocument();

    // Exit impact view restores normal graph legend
    await user.click(screen.getByRole('button', { name: 'Exit impact view' }));
    expect(screen.queryByText('Direct dependent (d=1)')).not.toBeInTheDocument();
    expect(screen.getByText('Outgoing import')).toBeInTheDocument();

    // Re-open impact and click an impacted file to inspect it
    await user.click(screen.getByRole('button', { name: 'Analyze impact' }));
    await screen.findByText('Direct dependents (1)');
    const directCard = screen.getByText('Direct dependents (1)').closest('.cf-mini-card');
    const depBtn = directCard.querySelector('button.cf-arch-dep-btn');
    await user.click(depBtn);

    await waitFor(() => {
      expect(axios.get).toHaveBeenCalledWith(
        'http://127.0.0.1:8000/api/projects/1/architecture/files/2',
        expect.anything(),
      );
    });
    expect(screen.queryByLabelText('Change impact analysis')).not.toBeInTheDocument();
  });

  it('handles empty impact state, API error + retry, repo switching, and stale request cancellation', async () => {
    const user = userEvent.setup();
    const slowImpact = deferred();
    let impactAttempt = 0;

    axios.get.mockImplementation((url) => {
      if (url.includes('/projects/2/architecture/dependencies')) {
        return Promise.resolve({ data: { ...GRAPH_A, analysis_id: 2, nodes: [], edges: [] } });
      }
      if (url.includes('/projects/2/architecture')) {
        return Promise.resolve({ data: { ...OVERVIEW_A, analysis_id: 2, project_name: 'other-repo', total_files: 0, files: [], important_modules: [] } });
      }
      if (url.endsWith('/architecture')) return Promise.resolve({ data: OVERVIEW_A });
      if (url.endsWith('/architecture/dependencies')) return Promise.resolve({ data: GRAPH_A });
      if (url.endsWith('/architecture/files/1')) return Promise.resolve({ data: makeFileDetail(1, 'services/core.py') });
      if (url.endsWith('/architecture/files/1/impact')) {
        impactAttempt += 1;
        if (impactAttempt === 1) return Promise.reject({ response: { status: 500 } });
        if (impactAttempt === 2) return Promise.resolve({ data: IMPACT_EMPTY });
        return slowImpact.promise;
      }
      return Promise.reject(new Error(`Unexpected URL: ${url}`));
    });

    const { rerender } = render(
      <ArchitectureWorkspace
        activeAnalysis={{ id: 1, project_name: 'demo-repo', source_type: 'local' }}
        projectHistory={[]}
        isProjectHistoryLoading={false}
        apiBaseUrl="http://127.0.0.1:8000"
        onSelectProject={() => {}}
        onOpenProjects={() => {}}
      />,
    );

    await user.click(await screen.findByRole('button', { name: 'Analyze impact' }));
    expect(await screen.findByText('Could not compute change impact analysis for this file.')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('No static reverse dependents found')).toBeInTheDocument();
    expect(screen.getAllByText(/does not guarantee a change is safe|does not prove a change is safe/i).length).toBeGreaterThanOrEqual(1);

    // Start slow request then switch repository before it resolves
    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    rerender(
      <ArchitectureWorkspace
        activeAnalysis={{ id: 2, project_name: 'other-repo', source_type: 'local' }}
        projectHistory={[]}
        isProjectHistoryLoading={false}
        apiBaseUrl="http://127.0.0.1:8000"
        onSelectProject={() => {}}
        onOpenProjects={() => {}}
      />,
    );
    slowImpact.resolve({ data: IMPACT_FULL });

    expect(await screen.findByText('No indexed files available')).toBeInTheDocument();
    expect(screen.queryByText('Direct dependents (1)')).not.toBeInTheDocument();
  });
});
