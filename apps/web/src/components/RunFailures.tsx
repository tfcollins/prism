import { Box, Flex, Stack, Text } from '@chakra-ui/react';
import { useState } from 'react';

import type { FailedCase } from '../api/types';
import { firstLine } from '../lib/failure';
import { parseTestId } from '../lib/parseTestId';

const COLLAPSED = 5;

/**
 * The failed and errored cases of a run, shown at the top of the run page. You
 * usually arrive from a red CI job link, so the page leads with what failed and
 * why, and tapping a case opens it in the case pane.
 */
export function RunFailures({
  failures,
  failCount,
  selectedCaseId,
  onSelect,
}: {
  failures: FailedCase[];
  /** Total failed + errored cases (the list may be capped server-side). */
  failCount: number;
  selectedCaseId: string | null;
  onSelect: (caseId: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  if (failures.length === 0) return null;
  const shown = expanded ? failures : failures.slice(0, COLLAPSED);
  const total = Math.max(failCount, failures.length);
  return (
    <Box
      as="section"
      aria-label="Failures"
      mb={4}
      borderWidth={1}
      borderColor="var(--prism-status-fail-fg)"
      borderRadius="lg"
      bg="var(--prism-bg-surface)"
      overflow="hidden"
    >
      <Text
        px={3}
        py={2}
        fontSize="xs"
        fontWeight={600}
        textTransform="uppercase"
        letterSpacing="1px"
        color="var(--prism-danger-fg)"
        bg="var(--prism-danger-bg)"
      >
        {total} failed case{total === 1 ? '' : 's'}
      </Text>
      <Stack as="ul" listStyleType="none" m={0} p={0} gap={0}>
        {shown.map((f) => {
          const { baseName, params } = parseTestId(f.name);
          const msg = firstLine(f.failure_message);
          const selected = f.id === selectedCaseId;
          return (
            <Box as="li" key={f.id} borderTopWidth={1} borderColor="var(--prism-border)">
              <Box
                as="button"
                onClick={() => onSelect(f.id)}
                aria-current={selected ? 'true' : undefined}
                w="100%"
                textAlign="left"
                px={3}
                py={2}
                minH="44px"
                cursor="pointer"
                bg={selected ? 'var(--prism-sidebar-active-bg)' : 'transparent'}
                _hover={{ bg: 'var(--prism-bg-hover)' }}
              >
                <Flex align="baseline" gap={2} wrap="wrap">
                  <Text as="span" fontWeight={600} fontSize="sm" overflowWrap="anywhere">
                    {baseName}
                  </Text>
                  {params.length > 0 && (
                    <Text as="span" fontSize="xs" color="var(--prism-text-subtle)">
                      [{params.map((p) => p.value).join(', ')}]
                    </Text>
                  )}
                  {f.status === 'error' && (
                    <Text as="span" fontSize="xs" color="var(--prism-status-fail-fg)">
                      error
                    </Text>
                  )}
                  <Text as="span" fontSize="xs" color="var(--prism-text-faint)">
                    {f.suite_name}
                    {f.classname ? ` · ${f.classname}` : ''}
                  </Text>
                </Flex>
                {msg && (
                  <Text
                    mt={1}
                    fontFamily="var(--prism-font-mono)"
                    fontSize="xs"
                    color="var(--prism-danger-fg)"
                    lineClamp={2}
                    overflowWrap="anywhere"
                  >
                    {msg}
                  </Text>
                )}
              </Box>
            </Box>
          );
        })}
      </Stack>
      {(failures.length > COLLAPSED || total > failures.length) && (
        <Flex
          px={3}
          py={2}
          gap={3}
          borderTopWidth={1}
          borderColor="var(--prism-border)"
          fontSize="xs"
          color="var(--prism-text-subtle)"
        >
          {failures.length > COLLAPSED && (
            <Box
              as="button"
              onClick={() => setExpanded((e) => !e)}
              color="var(--prism-link)"
              cursor="pointer"
              minH="32px"
            >
              {expanded ? 'Show fewer' : `Show all ${failures.length}`}
            </Box>
          )}
          {total > failures.length && (
            <Text alignSelf="center">{total - failures.length} more in the test tree below</Text>
          )}
        </Flex>
      )}
    </Box>
  );
}
