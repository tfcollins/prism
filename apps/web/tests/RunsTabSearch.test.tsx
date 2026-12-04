import { ChakraProvider, defaultSystem } from '@chakra-ui/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ProjectDashboardPage } from '../src/pages/ProjectDashboardPage';

const mockGet = vi.hoisted(() => vi.fn());

vi.mock('../src/api/client', () => ({
  api: { get: mockGet, post: vi.fn(), put: vi.fn(), delete: vi.fn(), defaults: {} },
}));
vi.mock('../src/components/AppShell', () => ({
  AppShell: ({ children }: { children: ReactNode }) => <div>{children}</div>,
}));
vi.mock('plotly.js-basic-dist', () => ({ default: {} }));
vi.mock('react-plotly.js/factory', () => ({ default: () => () => null }));
vi.mock('../src/colorMode', () => ({
  useColorMode: () => ({ colorMode: 'dark', setColorMode: vi.fn(), toggleColorMode: vi.fn() }),
}));
vi.mock('../src/auth/useAuth', () => ({ useAuth: () => ({ user: null }) }));

function run(i: number, extra: Record<string, unknown> = {}) {
  const sha = `${i}`.padStart(2, '0').repeat(20);
  return {
    id: `r${i}`,
    project_id: 'p',
    name: `ci-${i}`,
    status: 'pass',
    started_at: null,
    finished_at: null,
    created_at: '2026-06-01T00:00:00Z',
    pass_count: 1,
    fail_count: 0,
    error_count: 0,
    skip_count: 0,
    suite_names: ['hw'],
    tags: [
      { key: 'sha', value: sha },
      { key: 'branch', value: i % 2 ? 'main' : 'dev' },
    ],
    has_figures: false,
    has_boot_log: false,
    has_terminal_log: false,
    commit: sha,
    commit_url: null,
    ...extra,
  };
}

const RECENT = Array.from({ length: 12 }, (_, i) => run(i + 1));
const OLD = run(99, { name: 'old-build' });

function routeData(url: string, config?: { params?: Record<string, string> }) {
  if (url.endsWith('/regressions')) return { data: { events: [] } };
  if (url === '/runs') {
    const q = config?.params?.q;
    if (q) return { data: q.startsWith('9999') ? [OLD] : [] };
    return { data: RECENT };
  }
  return { data: [] };
}

function renderDashboard() {
  render(
    <ChakraProvider value={defaultSystem}>
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter initialEntries={['/projects/hw']}>
          <Routes>
            <Route path="/projects/:slug" element={<ProjectDashboardPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    </ChakraProvider>,
  );
}

describe('Runs tab search', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    mockGet.mockImplementation((url: string, config?: { params?: Record<string, string> }) =>
      Promise.resolve(routeData(url, config)),
    );
  });

  it('offers branch chips but not one chip per sha', async () => {
    renderDashboard();
    await waitFor(() => expect(screen.getByText('ci-1')).toBeInTheDocument());
    expect(screen.getByRole('button', { name: 'branch=main' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^sha=/ })).toBeNull();
    expect(
      screen.getByText(/Search to filter by sha\. It changes almost every run/),
    ).toBeInTheDocument();
  });

  it('searches the server for a sha beyond the loaded runs', async () => {
    renderDashboard();
    await waitFor(() => expect(screen.getByText('ci-1')).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText('Search runs'), { target: { value: '99999999' } });
    await waitFor(() => expect(screen.getByText('old-build')).toBeInTheDocument());
    expect(screen.queryByText('ci-1')).toBeNull();
    expect(mockGet).toHaveBeenCalledWith('/runs', {
      params: { project: 'hw', q: '99999999' },
    });
    expect(screen.getByText(/1 run matching/)).toBeInTheDocument();
  });
});
