"""Classify repositories as Python Primary, Python Mixed, or Non-Python."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Iterable

PYTHON_DEPENDENCY_FILES = {
    "requirements.txt",
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "pipfile",
    "poetry.lock",
    "environment.yml",
    "environment.yaml",
}


def is_python_dependency_file(path: str) -> bool:
    """Return True if the file path looks like a Python dependency config file."""
    name = PurePosixPath(path).name.lower()
    if name in PYTHON_DEPENDENCY_FILES:
        return True
    if name.startswith("requirements") and name.endswith(".txt"):
        return True
    return False


@dataclass
class LanguageClassification:
    """Language classification result for a single repository."""

    is_python: bool
    classification: str  # "Python Primary" | "Python Mixed" | "Non-Python"
    python_percentage: float
    languages: dict[str, int] = field(default_factory=dict)
    has_python_files: bool = False
    has_python_dependency_files: bool = False


def classify_repository(
    languages: dict[str, int],
    file_paths: Iterable[str],
    ignore_dirs: Iterable[str] = (".git", ".venv", "venv", "node_modules", "__pycache__"),
) -> LanguageClassification:
    """Classify a repository using GitHub Languages API data and repository file paths."""
    ignored = {d.strip("/").lower() for d in ignore_dirs}

    has_py_files = False
    has_dep_files = False

    for raw_path in file_paths:
        parts = PurePosixPath(raw_path).parts
        if any(part.lower() in ignored for part in parts[:-1]):
            continue
        if raw_path.lower().endswith(".py"):
            has_py_files = True
        if is_python_dependency_file(raw_path):
            has_dep_files = True
        if has_py_files and has_dep_files:
            break

    total_bytes = sum(max(0, int(v)) for v in languages.values())
    python_bytes = max(0, int(languages.get("Python", 0)))
    python_pct = round((python_bytes / total_bytes) * 100.0, 2) if total_bytes > 0 else 0.0

    if python_bytes > 0:
        top_language = max(languages.items(), key=lambda kv: kv[1])[0]
        classification = (
            "Python Primary" if (top_language == "Python" or python_pct >= 50.0) else "Python Mixed"
        )
        return LanguageClassification(
            is_python=True,
            classification=classification,
            python_percentage=python_pct,
            languages=dict(languages),
            has_python_files=has_py_files,
            has_python_dependency_files=has_dep_files,
        )

    if has_py_files or has_dep_files:
        classification = "Python Primary" if total_bytes == 0 else "Python Mixed"
        return LanguageClassification(
            is_python=True,
            classification=classification,
            python_percentage=python_pct,
            languages=dict(languages),
            has_python_files=has_py_files,
            has_python_dependency_files=has_dep_files,
        )

    return LanguageClassification(
        is_python=False,
        classification="Non-Python",
        python_percentage=0.0,
        languages=dict(languages),
        has_python_files=False,
        has_python_dependency_files=False,
    )
