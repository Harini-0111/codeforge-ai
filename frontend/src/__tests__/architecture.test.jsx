import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import axios from 'axios';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ArchitectureWorkspace from '../components/ArchitectureWorkspace';

vi.mock('axios');

const SAMPLE_ANALYSIS = {
  id: 7,
  project_name: 'demo-app',
  source_type: 'local',
  created_at: '2026-12-26T10:00:00Z',
};

const SAMPLE_OVERVIEW = {
  analysis_id: 7,
  index_id: 3,
  project_name: 'demo-app',
  architecture_version: 'v1',
  index_truncated: false,
  total_files: 2,
  total_dependencies: 1,
  total_unresolved_imports: 1,
  total_definitions: 2,
  languages: { python: 2 },
  roles: { entrypoint: 1, service: 1 },
  important_directories: [{ directory: 'backend', file_count: 2 }],
  framework_indicators: [{ name: 'FastAPI', confidence: 0.85, evidence: ['backend/main.py'] }],
  entry_points: [],
  important_modules: [
    {
      file_id: 101,
      file_path: 'backend/main.py',
      language: 'python',
      file_role: 'entrypoint',
      incoming_count: 0,
      outgoing_count: 1,
      definition_count: 1,
      is_entry_point: true,
      reasons: ['entry point candidate', 'imports 1 internal file'],
    },
  ],
  files: [
    {
      file_id: 101,
      file_path: 'backend/main.py',
      language: 'python',
      file_role: 'entrypoint',
      parser_mode: 'python_ast',
      parser_status: 'ok',
      is_entry_point: true,
      line_count: 12,
      definition_count: 1,
      incoming_count: 0,
      outgoing_count: 1,
      first_chunk_id: 501,
    },
    {
      file_id: 102,
      file_path: 'backend/service.py',
      language: 'python',
      file_role: 'service',
      parser_mode: 'python_ast',
      parser_status: 'ok',
      is_entry_point: false,
      line_count: 8,
      definition_count: 1,
      incoming_count: 1,
      outgoing_count: 0,
      first_chunk_id: 502,
    },
  ],
  parser_warnings_count: 0,
};

const SAMPLE_GRAPH = {
  analysis_id: 7,
  total_nodes: 2,
  total_edges: 1,
  truncated: false,
  nodes: [
    {
      id: 101,
      file_path: 'backend/main.py',
      label: 'main.py',
      directory: 'backend',
      language: 'python',
      file_role: 'entrypoint',
      is_entry_point: true,
      incoming_count: 0,
      outgoing_count: 1,
      definition_count: 1,
    },
    {
      id: 102,
      file_path: 'backend/service.py',
      label: 'service.py',
      directory: 'backend',
      language: 'python',
      file_role: 'service',
      is_entry_point: false,
      incoming_count: 1,
      outgoing_count: 0,
      definition_count: 1,
    },
  ],
  edges: [{ id: 1, source: 101, target: 102, import_raw: 'service', import_kind: 'from_import' }],
};

const FILE_DETAILS = {
  101: {
    analysis_id: 7,
    file_id: 101,
    file_path: 'backend/main.py',
    language: 'python',
    file_role: 'entrypoint',
    parser_mode: 'python_ast',
    parser_status: 'ok',
    is_entry_point: true,
    line_count: 12,
    definition_count: 1,
    incoming_count: 0,
    outgoing_count: 1,
    first_chunk_id: 501,
    classes: [],
    functions: [{ name: 'create_app', line: 3, kind: 'function', is_async: false, bases: [], methods: [] }],
    module_definitions: [],
    imports: [],
    resolved_dependencies: [
      { file_id: 102, file_path: 'backend/service.py', language: 'python', file_role: 'service', import_raw: 'service' },
    ],
    imported_by: [],
    unresolved_imports: [{ raw: 'fastapi', resolved_path: null, kind: 'import', is_relative: false, uncertain: false, line: 1 }],
    warnings: [],
  },
  102: {
    analysis_id: 7,
    file_id: 102,
    file_path: 'backend/service.py',
    language: 'python',
    file_role: 'service',
    parser_mode: 'python_ast',
    parser_status: 'ok',
    is_entry_point: false,
    line_count: 8,
    definition_count: 1,
    incoming_count: 1,
    outgoing_count: 0,
    first_chunk_id: 502,
    classes: [{ name: 'Greeter', line: 1, kind: 'class', is_async: false, bases: [], methods: ['hello'] }],
    functions: [],
    module_definitions: [],
    imports: [],
    resolved_dependencies: [],
    imported_by: [
      { file_id: 101, file_path: 'backend/main.py', language: 'python', file_role: 'entrypoint', import_raw: 'service' },
    ],
    unresolved_imports: [],
    warnings: [],
  },
};

