"""Parse and validate interactive GitHub organization or repository URLs."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Literal, Optional
from urllib.parse import urlparse

_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
_REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_RESERVED_OWNERS = {
    "settings",
    "orgs",
    "organizations",
    "marketplace",
    "explore",
    "topics",
    "notifications",
    "login",
    "logout",
    "signup",
    "join",
    "pricing",
    "features",
    "enterprise",
    "search",
    "pulls",
    "issues",
}


class InvalidGitHubURLError(ValueError):
    """Raised when a supplied GitHub URL is invalid or unsupported."""


@dataclass(frozen=True)
class ParsedGitHubTarget:
    """Validated GitHub scan target (authenticated user's repos, org/owner, or single repo)."""

    target_type: Literal["all", "org", "repo"]
    owner: str
    repo: Optional[str]
    web_base_url: str
    original_url: str

    @property
    def display_name(self) -> str:
        if self.target_type == "all":
            return "All authorized repositories"
        return f"{self.owner}/{self.repo}" if self.repo else self.owner


def _normalize_input_url(raw: str, base_scheme: str, base_netloc: str) -> str:
    """Normalize SSH (git@host:owner/repo.git) and scheme-less (host/owner/repo) URLs."""
    ssh_prefix = f"git@{base_netloc.lower()}:"
    if raw.lower().startswith(ssh_prefix):
        path_part = raw[len(ssh_prefix):].lstrip("/")
        return f"{base_scheme}://{base_netloc}/{path_part}"

    if raw.lower().startswith(base_netloc.lower() + "/") or raw.lower() == base_netloc.lower():
        return f"{base_scheme}://{raw}"

    return raw


def parse_github_url(
    url: str,
    allowed_web_base_url: str = "https://github.com",
) -> ParsedGitHubTarget:
    """Validate a GitHub URL and extract either all user repos, an org, or owner/repo.

    Supported formats:
        - https://<host>/                                  (all authorized repos)
        - https://<host>/<org>                             (organization/user)
        - https://<host>/orgs/<org>[/repositories|...]     (GitHub org page URL)
        - https://<host>/<owner>/<repo>[.git]              (repository)
        - https://<host>/<owner>/<repo>/<any/nested/path>  (deep repo/tree/blob/PR/issue URL)
        - git@<host>:<owner>/<repo>.git                    (SSH clone URL)
        - <host>/<owner>[/<repo>]                          (scheme-less URL)
    """
    raw = (url or "").strip()
    if not raw:
        raise InvalidGitHubURLError("GitHub URL cannot be empty.")

    base = urlparse(allowed_web_base_url.rstrip("/"))
    normalized_raw = _normalize_input_url(raw, base.scheme or "https", base.netloc)
    parsed = urlparse(normalized_raw)

    if parsed.scheme not in ("http", "https"):
        raise InvalidGitHubURLError(
            f"Invalid URL scheme '{parsed.scheme or 'missing'}'. "
            f"Use a full URL starting with {base.scheme}://{base.netloc}/..."
        )

    if not parsed.netloc or parsed.netloc.lower() != base.netloc.lower():
        raise InvalidGitHubURLError(
            f"Unsupported host '{parsed.netloc}'. Expected '{base.netloc}'."
        )

    normalized_base = f"{base.scheme}://{base.netloc}"
    segments = [seg for seg in parsed.path.split("/") if seg]

    # Root URL -> scan all authorized repositories
    if not segments:
        return ParsedGitHubTarget(
            target_type="all",
            owner="",
            repo=None,
            web_base_url=normalized_base,
            original_url=raw,
        )

    # GitHub organization browser URLs: /orgs/<org> or /orgs/<org>/repositories/...
    if segments[0].lower() in ("orgs", "organizations"):
        if len(segments) < 2:
            raise InvalidGitHubURLError(
                f"Missing organization name after '/{segments[0]}/'."
            )
        org_name = segments[1]
        if org_name.lower() in _RESERVED_OWNERS or not _OWNER_RE.match(org_name):
            raise InvalidGitHubURLError(f"Invalid GitHub organization name: '{org_name}'.")
        return ParsedGitHubTarget(
            target_type="org",
            owner=org_name,
            repo=None,
            web_base_url=normalized_base,
            original_url=raw,
        )

    owner = segments[0]
    if owner.lower() in _RESERVED_OWNERS or not _OWNER_RE.match(owner):
        raise InvalidGitHubURLError(f"Invalid GitHub organization or owner name: '{owner}'.")

    # Single segment -> organization or user profile URL
    if len(segments) == 1:
        return ParsedGitHubTarget(
            target_type="org",
            owner=owner,
            repo=None,
            web_base_url=normalized_base,
            original_url=raw,
        )

    # Two or more segments -> extract owner and repository name (ignoring nested paths like /tree/main/...)
    repo = segments[1]
    if repo.endswith(".git"):
        repo = repo[:-4]

    if not repo or repo in (".", "..") or not _REPO_RE.match(repo):
        raise InvalidGitHubURLError(f"Invalid GitHub repository name: '{segments[1]}'.")

    return ParsedGitHubTarget(
        target_type="repo",
        owner=owner,
        repo=repo,
        web_base_url=normalized_base,
        original_url=raw,
    )
