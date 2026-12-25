"""Unit tests for repository discovery and GitHub API client pagination/errors."""

from unittest.mock import MagicMock

from github_client.github_api_client import GitHubAPIClient, GitHubAPIError
from github_client.github_url_parser import parse_github_url
from github_client.repository_discovery import discover_repositories


def test_discover_org_repos_filters_archived_and_forks():
    client = MagicMock(spec=GitHubAPIClient)
    client.get_authenticated_user.return_value = {"login": "alice"}
    client.list_org_repos.return_value = [
        {
            "full_name": "acme/active-py",
            "owner": {"login": "acme"},
            "name": "active-py",
            "default_branch": "main",
            "private": True,
            "archived": False,
            "fork": False,
            "html_url": "https://github.com/acme/active-py",
        },
        {
            "full_name": "acme/old-repo",
            "owner": {"login": "acme"},
            "name": "old-repo",
            "default_branch": "main",
            "private": False,
            "archived": True,
            "fork": False,
            "html_url": "https://github.com/acme/old-repo",
        },
        {
            "full_name": "acme/forked-repo",
            "owner": {"login": "acme"},
            "name": "forked-repo",
            "default_branch": "main",
            "private": False,
            "archived": False,
            "fork": True,
            "html_url": "https://github.com/acme/forked-repo",
        },
    ]

    target = parse_github_url("https://github.com/acme")
    result = discover_repositories(client, target, exclude_archived=True, exclude_forks=True)

    assert result.authenticated_user == "alice"
    assert result.total_found == 3
    assert len(result.repositories) == 1
    assert result.repositories[0].full_name == "acme/active-py"
    assert result.repositories[0].private is True
    assert result.skipped_archived == 1
    assert result.skipped_forks == 1


def test_discover_single_repo_inaccessible_logged_not_crashed():
    client = MagicMock(spec=GitHubAPIClient)
    client.get_authenticated_user.return_value = {"login": "alice"}
    client.get_repo.side_effect = GitHubAPIError("Not Found", status_code=404)

    target = parse_github_url("https://github.com/acme/secret")
    result = discover_repositories(client, target)

    assert result.authenticated_user == "alice"
    assert result.repositories == []
    assert len(result.inaccessible_errors) == 1
    assert "acme/secret" in result.inaccessible_errors[0]


def test_discover_all_authenticated_user_repos():
    client = MagicMock(spec=GitHubAPIClient)
    client.get_authenticated_user.return_value = {"login": "alice"}
    client.list_authenticated_user_repos.return_value = [
        {
            "full_name": "alice/private-tool",
            "owner": {"login": "alice"},
            "name": "private-tool",
            "default_branch": "main",
            "private": True,
            "archived": False,
            "fork": False,
            "html_url": "https://github.com/alice/private-tool",
        }
    ]

    target = parse_github_url("https://github.com/")
    result = discover_repositories(client, target)
    assert result.authenticated_user == "alice"
    assert len(result.repositories) == 1
    assert result.repositories[0].full_name == "alice/private-tool"


def test_api_client_pagination():
    session = MagicMock()
    page1 = MagicMock()
    page1.status_code = 200
    page1.json.return_value = [{"name": "repo1"}]
    page1.headers = {"Link": '<https://api.github.com/orgs/acme/repos?page=2>; rel="next"'}

    page2 = MagicMock()
    page2.status_code = 200
    page2.json.return_value = [{"name": "repo2"}]
    page2.headers = {}

    session.request.side_effect = [page1, page2]
    client = GitHubAPIClient(access_token="token", session=session, sleep_fn=lambda _: None)

    repos = client.list_org_repos("acme")
    assert [r["name"] for r in repos] == ["repo1", "repo2"]