describe('ArchitectureWorkspace', () => {
  beforeEach(() => {
    vi.resetAllMocks();
  });

  it('renders empty selector state when no repository is selected', () => {
    render(
      <ArchitectureWorkspace
        activeAnalysis={null}
        projectHistory={[]}
        isProjectHistoryLoading={false}
        apiBaseUrl="http://127.0.0.1:8000"
        onSelectProject={vi.fn()}
        onOpenProjects={vi.fn()}
      />,
    );
    expect(screen.getByText('No analyzed repositories available')).toBeInTheDocument();
  });

  it('renders overview, dependency graph, navigates between dependent files, previews source, and handles AI explain', async () => {
    const user = userEvent.setup();

    axios.get.mockImplementation((url) => {
      if (url.endsWith('/architecture')) return Promise.resolve({ data: SAMPLE_OVERVIEW });
      if (url.endsWith('/architecture/dependencies')) return Promise.resolve({ data: SAMPLE_GRAPH });
      if (url.endsWith('/architecture/files/101')) return Promise.resolve({ data: FILE_DETAILS[101] });
      if (url.endsWith('/architecture/files/102')) return Promise.resolve({ data: FILE_DETAILS[102] });
      if (url.endsWith('/chunks/501')) {
        return Promise.resolve({
          data: {
            chunk_id: 501,
            file_path: 'backend/main.py',
            language: 'python',
            start_line: 1,
            end_line: 4,
            content: 'def create_app():\n    return True',
            truncated: false,
          },
        });
      }
      return Promise.reject({ response: { status: 404 } });
    });

    axios.post.mockResolvedValueOnce({
      data: {
        analysis_id: 7,
        explanation: '## Overview\nUses backend/main.py and backend/service.py.',
        referenced_files: ['backend/main.py', 'backend/service.py'],
      },
    });

    render(
      <ArchitectureWorkspace
        activeAnalysis={SAMPLE_ANALYSIS}
        projectHistory={[SAMPLE_ANALYSIS]}
        isProjectHistoryLoading={false}
        apiBaseUrl="http://127.0.0.1:8000"
        onSelectProject={vi.fn()}
        onOpenProjects={vi.fn()}
      />,
    );

    expect(await screen.findByText('create_app')).toBeInTheDocument();
    expect(screen.getByText('Python AST')).toBeInTheDocument();
    expect(screen.getByText('fastapi')).toBeInTheDocument();

    // Open inline source preview via existing chunk endpoint
    await user.click(screen.getByRole('button', { name: 'Inspect source' }));
    expect(await screen.findByText(/create_app\(\)/)).toBeInTheDocument();

    // Click outgoing dependency to navigate to backend/service.py
    await user.click(screen.getByRole('button', { name: /backend\/service\.py\s*→/ }));
    expect(await screen.findByText('Greeter')).toBeInTheDocument();

    // Optional AI explanation renders cleanly
    await user.click(screen.getByRole('button', { name: 'Explain with AI' }));
    expect(await screen.findByText('AI Architecture Explanation')).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByText(/Uses backend\/main\.py/i)).toBeInTheDocument();
    });
  });

  it('shows honest error state for unindexed repository', async () => {
    axios.get.mockRejectedValue({ response: { status: 404 } });
    render(
      <ArchitectureWorkspace
        activeAnalysis={SAMPLE_ANALYSIS}
        projectHistory={[SAMPLE_ANALYSIS]}
        isProjectHistoryLoading={false}
        apiBaseUrl="http://127.0.0.1:8000"
        onSelectProject={vi.fn()}
        onOpenProjects={vi.fn()}
      />,
    );
    expect(
      await screen.findByText(/has not been indexed yet/i),
    ).toBeInTheDocument();
  });
});
