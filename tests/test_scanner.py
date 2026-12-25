"""Unit tests for language detection, declared dependency parsing, and import scanning."""

from unittest.mock import MagicMock

from repository_scanner.dependency_scanner import (
    parse_pipfile,
    parse_pyproject_toml,
    parse_requirements_txt,
    parse_setup_cfg,
    parse_setup_py,
)
from repository_scanner.import_scanner import extract_imports_from_source, scan_source_imports
from repository_scanner.language_detector import classify_repository


def test_classify_python_primary():
    res = classify_repository(
        languages={"Python": 9000, "Shell": 1000},
        file_paths=["src/app.py", "requirements.txt"],
    )
    assert res.is_python is True
    assert res.classification == "Python Primary"
    assert res.python_percentage == 90.0


def test_classify_python_mixed():
    res = classify_repository(
        languages={"Java": 8000, "Python": 2000},
        file_paths=["src/Main.java", "scripts/etl.py"],
    )
    assert res.is_python is True
    assert res.classification == "Python Mixed"
    assert res.python_percentage == 20.0


def test_exclude_non_python_repos():
    for langs, files in [
        ({"Java": 10000}, ["src/Main.java", "pom.xml"]),
        ({"Scala": 8000}, ["build.sbt", "src/App.scala"]),
        ({"JavaScript": 5000}, ["package.json", "index.js"]),
        ({"PLpgSQL": 3000}, ["schema.sql"]),
    ]:
        res = classify_repository(languages=langs, file_paths=files)
        assert res.is_python is False
        assert res.classification == "Non-Python"


def test_parse_requirements_txt():
    content = """
    # comment
    requests>=2.31.0
    PyYAML==6.0.1 # inline comment
    uvicorn[standard]>=0.20; python_version >= "3.11"
    -r other.txt
    """
    parsed = parse_requirements_txt(content)
    assert ("requests", ">=2.31.0") in parsed
    assert ("PyYAML", "==6.0.1") in parsed
    assert ("uvicorn", ">=0.20") in parsed
    assert len(parsed) == 3


def test_parse_pyproject_toml_pep621_and_poetry():
    content = """
    [project]
    name = "demo"
    dependencies = ["httpx>=0.27.0", "pydantic==2.6.0"]

    [tool.poetry.dependencies]
    python = "^3.11"
    fastapi = "^0.110.0"
    """
    parsed = parse_pyproject_toml(content)
    assert ("httpx", ">=0.27.0") in parsed
    assert ("pydantic", "==2.6.0") in parsed
    assert ("fastapi", "^0.110.0") in parsed
    assert all(name != "python" for name, _ in parsed)


def test_parse_setup_cfg_and_setup_py_and_pipfile():
    cfg = "[options]\ninstall_requires =\n    flask>=3.0\n    click==8.1.7\n"
    assert parse_setup_cfg(cfg) == [("flask", ">=3.0"), ("click", "==8.1.7")]

    setup_py = 'from setuptools import setup\nsetup(name="x", install_requires=["boto3>=1.34"])\n'
    assert parse_setup_py(setup_py) == [("boto3", ">=1.34")]

    pipfile = '[packages]\nrequests = ">=2.31"\npandas = "*"\n'
    assert parse_pipfile(pipfile) == [("requests", ">=2.31"), ("pandas", "")]


def test_import_scanner_excludes_stdlib_and_local():
    source = """
import os
import json
import yaml
from PIL import Image
from .local_helper import run
import mypkg.utils
"""
    mods = extract_imports_from_source(source)
    assert "yaml" in mods
    assert "PIL" in mods
    assert "os" in mods
    assert "local_helper" not in mods

    client = MagicMock()
    client.get_file_content.return_value = source
    records = scan_source_imports(
        client=client,
        owner="acme",
        repo_name="demo",
        default_branch="main",
        file_paths=["mypkg/__init__.py", "mypkg/app.py"],
    )
    inferred_names = {r.package_name for r in records}
    assert inferred_names == {"yaml", "PIL"}
    assert all(r.source_type == "inferred" for r in records)
