"""Unit tests for github_client.github_url_parser."""

import pytest

from github_client.github_url_parser import InvalidGitHubURLError, parse_github_url


def test_parse_root_url_for_all_authorized_repos():
    target = parse_github_url("https://github.com/")
    assert target.target_type == "all"
    assert target.owner == ""
    assert target.repo is None


def test_parse_org_url():
    target = parse_github_url("https://github.com/my-organization")
    assert target.target_type == "org"
    assert target.owner == "my-organization"
    assert target.repo is None
    assert target.display_name == "my-organization"


def test_parse_org_url_trailing_slash_and_query():
    target = parse_github_url("  https://github.com/my-org/?tab=repositories  ")
    assert target.target_type == "org"
    assert target.owner == "my-org"


def test_parse_orgs_browser_url():
    target = parse_github_url("https://github.com/orgs/my-org/repositories")
    assert target.target_type == "org"
    assert target.owner == "my-org"
    assert target.repo is None


def test_parse_repo_url():
    target = parse_github_url("https://github.com/my-org/my-repo")
    assert target.target_type == "repo"
    assert target.owner == "my-org"
    assert target.repo == "my-repo"
    assert target.display_name == "my-org/my-repo"


def test_parse_repo_url_with_git_suffix():
    target = parse_github_url("https://github.com/my-org/my-repo.git")
    assert target.target_type == "repo"
    assert target.repo == "my-repo"


@pytest.mark.parametrize(
    "nested_url",
    [
        "https://github.com/my-org/my-repo/tree/main",
        "https://github.com/my-org/my-repo/tree/main/src/nested/folder",
        "https://github.com/my-org/my-repo/blob/main/requirements.txt#L10",
        "https://github.com/my-org/my-repo/issues/42",
        "https://github.com/my-org/my-repo/pulls?q=is%3Aopen",
        "git@github.com:my-org/my-repo.git",
        "github.com/my-org/my-repo/tree/dev/sub",
    ],
)
def test_parse_nested_and_alternate_repo_urls(nested_url):
    target = parse_github_url(nested_url)
    assert target.target_type == "repo"
    assert target.owner == "my-org"
    assert target.repo == "my-repo"


def test_parse_custom_enterprise_base_url():
    target = parse_github_url(
        "https://github.enterprise.local/team/service/tree/main/app",
        allowed_web_base_url="https://github.enterprise.local",
    )
    assert target.target_type == "repo"
    assert target.owner == "team"
    assert target.repo == "service"


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "my-org/my-repo",
        "ftp://github.com/my-org",
        "https://gitlab.com/my-org/my-repo",
        "https://github.com/orgs/",
        "https://github.com/login/device",
        "https://github.com/settings",
        "https://github.com/-bad-owner",
    ],
)
def test_invalid_urls_rejected(bad_url):
    with pytest.raises(InvalidGitHubURLError):
        parse_github_url(bad_url)
