"""Interactive GitHub Python Package Inventory CLI."""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path
import sys
from typing import Any, Optional

import yaml

from dependency_analyzer.package_normalizer import normalize_records
from dependency_analyzer.version_analyzer import analyze_packages
from github_client.github_api_client import GitHubAPIClient, GitHubAPIError
from github_client.github_auth import AuthenticationError, GitHubDeviceAuth, SecureTokenStore
from github_client.github_url_parser import (
    InvalidGitHubURLError,
    ParsedGitHubTarget,
    parse_github_url,
)
from github_client.repository_discovery import RepositoryInfo, discover_repositories
from reporting.csv_report import write_csv_report
from reporting.excel_report import RepoScanReportRow, ScanMetadata, write_excel_report
from repository_scanner.dependency_scanner import PackageRecord, scan_declared_dependencies
from repository_scanner.import_scanner import scan_source_imports
from repository_scanner.language_detector import LanguageClassification, classify_repository

DEFAULT_CONFIG_PATH = Path(__file__).parent / "config" / "config.yaml"
logger = logging.getLogger(__name__)


def load_config(config_path: Path = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    """Load YAML configuration and apply optional environment variable overrides."""
    with config_path.open("r", encoding="utf-8") as fh:
        config = yaml.safe_load(fh) or {}

    github_cfg = config.setdefault("github", {})
    env_client_id = os.environ.get("GITHUB_APP_CLIENT_ID")
    if env_client_id:
        github_cfg["client_id"] = env_client_id.strip()
    env_scope = os.environ.get("GITHUB_OAUTH_SCOPE")
    if env_scope is not None:
        github_cfg["scope"] = env_scope.strip()

    return config


def configure_logging(level_name: str = "INFO") -> None:
    level = getattr(logging, level_name.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def prompt_for_github_url(web_base_url: str, initial_url: Optional[str] = None) -> ParsedGitHubTarget:
    """Prompt the user interactively for a valid GitHub organization or repository URL."""
    if initial_url:
        return parse_github_url(initial_url, allowed_web_base_url=web_base_url)

    print("\n=== GitHub Python Package Inventory ===")
    print("Enter a GitHub URL (or press Enter to scan all repositories you can access):")
    print(f"  - {web_base_url}/                           (all your authorized repos)")
    print(f"  - {web_base_url}/my-organization            (all repos in an org)")
    print(f"  - {web_base_url}/my-organization/my-repo    (single repository)\n")

    while True:
        try:
            raw_url = input("GitHub URL: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nCancelled by user.")
            sys.exit(1)

        if not raw_url:
            raw_url = f"{web_base_url.rstrip('/')}/"

        try:
            return parse_github_url(raw_url, allowed_web_base_url=web_base_url)
        except InvalidGitHubURLError as exc:
            print(f"[Invalid URL] {exc}\nPlease try again.\n")


def _scan_single_repository(
    client: GitHubAPIClient,
    repo: RepositoryInfo,
    ignore_dirs: list[str],
    max_python_files: int,
) -> tuple[LanguageClassification, list[PackageRecord], Optional[str]]:
    """Inspect a single repository: classify language and extract Python packages if applicable."""
    try:
        languages = client.get_repo_languages(repo.owner, repo.name)
        tree = client.get_repo_tree(repo.owner, repo.name, repo.default_branch)
    except GitHubAPIError as exc:
        empty_cls = LanguageClassification(
            is_python=False,
            classification="Inaccessible",
            python_percentage=0.0,
        )
        return empty_cls, [], str(exc)

    file_paths = [item["path"] for item in tree if item.get("type") == "blob" and item.get("path")]
    classification = classify_repository(languages, file_paths, ignore_dirs=ignore_dirs)

    if not classification.is_python:
        return classification, [], None

    declared = scan_declared_dependencies(
        client=client,
        owner=repo.owner,
        repo_name=repo.name,
        default_branch=repo.default_branch,
        file_paths=file_paths,
        ignore_dirs=ignore_dirs,
    )
    inferred = scan_source_imports(
        client=client,
        owner=repo.owner,
        repo_name=repo.name,
        default_branch=repo.default_branch,
        file_paths=file_paths,
        max_python_files=max_python_files,
        ignore_dirs=ignore_dirs,
    )
    return classification, declared + inferred, None


def run_inventory(
    config_path: Path = DEFAULT_CONFIG_PATH,
    url: Optional[str] = None,
    force_login: bool = False,
) -> int:
    """Run the end-to-end interactive GitHub Python package inventory workflow."""
    config = load_config(config_path)
    configure_logging((config.get("logging") or {}).get("level", "INFO"))

    github_cfg = config.get("github") or {}
    discovery_cfg = config.get("discovery") or {}
    scanner_cfg = config.get("scanner") or {}
    reporting_cfg = config.get("reporting") or {}

    web_base_url = github_cfg.get("web_base_url", "https://github.com")
    api_base_url = github_cfg.get("api_base_url", "https://api.github.com")
    client_id = github_cfg.get("client_id", "")
    scope = github_cfg.get("scope", "")
    timeout = int(github_cfg.get("request_timeout_seconds", 20))
    max_retries = int(github_cfg.get("max_retries", 3))
    use_keyring = str(github_cfg.get("token_storage", "keyring")).lower() == "keyring"

    # 1. Interactive GitHub URL input & validation
    try:
        target = prompt_for_github_url(web_base_url=web_base_url, initial_url=url)
    except InvalidGitHubURLError as exc:
        print(f"Error: {exc}")
        return 1

    target_label = {
        "all": "All Authorized Repositories",
        "org": "Organization / Owner",
        "repo": "Repository",
    }[target.target_type]
    print(f"\nTarget accepted: {target.display_name} ({target_label})")

    # 2. Browser-based GitHub App OAuth Device Flow authentication
    auth = GitHubDeviceAuth(
        client_id=client_id,
        web_base_url=web_base_url,
        scope=scope,
        timeout_seconds=timeout,
        token_store=SecureTokenStore(enabled=use_keyring),
    )

    try:
        token = auth.authenticate(force_login=force_login)
    except AuthenticationError as exc:
        print(f"\nAuthentication failed: {exc}")
        return 1

    def _refresh_token() -> str:
        if token.can_refresh():
            refreshed = auth.refresh_access_token(token.refresh_token or "")
            return refreshed.access_token
        relogged = auth.authenticate(force_login=True)
        return relogged.access_token

    client = GitHubAPIClient(
        access_token=token.access_token,
        api_base_url=api_base_url,
        timeout_seconds=timeout,
        max_retries=max_retries,
        token_refresh_callback=_refresh_token,
    )

    # 3. Repository discovery
    print("\nDiscovering authorized repositories...")
    try:
        discovery = discover_repositories(
            client=client,
            target=target,
            exclude_archived=bool(discovery_cfg.get("exclude_archived", True)),
            exclude_forks=bool(discovery_cfg.get("exclude_forks", True)),
            include_private=bool(discovery_cfg.get("include_private", True)),
        )
    except GitHubAPIError as exc:
        print(f"Error during repository discovery: {exc}")
        return 1

    print(f"Authenticated GitHub user : {discovery.authenticated_user}")
    print(f"Total repositories found  : {discovery.total_found}")
    print(f"Repositories to inspect   : {len(discovery.repositories)}")
    if discovery.skipped_archived:
        print(f"Skipped archived repos    : {discovery.skipped_archived}")
    if discovery.skipped_forks:
        print(f"Skipped forked repos      : {discovery.skipped_forks}")
    for err in discovery.inaccessible_errors:
        print(f"  [Access Warning] {err}")

    if not discovery.repositories:
        print("\nNo accessible repositories to scan.")
        return 0

    # 4. Python-only repository scanning
    ignore_dirs = list(scanner_cfg.get("ignore_dirs") or [])
    max_py_files = int(scanner_cfg.get("max_python_files_per_repo", 200))

    all_records: list[PackageRecord] = []
    repo_rows: list[RepoScanReportRow] = []
    scan_errors: list[str] = list(discovery.inaccessible_errors)
    python_primary_count = 0
    python_mixed_count = 0
    non_python_count = 0

    total = len(discovery.repositories)
    print(f"\nScanning {total} repository(ies) for Python packages...")

    for idx, repo in enumerate(discovery.repositories, start=1):
        print(f"  [{idx}/{total}] Inspecting {repo.full_name}...", end=" ", flush=True)
        classification, records, error = _scan_single_repository(
            client=client,
            repo=repo,
            ignore_dirs=ignore_dirs,
            max_python_files=max_py_files,
        )

        if error:
            print(f"ERROR ({error})")
            scan_errors.append(f"{repo.full_name}: {error}")
            repo_rows.append(
                RepoScanReportRow(
                    repository=repo.full_name,
                    classification="Error",
                    python_percentage=0.0,
                    private=repo.private,
                    default_branch=repo.default_branch,
                    declared_count=0,
                    inferred_count=0,
                    status=f"Error: {error}",
                )
            )
            continue

        if not classification.is_python:
            non_python_count += 1
            print("Excluded (Non-Python)")
            repo_rows.append(
                RepoScanReportRow(
                    repository=repo.full_name,
                    classification="Non-Python",
                    python_percentage=classification.python_percentage,
                    private=repo.private,
                    default_branch=repo.default_branch,
                    declared_count=0,
                    inferred_count=0,
                    status="Excluded (Non-Python)",
                )
            )
            continue

        if classification.classification == "Python Primary":
            python_primary_count += 1
        else:
            python_mixed_count += 1

        declared_count = sum(1 for r in records if r.source_type == "declared")
        inferred_count = sum(1 for r in records if r.source_type == "inferred")
        print(
            f"{classification.classification} "
            f"(declared: {declared_count}, inferred: {inferred_count})"
        )
        all_records.extend(records)
        repo_rows.append(
            RepoScanReportRow(
                repository=repo.full_name,
                classification=classification.classification,
                python_percentage=classification.python_percentage,
                private=repo.private,
                default_branch=repo.default_branch,
                declared_count=declared_count,
                inferred_count=inferred_count,
                status="OK",
            )
        )

    # 5. Normalize packages and analyze version conflicts
    normalize_records(all_records)
    summaries = analyze_packages(all_records)
    conflicts_count = sum(1 for s in summaries if s.has_version_conflict)

    # 6. Generate Excel and CSV reports
    output_dir = Path(reporting_cfg.get("output_dir", "output"))
    excel_path = output_dir / reporting_cfg.get("excel_filename", "python_package_inventory.xlsx")
    csv_path = output_dir / reporting_cfg.get("csv_filename", "python_package_inventory.csv")

    metadata = ScanMetadata(
        target_url=target.original_url,
        authenticated_user=discovery.authenticated_user,
        total_discovered_repos=discovery.total_found,
        python_primary_repos=python_primary_count,
        python_mixed_repos=python_mixed_count,
        non_python_repos=non_python_count,
        skipped_archived=discovery.skipped_archived,
        skipped_forks=discovery.skipped_forks,
        scan_errors_count=len(scan_errors),
    )

    write_csv_report(all_records, csv_path)
    write_excel_report(metadata, repo_rows, all_records, summaries, excel_path)

    print("\n=== Scan Summary ===")
    print(f"Python Primary repositories : {python_primary_count}")
    print(f"Python Mixed repositories   : {python_mixed_count}")
    print(f"Non-Python excluded         : {non_python_count}")
    print(f"Total package references    : {len(all_records)}")
    print(f"Unique normalized packages  : {len(summaries)}")
    print(f"Packages with conflicts     : {conflicts_count}")
    print(f"Scanning / access errors    : {len(scan_errors)}")
    print(f"\nExcel report saved to : {excel_path.resolve()}")
    print(f"CSV report saved to   : {csv_path.resolve()}")
    return 0


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Interactive GitHub Python Package Inventory with Browser Device Flow Auth."
    )
    parser.add_argument(
        "--url",
        help="Optional GitHub organization or repository URL (prompts interactively if omitted).",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="Path to config.yaml (default: config/config.yaml).",
    )
    parser.add_argument(
        "--force-login",
        action="store_true",
        help="Ignore cached keyring token and force a new browser Device Flow login.",
    )
    return parser.parse_args(argv)


def main() -> None:
    args = parse_args()
    sys.exit(run_inventory(config_path=args.config, url=args.url, force_login=args.force_login))


if __name__ == "__main__":
    main()
