"""GitHub REST API client with retries, rate-limit handling, and pagination."""

from __future__ import annotations

import base64
import logging
import time
from typing import Any, Callable, Optional

import requests

logger = logging.getLogger(__name__)


class GitHubAPIError(RuntimeError):
    """Raised when a GitHub REST API request fails."""

    def __init__(self, message: str, status_code: Optional[int] = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class GitHubAPIClient:
    """Lightweight REST client for GitHub API requests."""

    def __init__(
        self,
        access_token: str,
        api_base_url: str = "https://api.github.com",
        timeout_seconds: int = 20,
        max_retries: int = 3,
        token_refresh_callback: Optional[Callable[[], str]] = None,
        session: Optional[requests.Session] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.api_base_url = api_base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.token_refresh_callback = token_refresh_callback
        self.session = session or requests.Session()
        self.sleep_fn = sleep_fn
        self._access_token = access_token

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._access_token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "github-python-package-inventory/1.0",
        }

    def request(
        self,
        method: str,
        path_or_url: str,
        params: Optional[dict[str, Any]] = None,
    ) -> requests.Response:
        """Execute an HTTP request with retry, rate-limit, and token-refresh handling."""
        url = (
            path_or_url
            if path_or_url.startswith(("http://", "https://"))
            else f"{self.api_base_url}/{path_or_url.lstrip('/')}"
        )
        refreshed_once = False

        for attempt in range(self.max_retries + 1):
            try:
                response = self.session.request(
                    method=method,
                    url=url,
                    params=params,
                    headers=self._headers(),
                    timeout=self.timeout_seconds,
                )
            except requests.RequestException as exc:
                if attempt < self.max_retries:
                    backoff = 2**attempt
                    logger.warning("Network error on %s (%s). Retrying in %ss...", url, exc, backoff)
                    self.sleep_fn(backoff)
                    continue
                raise GitHubAPIError(f"Network error calling GitHub API: {exc}") from exc

            # Handle expired token via optional refresh callback
            if response.status_code == 401 and self.token_refresh_callback and not refreshed_once:
                logger.info("Received 401 Unauthorized; attempting token refresh.")
                self._access_token = self.token_refresh_callback()
                refreshed_once = True
                continue

            # Handle primary or secondary rate limits
            if response.status_code in (403, 429) and self._is_rate_limited(response):
                if attempt < self.max_retries:
                    wait_seconds = self._rate_limit_wait_seconds(response, attempt)
                    logger.warning("GitHub API rate limit hit. Waiting %.1fs before retry...", wait_seconds)
                    self.sleep_fn(wait_seconds)
                    continue
                raise GitHubAPIError("GitHub API rate limit exceeded.", status_code=response.status_code)

            # Retry transient 5xx responses
            if response.status_code >= 500 and attempt < self.max_retries:
                backoff = 2**attempt
                logger.warning("GitHub API %s error. Retrying in %ss...", response.status_code, backoff)
                self.sleep_fn(backoff)
                continue

            if response.status_code >= 400:
                message = self._extract_error_message(response)
                raise GitHubAPIError(
                    f"GitHub API error ({response.status_code}): {message}",
                    status_code=response.status_code,
                )

            return response

        raise GitHubAPIError("Exhausted retries calling GitHub API.")

    @staticmethod
    def _is_rate_limited(response: requests.Response) -> bool:
        if response.status_code == 429:
            return True
        remaining = response.headers.get("X-RateLimit-Remaining")
        if remaining == "0":
            return True
        return "rate limit" in response.text.lower()

    @staticmethod
    def _rate_limit_wait_seconds(response: requests.Response, attempt: int) -> float:
        retry_after = response.headers.get("Retry-After")
        if retry_after and retry_after.isdigit():
            return min(float(retry_after), 60.0)
        reset = response.headers.get("X-RateLimit-Reset")
        if reset and reset.isdigit():
            delta = max(1.0, float(int(reset) - int(time.time()) + 1))
            return min(delta, 60.0)
        return float(2 ** (attempt + 1))

    @staticmethod
    def _extract_error_message(response: requests.Response) -> str:
        try:
            data = response.json()
            if isinstance(data, dict) and data.get("message"):
                return str(data["message"])
        except ValueError:
            pass
        return response.text[:200] or "Unknown error"

    def get_json(self, path_or_url: str, params: Optional[dict[str, Any]] = None) -> Any:
        return self.request("GET", path_or_url, params=params).json()

    def get_paginated(self, path: str, params: Optional[dict[str, Any]] = None) -> list[dict]:
        """Fetch all pages for a paginated GitHub REST endpoint."""
        results: list[dict] = []
        next_url: Optional[str] = path
        next_params = dict(params or {})
        next_params.setdefault("per_page", 100)

        while next_url:
            response = self.request("GET", next_url, params=next_params)
            data = response.json()
            if isinstance(data, list):
                results.extend(data)
            else:
                break
            next_url = self._parse_next_link(response.headers.get("Link", ""))
            next_params = None  # next_url already contains query params

        return results

    @staticmethod
    def _parse_next_link(link_header: str) -> Optional[str]:
        if not link_header:
            return None
        for part in link_header.split(","):
            sections = [s.strip() for s in part.split(";")]
            if len(sections) >= 2 and sections[1] == 'rel="next"':
                url = sections[0]
                if url.startswith("<") and url.endswith(">"):
                    return url[1:-1]
        return None

    # --- High-level GitHub API helpers ---

    def get_authenticated_user(self) -> dict:
        return self.get_json("/user")

    def get_repo(self, owner: str, repo: str) -> dict:
        return self.get_json(f"/repos/{owner}/{repo}")

    def list_org_repos(self, org: str) -> list[dict]:
        return self.get_paginated(f"/orgs/{org}/repos", params={"type": "all"})

    def list_user_repos(self, username: str) -> list[dict]:
        return self.get_paginated(f"/users/{username}/repos", params={"type": "all"})

    def list_authenticated_user_repos(self) -> list[dict]:
        return self.get_paginated(
            "/user/repos",
            params={"affiliation": "owner,collaborator,organization_member"},
        )

    def get_repo_languages(self, owner: str, repo: str) -> dict[str, int]:
        return self.get_json(f"/repos/{owner}/{repo}/languages")

    def get_repo_tree(self, owner: str, repo: str, branch: str) -> list[dict]:
        data = self.get_json(
            f"/repos/{owner}/{repo}/git/trees/{branch}",
            params={"recursive": "1"},
        )
        return data.get("tree", [])

    def get_file_content(
        self,
        owner: str,
        repo: str,
        path: str,
        ref: Optional[str] = None,
    ) -> Optional[str]:
        params = {"ref": ref} if ref else None
        data = self.get_json(f"/repos/{owner}/{repo}/contents/{path}", params=params)
        if not isinstance(data, dict) or data.get("encoding") != "base64":
            return None
        raw_content = data.get("content", "")
        try:
            return base64.b64decode(raw_content).decode("utf-8", errors="replace")
        except Exception as exc:
            logger.debug("Failed to decode %s/%s:%s (%s)", owner, repo, path, exc)
            return None
