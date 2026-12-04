import { ChakraProvider } from '@chakra-ui/react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import type { RunListItem } from '../api/types';
import { system } from '../theme';
import { RunSelectionActions, RunsTable } from './RunsTable';

function renderActions(ids: string[]) {
  return render(
    <ChakraProvider value={system}>
      <MemoryRouter>
        <RunSelectionActions ids={ids} />
      </MemoryRouter>
    </ChakraProvider>,
  );
}

function makeRun(overrides: Partial<RunListItem>): RunListItem {
  return {
    id: 'r1',
    project_id: 'p1',
    name: 'run',
    status: 'pass',
    started_at: null,
    finished_at: null,
    created_at: '2026-06-24T00:00:00Z',
    pass_count: 1,
    fail_count: 0,
    error_count: 0,
    skip_count: 0,
    suite_names: ['dsp'],
    tags: [],
    has_figures: false,
    has_boot_log: false,
    has_terminal_log: false,
    ...overrides,
  };
}

function renderTable(runs: RunListItem[]) {
  return render(
    <ChakraProvider value={system}>
      <MemoryRouter>
        <RunsTable runs={runs} />
      </MemoryRouter>
    </ChakraProvider>,
  );
}

describe('RunSelectionActions', () => {
  it('renders nothing with no selection', () => {
    const { container } = renderActions([]);
    expect(container.textContent).toBe('');
  });

  it('exports a single run as a combined report, with no compare', () => {
    renderActions(['r1']);
    const link = screen.getByText(/Export PDF/).closest('a');
    expect(link).toHaveAttribute('href', '/api/v1/runs/report.pdf?runs=r1');
    expect(screen.getByText('Export PDF (1)')).toBeInTheDocument();
    // Compare requires >=2 runs.
    expect(screen.queryByText(/Compare/)).toBeNull();
  });

  it('exports a combined report (not a comparison) and offers compare for >=2', () => {
    renderActions(['r1', 'r2', 'r3']);
    const link = screen.getByText(/Export PDF/).closest('a');
    // The combined report endpoint — NOT /compare/report.pdf.
    expect(link).toHaveAttribute('href', '/api/v1/runs/report.pdf?runs=r1,r2,r3');
    expect(screen.getByText('Compare 3 runs')).toBeInTheDocument();
  });
});

describe('RunsTable artifact labels', () => {
  it('shows a Figures badge when the run has figures', () => {
    renderTable([makeRun({ id: 'a', name: 'wave', has_figures: true })]);
    expect(screen.getByText('Figures')).toBeInTheDocument();
    expect(screen.queryByText('Boot log')).toBeNull();
    expect(screen.queryByText('Terminal log')).toBeNull();
  });

  it('shows a Boot log badge when the run has a boot log', () => {
    renderTable([makeRun({ id: 'b', name: 'boot', has_boot_log: true })]);
    expect(screen.getByText('Boot log')).toBeInTheDocument();
    expect(screen.queryByText('Figures')).toBeNull();
    expect(screen.queryByText('Terminal log')).toBeNull();
  });

  it('shows a Terminal log badge when the run has a terminal log', () => {
    renderTable([makeRun({ id: 'e', name: 'terminal', has_terminal_log: true })]);
    expect(screen.getByText('Terminal log')).toBeInTheDocument();
    expect(screen.queryByText('Figures')).toBeNull();
    expect(screen.queryByText('Boot log')).toBeNull();
  });

  it('shows all badges when the run has figures, boot log, and terminal log', () => {
    renderTable([
      makeRun({
        id: 'c',
        name: 'all',
        has_figures: true,
        has_boot_log: true,
        has_terminal_log: true,
      }),
    ]);
    expect(screen.getByText('Figures')).toBeInTheDocument();
    expect(screen.getByText('Boot log')).toBeInTheDocument();
    expect(screen.getByText('Terminal log')).toBeInTheDocument();
  });

  it('shows neither badge when the run has no figures, boot log, or terminal log', () => {
    renderTable([makeRun({ id: 'd', name: 'plain' })]);

    expect(screen.queryByText('Figures')).toBeNull();
    expect(screen.queryByText('Boot log')).toBeNull();
  });
});

describe('RunsTable commit', () => {
  it('shows a short commit linking to the commit and drops the sha tag', () => {
    renderTable([
      makeRun({
        name: 'ci-1',
        commit: '9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d3e2f1a0b',
        commit_url: 'https://github.com/o/r/commit/9a8b7c6d',
        tags: [
          { key: 'sha', value: '9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d3e2f1a0b' },
          { key: 'branch', value: 'main' },
        ],
      }),
    ]);
    const link = screen.getByText('9a8b7c6d').closest('a');
    expect(link).toHaveAttribute('href', 'https://github.com/o/r/commit/9a8b7c6d');
    expect(screen.getByText('branch=main')).toBeInTheDocument();
    expect(screen.queryByText(/^sha=/)).toBeNull();
  });

  it('does not link a non-http commit url', () => {
    renderTable([makeRun({ commit: 'abcdef0123456789', commit_url: 'javascript:alert(1)' })]);
    expect(screen.getByText('abcdef01').closest('a')).toBeNull();
  });
});

describe('RunsTable on a phone', () => {
  const original = window.matchMedia;
  beforeEach(() => {
    window.matchMedia = ((query: string) => ({
      matches: query.includes('max-width'),
      media: query,
      addEventListener: () => {},
      removeEventListener: () => {},
    })) as unknown as typeof window.matchMedia;
  });
  afterEach(() => {
    window.matchMedia = original;
  });

  it('renders run cards instead of the table', () => {
    renderTable([
      makeRun({
        id: 'x',
        name: 'hw-test-42',
        status: 'fail',
        fail_count: 2,
        error_count: 1,
        commit: 'abcdef0123456789',
      }),
    ]);
    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.getByRole('list', { name: 'Runs' })).toBeInTheDocument();
    expect(screen.getByText('hw-test-42').closest('a')).toHaveAttribute('href', '/runs/x');
    expect(screen.getByText('2 fail')).toBeInTheDocument();
    expect(screen.getByText('1 error')).toBeInTheDocument();
    expect(screen.getByText('abcdef01')).toBeInTheDocument();
  });
});
