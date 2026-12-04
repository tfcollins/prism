import { ChakraProvider } from '@chakra-ui/react';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { FailedCase } from '../api/types';
import { system } from '../theme';
import { RunFailures } from './RunFailures';

function failure(i: number, extra: Partial<FailedCase> = {}): FailedCase {
  return {
    id: `c${i}`,
    suite_name: 'hw',
    classname: 'test_rx',
    name: `test_case_${i}`,
    status: 'fail',
    failure_message: `AssertionError: case ${i} failed\n  detail line`,
    ...extra,
  };
}

function renderIt(failures: FailedCase[], failCount = failures.length, onSelect = vi.fn()) {
  render(
    <ChakraProvider value={system}>
      <RunFailures
        failures={failures}
        failCount={failCount}
        selectedCaseId={null}
        onSelect={onSelect}
      />
    </ChakraProvider>,
  );
  return onSelect;
}

describe('RunFailures', () => {
  it('renders nothing for a passing run', () => {
    const { container } = render(
      <ChakraProvider value={system}>
        <RunFailures failures={[]} failCount={0} selectedCaseId={null} onSelect={vi.fn()} />
      </ChakraProvider>,
    );
    expect(container.textContent).toBe('');
  });

  it('lists each failure with the first line of its message and selects on tap', () => {
    const onSelect = renderIt([
      failure(1),
      failure(2, { status: 'error', name: 'test_boot[board=zcu102]' }),
    ]);
    expect(screen.getByText('2 failed cases')).toBeInTheDocument();
    expect(screen.getByText('AssertionError: case 1 failed')).toBeInTheDocument();
    expect(screen.queryByText(/detail line/)).toBeNull();
    expect(screen.getByText('test_boot')).toBeInTheDocument();
    expect(screen.getByText('[zcu102]')).toBeInTheDocument();
    expect(screen.getByText('error')).toBeInTheDocument();
    fireEvent.click(screen.getByText('test_case_1'));
    expect(onSelect).toHaveBeenCalledWith('c1');
  });

  it('collapses long lists and notes failures beyond the server cap', () => {
    renderIt(
      Array.from({ length: 8 }, (_, i) => failure(i)),
      120,
    );
    expect(screen.getByText('120 failed cases')).toBeInTheDocument();
    expect(screen.queryByText('test_case_6')).toBeNull();
    fireEvent.click(screen.getByText('Show all 8'));
    expect(screen.getByText('test_case_6')).toBeInTheDocument();
    expect(screen.getByText('112 more in the test tree below')).toBeInTheDocument();
  });
});
