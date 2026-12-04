import { ChakraProvider, defaultSystem } from '@chakra-ui/react';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import { TopBar } from '../src/components/TopBar';

vi.mock('../src/api/client', () => ({ api: { post: vi.fn() } }));
vi.mock('../src/auth/useAuth', () => ({
  useAuth: () => ({ user: { email: 'a@b.c' }, refresh: vi.fn() }),
}));
vi.mock('../src/colorMode', () => ({
  useColorMode: () => ({ colorMode: 'dark', toggleColorMode: vi.fn() }),
}));

function Where() {
  const loc = useLocation();
  return <div data-testid="where">{loc.pathname + loc.search}</div>;
}

describe('TopBar search on a phone', () => {
  it('opens a full-width search field and searches on submit', () => {
    render(
      <ChakraProvider value={defaultSystem}>
        <MemoryRouter initialEntries={['/projects']}>
          <TopBar />
          <Routes>
            <Route path="*" element={<Where />} />
          </Routes>
        </MemoryRouter>
      </ChakraProvider>,
    );
    const toggle = screen.getByRole('button', { name: 'Open search' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(toggle);
    const field = screen.getByLabelText('Search projects, runs, cases, commits');
    expect(field).toHaveFocus();
    fireEvent.change(field, { target: { value: '9a8b7c6' } });
    fireEvent.submit(field.closest('form')!);
    expect(screen.getByTestId('where')).toHaveTextContent('/search?q=9a8b7c6');
    expect(screen.queryByLabelText('Search projects, runs, cases, commits')).toBeNull();
  });
});
