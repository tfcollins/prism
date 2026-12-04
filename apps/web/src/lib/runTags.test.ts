import { describe, expect, it } from 'vitest';

import type { RunListItem } from '../api/types';
import { chipTags, isCommitTag, MAX_CHIP_VALUES, shortSha } from './runTags';

function run(tags: Record<string, string>): RunListItem {
  return {
    id: Math.random().toString(),
    project_id: 'p',
    name: 'r',
    status: 'pass',
    started_at: null,
    finished_at: null,
    created_at: '2026-01-01T00:00:00Z',
    pass_count: 0,
    fail_count: 0,
    error_count: 0,
    skip_count: 0,
    suite_names: [],
    tags: Object.entries(tags).map(([key, value]) => ({ key, value })),
    has_figures: false,
    has_boot_log: false,
    has_terminal_log: false,
  };
}

describe('runTags', () => {
  it('recognises commit tag keys case-insensitively', () => {
    expect(isCommitTag('sha')).toBe(true);
    expect(isCommitTag('GIT_COMMIT')).toBe(true);
    expect(isCommitTag('branch')).toBe(false);
  });

  it('shortens hex shas only', () => {
    expect(shortSha('9a8b7c6d5e4f3a2b1c0d')).toBe('9a8b7c6d');
    expect(shortSha('9a8b7c')).toBe('9a8b7c');
    expect(shortSha('v1.2.3-rc1')).toBe('v1.2.3-rc1');
  });

  it('keeps low-cardinality tags as chips and hides commits', () => {
    const runs = [
      run({ branch: 'main', sha: 'aaaaaaaaaaaaaaaa' }),
      run({ branch: 'dev', sha: 'bbbbbbbbbbbbbbbb' }),
    ];
    expect(chipTags(runs)).toEqual({ pairs: ['branch=dev', 'branch=main'], hiddenKeys: ['sha'] });
  });

  it('hides keys with too many distinct values', () => {
    const runs = Array.from({ length: MAX_CHIP_VALUES + 1 }, (_, i) =>
      run({ build: String(i), config: i % 2 ? 'a' : 'b' }),
    );
    const got = chipTags(runs);
    expect(got.hiddenKeys).toEqual(['build']);
    expect(got.pairs).toEqual(['config=a', 'config=b']);
  });
});
