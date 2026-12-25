"""Generate a multi-sheet Excel (.xlsx) Python Package Inventory report."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Sequence

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from dependency_analyzer.version_analyzer import PackageSummary
from repository_scanner.dependency_scanner import PackageRecord

_HEADER_FILL = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
_HEADER_FONT = Font(color="FFFFFF", bold=True)
_CONFLICT_FILL = PatternFill(start_color="FCE4D6", end_color="FCE4D6", fill_type="solid")


@dataclass
class RepoScanReportRow:
    """Per-repository summary row for the Excel report."""

    repository: str
    classification: str
    python_percentage: float
    private: bool
    default_branch: str
    declared_count: int
    inferred_count: int
    status: str = "OK"


@dataclass
class ScanMetadata:
    """High-level scan metadata written to the Summary sheet."""

    target_url: str
    authenticated_user: str
    total_discovered_repos: int
    python_primary_repos: int
    python_mixed_repos: int
    non_python_repos: int
    skipped_archived: int
    skipped_forks: int
    scan_errors_count: int


def _style_header_row(ws) -> None:
    for cell in ws[1]:
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="left", vertical="center")
    ws.freeze_panes = "A2"


def _autofit_columns(ws, max_width: int = 55) -> None:
    for col_idx, column_cells in enumerate(ws.columns, start=1):
        max_len = 0
        for cell in column_cells:
            val = "" if cell.value is None else str(cell.value)
            max_len = max(max_len, len(val))
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 3, max_width)


def write_excel_report(
    metadata: ScanMetadata,
    repo_rows: Sequence[RepoScanReportRow],
    records: Iterable[PackageRecord],
    summaries: Sequence[PackageSummary],
    output_path: Path | str,
) -> Path:
    """Write Summary, Repositories, Package Inventory, Consolidated, and Conflicts sheets."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    conflicts = [s for s in summaries if s.has_version_conflict]

    # Sheet 1: Summary
    ws_summary = wb.active
    ws_summary.title = "Summary"
    ws_summary.append(["Metric", "Value"])
    _style_header_row(ws_summary)
    summary_items = [
        ("Target GitHub URL", metadata.target_url),
        ("Authenticated GitHub User", metadata.authenticated_user),
        ("Generated At (UTC)", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")),
        ("Total Discovered Repositories", metadata.total_discovered_repos),
        ("Python Primary Repositories", metadata.python_primary_repos),
        ("Python Mixed Repositories", metadata.python_mixed_repos),
        ("Non-Python Repositories (Excluded)", metadata.non_python_repos),
        ("Skipped Archived Repositories", metadata.skipped_archived),
        ("Skipped Forked Repositories", metadata.skipped_forks),
        ("Unique Normalized Packages", len(summaries)),
        ("Packages with Version Conflicts", len(conflicts)),
        ("Scanning / Access Errors", metadata.scan_errors_count),
    ]
    for metric, value in summary_items:
        ws_summary.append([metric, value])
    _autofit_columns(ws_summary)

    # Sheet 2: Repositories
    ws_repos = wb.create_sheet("Repositories")
    ws_repos.append(
        [
            "Repository",
            "Classification",
            "Python %",
            "Private",
            "Default Branch",
            "Declared Packages",
            "Inferred Imports",
            "Status",
        ]
    )
    _style_header_row(ws_repos)
    for row in repo_rows:
        ws_repos.append(
            [
                row.repository,
                row.classification,
                row.python_percentage,
                "Yes" if row.private else "No",
                row.default_branch,
                row.declared_count,
                row.inferred_count,
                row.status,
            ]
        )
    _autofit_columns(ws_repos)

    # Sheet 3: Package Inventory (Detailed)
    ws_inv = wb.create_sheet("Package Inventory")
    ws_inv.append(
        [
            "Repository",
            "Package Name",
            "Normalized Name",
            "Version Spec",
            "Source Type",
            "Source File",
        ]
    )
    _style_header_row(ws_inv)
    for rec in sorted(
        records,
        key=lambda r: (
            r.repository.lower(),
            r.source_type,
            (r.normalized_name or r.package_name).lower(),
        ),
    ):
        ws_inv.append(
            [
                rec.repository,
                rec.package_name,
                rec.normalized_name or rec.package_name.lower(),
                rec.version_spec,
                rec.source_type,
                rec.source_file,
            ]
        )
    _autofit_columns(ws_inv)

    # Sheet 4: Consolidated Packages
    ws_cons = wb.create_sheet("Consolidated Packages")
    ws_cons.append(
        [
            "Normalized Package",
            "Repository Count",
            "Declared Repositories",
            "Inferred Repositories",
            "Version Specs",
            "Version Conflict",
            "Conflict Details",
        ]
    )
    _style_header_row(ws_cons)
    for item in summaries:
        ws_cons.append(
            [
                item.normalized_name,
                item.repo_count,
                ", ".join(item.declared_repos),
                ", ".join(item.inferred_repos),
                ", ".join(item.version_specs),
                "Yes" if item.has_version_conflict else "No",
                item.conflict_details,
            ]
        )
        if item.has_version_conflict:
            for cell in ws_cons[ws_cons.max_row]:
                cell.fill = _CONFLICT_FILL
    _autofit_columns(ws_cons)

    # Sheet 5: Version Conflicts
    ws_conf = wb.create_sheet("Version Conflicts")
    ws_conf.append(
        [
            "Normalized Package",
            "Repository Count",
            "Version Specs",
            "Repositories",
            "Conflict Details",
        ]
    )
    _style_header_row(ws_conf)
    for item in conflicts:
        ws_conf.append(
            [
                item.normalized_name,
                item.repo_count,
                ", ".join(item.version_specs),
                ", ".join(item.repositories),
                item.conflict_details,
            ]
        )
    _autofit_columns(ws_conf)

    wb.save(path)
    return path
