"""Read-only repository fleet audit."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from . import projects, scaffold


@dataclass(frozen=True)
class Check:
    project: str
    status: str
    detail: str


def audit_all(catalog_path: Path, projects_root: Path) -> list[Check]:
    catalog = projects.load(catalog_path)
    checks = []
    catalog_repos = {repo.lower() for repo in catalog.github_repos}
    local_repos: set[str] = set()
    for project in catalog.projects:
        root = projects_root / project.path
        if not root.is_dir():
            checks.append(Check(project.id, "WARN", f"yerel dizin yok: {root}"))
            continue
        if not (root / ".git").exists():
            checks.append(Check(project.id, "WARN", "Git reposu degil"))
            continue
        try:
            remote = scaffold._git(root, "remote", "get-url", "origin").strip()
        except RuntimeError as exc:
            checks.append(Check(project.id, "ERROR", str(exc)))
            continue
        remote_lower = remote.lower()
        if "github.com" not in remote_lower:
            checks.append(Check(project.id, "WARN", f"GitHub origin degil: {remote}"))
            continue
        if "github.com/emirfs/" not in remote_lower and "github.com:emirfs/" not in remote_lower:
            checks.append(Check(project.id, "INFO", f"harici repo: {remote}"))
            continue
        match = re.search(r"github\.com(?::|/)(?:emirfs)/([^/]+?)(?:\.git)?$", remote_lower)
        repo_name = match.group(1) if match else ""
        if not repo_name:
            checks.append(Check(project.id, "ERROR", f"origin cozumlenemedi: {remote}"))
            continue
        local_repos.add(repo_name)
        if repo_name not in catalog_repos:
            checks.append(Check(project.id, "ERROR", f"githubRepos kaydi yok: {repo_name}"))
            continue
        plan = scaffold.build_plan(root)
        status = "OK" if plan.compliant else "ERROR"
        detail = "ghd uyumlu" if plan.compliant else "eksik: " + ", ".join(
            name for name, _ in plan.creates)
        checks.append(Check(project.id, status, detail))

    for repo in catalog.github_repos:
        if repo.lower() not in local_repos:
            checks.append(Check(repo, "INFO", "daemon izliyor; yerel proje metadata kaydi yok"))
    return checks


def render(checks: list[Check]) -> str:
    return "\n".join(f"{check.status:<5} {check.project:<32} {check.detail}" for check in checks)


def healthy(checks: list[Check]) -> bool:
    return not any(check.status == "ERROR" for check in checks)
