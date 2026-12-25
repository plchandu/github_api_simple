"""Unit tests for package normalization and version conflict analysis."""

from dependency_analyzer.package_normalizer import normalize_package_name, normalize_records
from dependency_analyzer.version_analyzer import analyze_packages
from repository_scanner.dependency_scanner import PackageRecord


def test_normalize_package_name():
    assert normalize_package_name("PyYAML", "declared") == "pyyaml"
    assert normalize_package_name("yaml", "inferred") == "pyyaml"
    assert normalize_package_name("PIL", "inferred") == "pillow"
    assert normalize_package_name("scikit_learn", "declared") == "scikit-learn"


def test_version_conflict_detection():
    records = [
        PackageRecord("acme/repo-a", "requests", "==2.28.0", "declared", "requirements.txt"),
        PackageRecord("acme/repo-b", "Requests", "==2.31.0", "declared", "pyproject.toml"),
        PackageRecord("acme/repo-c", "yaml", "", "inferred", "app.py"),
        PackageRecord("acme/repo-a", "PyYAML", "==6.0.1", "declared", "requirements.txt"),
        PackageRecord("acme/repo-b", "pyyaml", "==6.0.1", "declared", "requirements.txt"),
    ]
    normalize_records(records)
    summaries = {s.normalized_name: s for s in analyze_packages(records)}

    req_summary = summaries["requests"]
    assert req_summary.has_version_conflict is True
    assert req_summary.repo_count == 2
    assert "Conflicting pinned versions" in req_summary.conflict_details

    yaml_summary = summaries["pyyaml"]
    assert yaml_summary.has_version_conflict is False
    assert yaml_summary.declared_repos == ["acme/repo-a", "acme/repo-b"]
    assert yaml_summary.inferred_repos == ["acme/repo-c"]
