"""Infer third-party Python package imports from .py source files using AST."""

from __future__ import annotations

import ast
import logging
from pathlib import PurePosixPath
import sys
from typing import Iterable

from github_client.github_api_client import GitHubAPIClient, GitHubAPIError
from repository_scanner.dependency_scanner import PackageRecord

logger = logging.getLogger(__name__)

_STDLIB_MODULES = set(sys.stdlib_module_names) | {"__future__", "builtins"}


def extract_imports_from_source(source_code: str) -> set[str]:
    """Return top-level non-relative imported module names from Python source code."""
    modules: set[str] = set()
    try:
        tree = ast.parse(source_code)
    except SyntaxError:
        return modules

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                if top:
                    modules.add(top)
        elif isinstance(node, ast.ImportFrom):
            # Ignore relative imports (e.g., from .utils import helper)
            if node.level and node.level > 0:
                continue
            if node.module:
                top = node.module.split(".", 1)[0]
                if top:
                    modules.add(top)
    return modules


def detect_local_modules(file_paths: Iterable[str]) -> set[str]:
    """Identify local top-level Python packages and modules in the repository."""
    local: set[str] = set()
    for path in file_paths:
        p = PurePosixPath(path)
        if not path.endswith(".py"):
            continue
        parts = p.parts
        if len(parts) == 1:
            local.add(p.stem)
        elif len(parts) >= 2:
            # Top-level directory or src/<pkg> layout
            local.add(parts[0])
            if parts[0] == "src" and len(parts) >= 2:
                local.add(PurePosixPath(parts[1]).stem)
    return local


def scan_source_imports(
    client: GitHubAPIClient,
    owner: str,
    repo_name: str,
    default_branch: str,
    file_paths: Iterable[str],
    max_python_files: int = 200,
    ignore_dirs: Iterable[str] = (".git", ".venv", "venv", "node_modules", "__pycache__"),
) -> list[PackageRecord]:
    """Scan Python source files and return inferred third-party PackageRecord entries."""
    paths_list = list(file_paths)
    ignored = {d.strip("/").lower() for d in ignore_dirs}
    local_modules = detect_local_modules(paths_list)
    repo_full = f"{owner}/{repo_name}"

    py_files = [
        path
        for path in paths_list
        if path.lower().endswith(".py")
        and not any(part.lower() in ignored for part in PurePosixPath(path).parts[:-1])
    ]

    if len(py_files) > max_python_files:
        logger.info(
            "%s has %d Python files; scanning first %d files.",
            repo_full,
            len(py_files),
            max_python_files,
        )
        py_files = py_files[:max_python_files]

    records: list[PackageRecord] = []
    seen_per_file: set[tuple[str, str]] = set()

    for path in py_files:
        try:
            content = client.get_file_content(owner, repo_name, path, ref=default_branch)
        except GitHubAPIError as exc:
            logger.warning("Could not read %s:%s (%s)", repo_full, path, exc)
            continue

        if not content:
            continue

        for mod in sorted(extract_imports_from_source(content)):
            if mod in _STDLIB_MODULES or mod in local_modules:
                continue
            key = (path, mod)
            if key in seen_per_file:
                continue
            seen_per_file.add(key)
            records.append(
                PackageRecord(
                    repository=repo_full,
                    package_name=mod,
                    version_spec="",
                    source_type="inferred",
                    source_file=path,
                )
            )

    return records
