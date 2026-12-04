import type { RunListItem } from '../api/types';

/** Tag keys (case-insensitive) that hold a run's source commit. Mirrors the API's
 * `services/run_commit.COMMIT_TAG_KEYS`. They're shown as a commit column and are
 * searchable, never offered as filter chips. */
export const COMMIT_TAG_KEYS = ['sha', 'commit', 'commit_sha', 'git_sha', 'git_commit', 'revision'];

/** A tag key with more distinct values than this changes nearly every run, so a
 * chip per value is noise — search finds those instead. */
export const MAX_CHIP_VALUES = 10;

export function isCommitTag(key: string): boolean {
  return COMMIT_TAG_KEYS.includes(key.toLowerCase());
}

/** Git-style short sha for hex hashes; anything else is returned unchanged. */
export function shortSha(sha: string, length = 8): string {
  return /^[0-9a-f]{12,}$/i.test(sha) ? sha.slice(0, length) : sha;
}

export interface ChipTags {
  /** `key=value` pairs worth a filter chip, sorted. */
  pairs: string[];
  /** Keys left out (commit-like or too many values); search covers them. */
  hiddenKeys: string[];
}

export function chipTags(runs: RunListItem[]): ChipTags {
  const values = new Map<string, Set<string>>();
  for (const r of runs)
    for (const t of r.tags) {
      if (!values.has(t.key)) values.set(t.key, new Set());
      values.get(t.key)!.add(t.value);
    }
  const pairs: string[] = [];
  const hiddenKeys: string[] = [];
  for (const [key, vals] of values) {
    if (isCommitTag(key) || vals.size > MAX_CHIP_VALUES) {
      hiddenKeys.push(key);
      continue;
    }
    for (const v of vals) pairs.push(`${key}=${v}`);
  }
  return { pairs: pairs.sort(), hiddenKeys: hiddenKeys.sort() };
}
