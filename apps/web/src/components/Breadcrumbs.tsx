import { Box, Flex, Text } from '@chakra-ui/react';
import { Link, useLocation } from 'react-router-dom';

import { useProjects, useRun } from '../api/queries';

function Sep() {
  return (
    <Text mx={2} color="var(--prism-text-faint)" fontSize="sm" flexShrink={0}>
      /
    </Text>
  );
}

function Crumb({ children, to }: { children: React.ReactNode; to?: string }) {
  if (to) {
    return (
      <Link
        to={to}
        style={{
          color: 'var(--prism-text-subtle)',
          fontSize: '13px',
          textDecoration: 'none',
          flexShrink: 0,
          whiteSpace: 'nowrap',
        }}
      >
        {children}
      </Link>
    );
  }
  // The current page's crumb is the one that shrinks: long CI run names end in
  // an ellipsis (full name on hover) instead of pushing the top bar off-screen.
  return (
    <Text
      fontSize="sm"
      color="var(--prism-text)"
      fontWeight="500"
      truncate
      minW={0}
      title={typeof children === 'string' ? children : undefined}
    >
      {children}
    </Text>
  );
}

/** "Projects /" — dropped on phones, where the bar has no room for it. */
function ProjectsPrefix() {
  return (
    <Flex align="center" display={{ base: 'none', sm: 'flex' }} flexShrink={0}>
      <ProjectsCrumb />
      <Sep />
    </Flex>
  );
}

function ProjectsCrumb() {
  return <Crumb to="/projects">Projects</Crumb>;
}

function ProjectCrumb({ slug }: { slug: string }) {
  return (
    <Flex align="center" minW={0}>
      <ProjectsPrefix />
      <Crumb>{slug}</Crumb>
    </Flex>
  );
}

function RunCrumb({ runId }: { runId: string }) {
  const run = useRun(runId);
  const projects = useProjects();
  const projectSlug = projects.data?.find((p) => p.id === run.data?.project_id)?.slug;

  return (
    <Flex align="center" minW={0}>
      <ProjectsPrefix />
      {projectSlug ? (
        <Crumb to={`/projects/${projectSlug}`}>{projectSlug}</Crumb>
      ) : (
        <Crumb>…</Crumb>
      )}
      <Sep />
      <Crumb>{run.data?.name ?? '…'}</Crumb>
    </Flex>
  );
}

export function Breadcrumbs() {
  const { pathname } = useLocation();
  const segments = pathname.split('/').filter(Boolean);

  if (segments.length === 0) {
    return (
      <Flex align="center">
        <Crumb>Overview</Crumb>
      </Flex>
    );
  }
  if (segments[0] === 'projects') {
    if (segments.length >= 2) return <ProjectCrumb slug={segments[1]} />;
    return (
      <Flex align="center">
        <Crumb>Projects</Crumb>
      </Flex>
    );
  }
  if (segments[0] === 'runs' && segments.length >= 2) {
    return <RunCrumb runId={segments[1]} />;
  }
  if (segments[0] === 'compare') {
    return (
      <Flex align="center">
        <Crumb>Compare</Crumb>
      </Flex>
    );
  }
  if (segments[0] === 'admin') {
    return (
      <Flex align="center">
        <Crumb>Admin</Crumb>
      </Flex>
    );
  }
  return <Box />;
}
