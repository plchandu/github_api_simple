"""Standardize Python package names (PEP 503 + common import-to-PyPI mappings)."""

from __future__ import annotations

import re
from typing import Iterable

from repository_scanner.dependency_scanner import PackageRecord

_PEP503_RE = re.compile(r"[-_.]+")

# Common top-level Python import names that differ from their PyPI package names
IMPORT_TO_PYPI: dict[str, str] = {
    "bs4": "beautifulsoup4",
    "cv2": "opencv-python",
    "dateutil": "python-dateutil",
    "dotenv": "python-dotenv",
    "fitz": "pymupdf",
    "git": "gitpython",
    "googleapiclient": "google-api-python-client",
    "jwt": "pyjwt",
    "openssl": "pyopenssl",
    "pil": "pillow",
    "pkg_resources": "setuptools",
    "psycopg2": "psycopg2",
    "serial": "pyserial",
    "sklearn": "scikit-learn",
    "yaml": "pyyaml",
    "crypto": "pycryptodome",
    "docx": "python-docx",
    "pptx": "python-pptx",
    "attr": "attrs",
    "magic": "python-magic",
}


def normalize_package_name(name: str, source_type: str = "declared") -> str:
    """Return a PEP 503 normalized package name, mapping common import aliases."""
    raw = (name or "").strip().lower()
    if not raw:
        return ""
    if source_type == "inferred" and raw in IMPORT_TO_PYPI:
        raw = IMPORT_TO_PYPI[raw]
    elif raw in IMPORT_TO_PYPI and "_" not in raw and "-" not in raw:
        # Also map known import aliases if passed directly
        raw = IMPORT_TO_PYPI[raw]
    return _PEP503_RE.sub("-", raw)


def normalize_records(records: Iterable[PackageRecord]) -> list[PackageRecord]:
    """Populate normalized_name on each PackageRecord without altering source_type."""
    normalized: list[PackageRecord] = []
    for rec in records:
        rec.normalized_name = normalize_package_name(rec.package_name, rec.source_type)
        normalized.append(rec)
    return normalized
