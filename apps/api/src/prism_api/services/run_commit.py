"""Resolve the source commit a run was built/tested from.

CI uploads record it as ``ci.sha`` (+ ``ci.commit_url``); older or hand-rolled
uploads carry it as a tag such as ``sha=<hash>``. Callers get one ``(sha, url)``.
"""

from collections.abc import Mapping
from typing import Any

# Tag keys (case-insensitive) that hold a run's commit. They change on almost every
# run, so the web UI shows them as a commit column + search, not as filter chips.
COMMIT_TAG_KEYS = ("sha", "commit", "commit_sha", "git_sha", "git_commit", "revision")


def commit_tag(tags: Mapping[str, str]) -> str | None:
    lowered = {k.lower(): v for k, v in tags.items() if v}
    return next((lowered[k] for k in COMMIT_TAG_KEYS if k in lowered), None)


def run_commit(
    ci: Mapping[str, Any] | None, tags: Mapping[str, str]
) -> tuple[str | None, str | None]:
    ci = ci or {}
    sha = ci.get("sha") if isinstance(ci.get("sha"), str) and ci.get("sha") else None
    sha = sha or commit_tag(tags)
    if sha is None:
        return None, None
    url = ci.get("commit_url") if isinstance(ci.get("commit_url"), str) else None
    if url is None and ci.get("sha") == sha:
        repo = ci.get("repository")
        if ci.get("provider") == "github" and isinstance(repo, str) and repo.count("/") == 1:
            url = f"https://github.com/{repo}/commit/{sha}"
    return sha, url or None
