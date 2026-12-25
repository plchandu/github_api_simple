"""Consolidate package usage across repositories and detect version conflicts."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

from repository_scanner.dependency_scanner import PackageRecord


@dataclass
class PackageSummary:
    """Consolidated inventory summary for a normalized Python package."""

    normalized_name: str
    repositories: list[str] = field(default_factory=list)
    declared_repos: list[str] = field(default_factory=list)
    inferred_repos: list[str] = field(default_factory=list)
    version_specs: list[str] = field(default_factory=list)
    repo_version_map: dict[str, list[str]] = field(default_factory=dict)
    has_version_conflict: bool = False
    conflict_details: str = ""

    @property
    def repo_count(self) -> int:
        return len(self.repositories)


def _detect_conflict(repo_specs: dict[str, set[str]]) -> tuple[bool, str]:
    """Check whether declared version specifiers across repositories conflict."""
    # Collect distinct non-empty version specs paired with repositories
    spec_to_repos: dict[str, list[str]] = defaultdict(list)
    for repo, specs in sorted(repo_specs.items()):
        for spec in sorted(specs):
            if spec:
                spec_to_repos[spec].append(repo)

    unique_specs = sorted(spec_to_repos.keys())
    if len(unique_specs) <= 1:
        return False, ""

    # Check pinned exact versions first (e.g., ==1.0.0 vs ==2.0.0)
    pinned_versions: dict[str, list[str]] = {}
    parsed_sets: list[tuple[str, SpecifierSet]] = []

    for spec in unique_specs:
        try:
            sset = SpecifierSet(spec)
            parsed_sets.append((spec, sset))
            for s in sset:
                if s.operator in ("==", "==="):
                    pinned_versions[s.version] = spec_to_repos[spec]
        except InvalidSpecifier:
            # Non-PEP440 specifier (e.g., Poetry ^1.2.3) still counts as divergent
            pass

    if len(pinned_versions) > 1:
        details = "; ".join(f"{s} ({', '.join(spec_to_repos[s])})" for s in unique_specs)
        return True, f"Conflicting pinned versions: {details}"

    # If one repo pins a version and another repo's specifier excludes that version
    for ver_str in pinned_versions:
        try:
            ver = Version(ver_str)
        except InvalidVersion:
            continue
        for spec, sset in parsed_sets:
            if not sset.contains(ver, prereleases=True):
                details = "; ".join(f"{s} ({', '.join(spec_to_repos[s])})" for s in unique_specs)
                return True, f"Incompatible version constraints: {details}"

    # Otherwise, multiple distinct version specs across repos represent version drift
    details = "; ".join(f"{s} ({', '.join(spec_to_repos[s])})" for s in unique_specs)
    return True, f"Divergent version specs across repositories: {details}"


def analyze_packages(records: Iterable[PackageRecord]) -> list[PackageSummary]:
    """Group normalized PackageRecord entries and flag cross-repo version conflicts."""
    grouped: dict[str, list[PackageRecord]] = defaultdict(list)
    for rec in records:
        key = rec.normalized_name or rec.package_name.lower()
        grouped[key].append(rec)

    summaries: list[PackageSummary] = []
    for norm_name in sorted(grouped.keys()):
        recs = grouped[norm_name]
        all_repos: set[str] = set()
        declared_repos: set[str] = set()
        inferred_repos: set[str] = set()
        repo_specs: dict[str, set[str]] = defaultdict(set)
        all_specs: set[str] = set()

        for rec in recs:
            all_repos.add(rec.repository)
            if rec.source_type == "declared":
                declared_repos.add(rec.repository)
                if rec.version_spec:
                    repo_specs[rec.repository].add(rec.version_spec)
                    all_specs.add(rec.version_spec)
            else:
                inferred_repos.add(rec.repository)

        has_conflict, details = _detect_conflict(repo_specs)
        summaries.append(
            PackageSummary(
                normalized_name=norm_name,
                repositories=sorted(all_repos),
                declared_repos=sorted(declared_repos),
                inferred_repos=sorted(inferred_repos),
                version_specs=sorted(all_specs),
                repo_version_map={r: sorted(s) for r, s in sorted(repo_specs.items())},
                has_version_conflict=has_conflict,
                conflict_details=details,
            )
        )

    return summaries
