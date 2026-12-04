import { Text } from '@chakra-ui/react';

import { shortSha } from '../lib/runTags';

function safeUrl(url?: string | null): string | undefined {
  return url && /^https?:\/\//i.test(url) ? url : undefined;
}

/**
 * A run's source commit as a short monospace sha. It links to the commit when
 * CI gave a URL; the full sha is in the tooltip. Renders a faint em-dash when
 * there is no commit.
 */
export function CommitLink({
  sha,
  url,
  length = 8,
}: {
  sha?: string | null;
  url?: string | null;
  length?: number;
}) {
  if (!sha) {
    return (
      <Text as="span" fontSize="xs" color="var(--prism-text-faint)">
        —
      </Text>
    );
  }
  const label = shortSha(sha, length);
  const href = safeUrl(url);
  const style = { fontFamily: 'var(--prism-font-mono)', fontSize: '12px' };
  return href ? (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      title={sha}
      aria-label={`Commit ${sha}`}
      style={{ ...style, color: 'var(--prism-link)' }}
    >
      {label}
    </a>
  ) : (
    <span title={sha} aria-label={`Commit ${sha}`} style={style}>
      {label}
    </span>
  );
}
