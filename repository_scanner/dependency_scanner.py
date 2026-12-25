"""Extract declared Python dependencies from standard dependency files."""

from __future__ import annotations

import ast
import configparser
from dataclasses import dataclass
import logging
from pathlib import PurePosixPath
import re
import tomllib
from typing import Iterable, Optional

from github_client.github_api_client import GitHubAPIClient, GitHubAPIError
from repository_scanner.language_detector import is_python_dependency_file

logger = logging.getLogger(__name__)

_REQ_RE = re.compile(
    r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]+\])?\s*(.*)$"
)
_SUPPORTED_PARSERS = {
    "requirements.txt",
    "pyproject.toml",
    "setup.cfg",
    "setup.py",
    "pipfile",
}


@dataclass
class PackageRecord:
    """A single package reference found in a repository (declared or inferred)."""

    repository: str
    package_name: str
    version_spec: str
    source_type: str  # "declared" | "inferred"
    source_file: str
    normalized_name: str = ""


def parse_requirement_line(line: str) -> Optional[tuple[str, str]]:
    """Parse a PEP 508 / requirements.txt line into (package_name, version_spec)."""
    # Strip inline comments and environment markers
    cleaned = line.split("#", 1)[0].strip()
    if not cleaned or cleaned.startswith(("-", "--", "git+", "http://", "https://", "file:", ".")):
        return None
    cleaned = cleaned.split(";", 1)[0].strip()
    if " @ " in cleaned:
        pkg_part = cleaned.split(" @ ", 1)[0].strip()
        cleaned = pkg_part

    match = _REQ_RE.match(cleaned)
    if not match:
        return None

    name = match.group(1).strip()
    spec = match.group(2).strip().rstrip(",")
    return name, spec


def parse_requirements_txt(content: str) -> list[tuple[str, str]]:
    """Parse requirements*.txt content."""
    results: list[tuple[str, str]] = []
    for line in content.splitlines():
        parsed = parse_requirement_line(line)
        if parsed:
            results.append(parsed)
    return results


def parse_pyproject_toml(content: str) -> list[tuple[str, str]]:
    """Parse PEP 621 and Poetry dependencies from pyproject.toml."""
    results: list[tuple[str, str]] = []
    try:
        data = tomllib.loads(content)
    except tomllib.TOMLDecodeError as exc:
        logger.debug("Invalid pyproject.toml: %s", exc)
        return results

    # PEP 621: [project].dependencies and [project.optional-dependencies]
    project = data.get("project") or {}
    for raw in project.get("dependencies") or []:
        parsed = parse_requirement_line(str(raw))
        if parsed:
            results.append(parsed)

    opt_deps = project.get("optional-dependencies") or {}
    if isinstance(opt_deps, dict):
        for group_deps in opt_deps.values():
            for raw in group_deps or []:
                parsed = parse_requirement_line(str(raw))
                if parsed:
                    results.append(parsed)

    # Poetry: [tool.poetry.dependencies] and [tool.poetry.group.*.dependencies]
    poetry = (data.get("tool") or {}).get("poetry") or {}
    _extract_poetry_table(poetry.get("dependencies"), results)
    _extract_poetry_table(poetry.get("dev-dependencies"), results)
    for group in (poetry.get("group") or {}).values():
        if isinstance(group, dict):
            _extract_poetry_table(group.get("dependencies"), results)

    return results


def _extract_poetry_table(table: object, out: list[tuple[str, str]]) -> None:
    if not isinstance(table, dict):
        return
    for pkg, spec_val in table.items():
        if pkg.lower() == "python":
            continue
        if isinstance(spec_val, str):
            out.append((pkg, spec_val.strip()))
        elif isinstance(spec_val, dict):
            version = str(spec_val.get("version", "")).strip()
            out.append((pkg, version))


def parse_setup_cfg(content: str) -> list[tuple[str, str]]:
    """Parse [options] install_requires from setup.cfg."""
    parser = configparser.ConfigParser()
    try:
        parser.read_string(content)
    except configparser.Error as exc:
        logger.debug("Invalid setup.cfg: %s", exc)
        return []

    results: list[tuple[str, str]] = []
    if parser.has_option("options", "install_requires"):
        raw = parser.get("options", "install_requires")
        for line in raw.splitlines():
            parsed = parse_requirement_line(line)
            if parsed:
                results.append(parsed)
    return results


def parse_setup_py(content: str) -> list[tuple[str, str]]:
    """Safely extract literal install_requires list entries from setup.py via AST."""
    results: list[tuple[str, str]] = []
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return results

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg == "install_requires" and isinstance(kw.value, (ast.List, ast.Tuple)):
                    for elt in kw.value.elts:
                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                            parsed = parse_requirement_line(elt.value)
                            if parsed:
                                results.append(parsed)
    return results


def parse_pipfile(content: str) -> list[tuple[str, str]]:
    """Parse [packages] and [dev-packages] from a Pipfile."""
    results: list[tuple[str, str]] = []
    try:
        data = tomllib.loads(content)
    except tomllib.TOMLDecodeError:
        return results

    for section in ("packages", "dev-packages"):
        table = data.get(section)
        if not isinstance(table, dict):
            continue
        for pkg, val in table.items():
            if isinstance(val, str):
                spec = "" if val.strip() == "*" else val.strip()
                results.append((pkg, spec))
            elif isinstance(val, dict):
                ver = str(val.get("version", "")).strip()
                results.append((pkg, "" if ver == "*" else ver))
    return results


def scan_declared_dependencies(
    client: GitHubAPIClient,
    owner: str,
    repo_name: str,
    default_branch: str,
    file_paths: Iterable[str],
    ignore_dirs: Iterable[str] = (".git", ".venv", "venv", "node_modules", "__pycache__"),
) -> list[PackageRecord]:
    """Fetch and parse declared Python dependency files from a repository."""
    ignored = {d.strip("/").lower() for d in ignore_dirs}
    repo_full = f"{owner}/{repo_name}"
    records: list[PackageRecord] = []

    for path in file_paths:
        parts = PurePosixPath(path).parts
        if any(part.lower() in ignored for part in parts[:-1]):
            continue
        if not is_python_dependency_file(path):
            continue

        filename = PurePosixPath(path).name.lower()
        is_req_file = filename.startswith("requirements") and filename.endswith(".txt")
        if not is_req_file and filename not in _SUPPORTED_PARSERS:
            continue

        try:
            content = client.get_file_content(owner, repo_name, path, ref=default_branch)
        except GitHubAPIError as exc:
            logger.warning("Could not read %s:%s (%s)", repo_full, path, exc)
            continue

        if not content:
            continue

        if is_req_file:
            parsed_items = parse_requirements_txt(content)
        elif filename == "pyproject.toml":
            parsed_items = parse_pyproject_toml(content)
        elif filename == "setup.cfg":
            parsed_items = parse_setup_cfg(content)
        elif filename == "setup.py":
            parsed_items = parse_setup_py(content)
        elif filename == "pipfile":
            parsed_items = parse_pipfile(content)
        else:
            parsed_items = []

        for pkg_name, version_spec in parsed_items:
            records.append(
                PackageRecord(
                    repository=repo_full,
                    package_name=pkg_name,
                    version_spec=version_spec,
                    source_type="declared",
                    source_file=path,
                )
            )

    return records
