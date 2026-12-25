"""Discover authorized repositories for a GitHub organization or repository target."""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from typing import Optional

from github_client.github_api_client import GitHubAPIClient, GitHubAPIError
from github_client.github_url_parser import ParsedGitHubTarget

logger = logging.getLogger(__name__)


@dataclass
class RepositoryInfo:
    """Normalized metadata for a discovered GitHub repository."""

    full_name: str
    owner: str
    name: str
    default_branch: str
    private: bool
    archived: bool
    fork: bool
    html_url: str
    description: str = ""

    @classmethod
    def from_api_dict(cls, item: dict) -> "RepositoryInfo":
        owner_data = item.get("owner") or {}
        owner = owner_data.get("login", "")
        name = item.get("name", "")
        return cls(
            full_name=item.get("full_name") or f"{owner}/{name}",
            owner=owner,
            name=name,
            default_branch=item.get("default_branch") or "main",
            private=bool(item.get("private", False)),
            archived=bool(item.get("archived", False)),
            fork=bool(item.get("fork", False)),
            html_url=item.get("html_url", ""),
            description=item.get("description") or "",
        )


@dataclass
class DiscoveryResult:
    """Result of repository discovery including counts and non-fatal access errors."""

    authenticated_user: str
    repositories: list[RepositoryInfo] = field(default_factory=list)
    total_found: int = 0
    skipped_archived: int = 0
    skipped_forks: int = 0
    skipped_private: int = 0
    inaccessible_errors: list[str] = field(default_factory=list)


def discover_repositories(
    client: GitHubAPIClient,
    target: ParsedGitHubTarget,
    exclude_archived: bool = True,
    exclude_forks: bool = True,
    include_private: bool = True,
) -> DiscoveryResult:
    """Identify the authenticated user and retrieve authorized repositories."""
    user_data = client.get_authenticated_user()
    username = user_data.get("login", "unknown")
    result = DiscoveryResult(authenticated_user=username)

    if target.target_type == "all":
        _discover_authenticated_user_repos(
            client=client,
            result=result,
            exclude_archived=exclude_archived,
            exclude_forks=exclude_forks,
            include_private=include_private,
        )
        return result

    if target.target_type == "repo":
        _discover_single_repo(
            client=client,
            target=target,
            result=result,
            exclude_archived=exclude_archived,
            exclude_forks=exclude_forks,
            include_private=include_private,
        )
        return result

    _discover_org_repos(
        client=client,
        owner=target.owner,
        authenticated_user=username,
        result=result,
        exclude_archived=exclude_archived,
        exclude_forks=exclude_forks,
        include_private=include_private,
    )
    return result


def _discover_authenticated_user_repos(
    client: GitHubAPIClient,
    result: DiscoveryResult,
    exclude_archived: bool,
    exclude_forks: bool,
    include_private: bool,
) -> None:
    try:
        raw_repos = client.list_authenticated_user_repos()
    except GitHubAPIError as exc:
        msg = f"Cannot list repositories for authenticated user: {exc}"
        logger.error(msg)
        result.inaccessible_errors.append(msg)
        return

    result.total_found = len(raw_repos)
    for item in raw_repos:
        repo = RepositoryInfo.from_api_dict(item)
        if _should_include(repo, result, exclude_archived, exclude_forks, include_private):
            result.repositories.append(repo)


def _discover_single_repo(
    client: GitHubAPIClient,
    target: ParsedGitHubTarget,
    result: DiscoveryResult,
    exclude_archived: bool,
    exclude_forks: bool,
    include_private: bool,
) -> None:
    repo_name = target.repo or ""
    try:
        item = client.get_repo(target.owner, repo_name)
    except GitHubAPIError as exc:
        msg = f"Cannot access repository {target.owner}/{repo_name}: {exc}"
        logger.error(msg)
        result.inaccessible_errors.append(msg)
        return

    result.total_found = 1
    repo = RepositoryInfo.from_api_dict(item)
    if _should_include(repo, result, exclude_archived, exclude_forks, include_private):
        result.repositories.append(repo)


def _discover_org_repos(
    client: GitHubAPIClient,
    owner: str,
    authenticated_user: str,
    result: DiscoveryResult,
    exclude_archived: bool,
    exclude_forks: bool,
    include_private: bool,
) -> None:
    raw_repos: Optional[list[dict]] = None
    try:
        raw_repos = client.list_org_repos(owner)
    except GitHubAPIError as exc:
        if exc.status_code == 404:
            logger.info("'%s' is not an organization; checking user repositories.", owner)
            try:
                if owner.lower() == authenticated_user.lower():
                    all_user_repos = client.list_authenticated_user_repos()
                    raw_repos = [
                        r for r in all_user_repos
                        if (r.get("owner") or {}).get("login", "").lower() == owner.lower()
                    ]
                else:
                    raw_repos = client.list_user_repos(owner)
            except GitHubAPIError as user_exc:
                msg = f"Cannot access organization or user '{owner}': {user_exc}"
                logger.error(msg)
                result.inaccessible_errors.append(msg)
                return
        else:
            msg = f"Cannot access organization '{owner}': {exc}"
            logger.error(msg)
            result.inaccessible_errors.append(msg)
            return

    result.total_found = len(raw_repos)
    for item in raw_repos:
        try:
            repo = RepositoryInfo.from_api_dict(item)
        except Exception as exc:
            msg = f"Skipping malformed repository entry in '{owner}': {exc}"
            logger.warning(msg)
            result.inaccessible_errors.append(msg)
            continue

        if _should_include(repo, result, exclude_archived, exclude_forks, include_private):
            result.repositories.append(repo)


def _should_include(
    repo: RepositoryInfo,
    result: DiscoveryResult,
    exclude_archived: bool,
    exclude_forks: bool,
    include_private: bool,
) -> bool:
    if exclude_archived and repo.archived:
        result.skipped_archived += 1
        logger.debug("Skipping archived repository: %s", repo.full_name)
        return False
    if exclude_forks and repo.fork:
        result.skipped_forks += 1
        logger.debug("Skipping forked repository: %s", repo.full_name)
        return False
    if not include_private and repo.private:
        result.skipped_private += 1
        logger.debug("Skipping private repository: %s", repo.full_name)
        return False
    return True
