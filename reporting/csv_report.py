"""Generate CSV report of all discovered Python packages (declared and inferred)."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Iterable

from repository_scanner.dependency_scanner import PackageRecord

CSV_HEADERS = [
    "repository",
    "package_name",
    "normalized_name",
    "version_spec",
    "source_type",
    "source_file",
]


def write_csv_report(records: Iterable[PackageRecord], output_path: Path | str) -> Path:
    """Write detailed package records to a UTF-8 CSV file."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    sorted_records = sorted(
        records,
        key=lambda r: (
            r.repository.lower(),
            r.source_type,
            (r.normalized_name or r.package_name).lower(),
            r.source_file.lower(),
        ),
    )

    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(CSV_HEADERS)
        for rec in sorted_records:
            writer.writerow(
                [
                    rec.repository,
                    rec.package_name,
                    rec.normalized_name or rec.package_name.lower(),
                    rec.version_spec,
                    rec.source_type,
                    rec.source_file,
                ]
            )

    return path
