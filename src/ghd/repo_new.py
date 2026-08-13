"""Safe new-repository planning and creation."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import projects, scaffold


@dataclass(frozen=True)
class Plan:
    name: str
    root: Path
    visibility: str
    project_type: str
    catalog_path: Path


def build_plan(name: str, *, projects_root: Path, catalog_path: Path,
               visibility: str, project_type: str) -> Plan:
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
        raise ValueError("repo adi kebab-case olmali")
    if not projects_root.is_dir():
        raise ValueError(f"Projects dizini bulunamadi: {projects_root}")
    root = projects_root / name
    if root.exists():
        raise ValueError(f"hedef zaten var: {root}")
    catalog = projects.load(catalog_path)
    if name.lower() in {repo.lower() for repo in catalog.github_repos}:
        raise ValueError(f"repo katalogda zaten var: {name}")
    return Plan(name, root, visibility, project_type, catalog.path)


def format_plan(plan: Plan) -> str:
    return "\n".join([
        f"yeni repo: Emirfs/{plan.name}",
        f"  yol       : {plan.root}",
        f"  gorunurluk: {plan.visibility}",
        f"  tip       : {plan.project_type}",
        f"  katalog   : {plan.catalog_path}",
        "  adimlar   : dizin -> git init -> ghd dosyalari -> ilk commit -> GitHub push -> katalog",
    ])


def apply(plan: Plan, *, description: str = "") -> None:
    catalog = projects.load(plan.catalog_path)
    project = projects.Project(
        id=plan.name, path=plan.name, name=description or plan.name,
        aliases=(plan.name.replace("-", " "),), keywords=(plan.project_type,),
    )
    updated_catalog = projects.with_project(catalog, project, github_repo=plan.name)
    plan.root.mkdir()
    try:
        _run(["git", "init", "-b", "main"], cwd=plan.root)
        for name in ("README.md", "AGENTS.md", "CONTEXT.md", "CLAUDE.md", ".gitignore"):
            content = scaffold._template(name, plan.root, plan.project_type)
            (plan.root / name).write_text(content, encoding="utf-8")
        _run(["git", "add", "--", "README.md", "AGENTS.md", "CONTEXT.md", "CLAUDE.md",
              ".gitignore"], cwd=plan.root)
        _run(["git", "commit", "-m", "chore: initialize repository"], cwd=plan.root)
        command = ["gh", "repo", "create", f"Emirfs/{plan.name}", f"--{plan.visibility}",
                   "--source", ".", "--remote", "origin", "--push"]
        if description:
            command += ["--description", description]
        _run(command, cwd=plan.root)
        temp_catalog = plan.catalog_path.with_suffix(".json.tmp")
        temp_catalog.write_text(
            json.dumps(updated_catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        temp_catalog.replace(plan.catalog_path)
    except Exception:
        # Remote creation may have succeeded; never delete remote or local evidence automatically.
        raise


def _run(command: list[str], *, cwd: Path) -> str:
    result = subprocess.run(command, cwd=str(cwd), capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
    if result.returncode != 0:
        raise RuntimeError(f"{' '.join(command)} basarisiz: {result.stderr.strip()}")
    return result.stdout
