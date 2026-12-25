"""Unit tests for CSV and Excel inventory report generation."""

import csv
from openpyxl import load_workbook

from dependency_analyzer.package_normalizer import normalize_records
from dependency_analyzer.version_analyzer import analyze_packages
from reporting.csv_report import write_csv_report
from reporting.excel_report import RepoScanReportRow, ScanMetadata, write_excel_report
from repository_scanner.dependency_scanner import PackageRecord


def test_csv_and_excel_reports(tmp_path):
    records = [
        PackageRecord("acme/repo-a", "requests", "==2.28.0", "declared", "requirements.txt"),
        PackageRecord("acme/repo-b", "requests", "==2.31.0", "declared", "pyproject.toml"),
        PackageRecord("acme/repo-a", "yaml", "", "inferred", "app.py"),
    ]
    normalize_records(records)
    summaries = analyze_packages(records)

    csv_path = write_csv_report(records, tmp_path / "inventory.csv")
    with csv_path.open("r", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 3
    assert {r["source_type"] for r in rows} == {"declared", "inferred"}
    assert any(r["normalized_name"] == "pyyaml" and r["source_type"] == "inferred" for r in rows)

    metadata = ScanMetadata(
        target_url="https://github.com/acme",
        authenticated_user="alice",
        total_discovered_repos=3,
        python_primary_repos=2,
        python_mixed_repos=0,
        non_python_repos=1,
        skipped_archived=0,
        skipped_forks=0,
        scan_errors_count=0,
    )
    repo_rows = [
        RepoScanReportRow("acme/repo-a", "Python Primary", 100.0, True, "main", 1, 1, "OK"),
        RepoScanReportRow("acme/repo-b", "Python Primary", 95.0, False, "main", 1, 0, "OK"),
    ]
    excel_path = write_excel_report(metadata, repo_rows, records, summaries, tmp_path / "inventory.xlsx")

    wb = load_workbook(excel_path)
    assert wb.sheetnames == [
        "Summary",
        "Repositories",
        "Package Inventory",
        "Consolidated Packages",
        "Version Conflicts",
    ]
    # Version Conflicts sheet should have header + 1 conflicting package (requests)
    ws_conf = wb["Version Conflicts"]
    assert ws_conf.max_row == 2
    assert ws_conf.cell(row=2, column=1).value == "requests"
