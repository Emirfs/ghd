"""Projects workspace catalog loader."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


DEFAULT_PATH = Path.home() / "Projects" / "PROJECTS.json"


@dataclass(frozen=True)
class Project:
    id: str
    path: str
    name: str
    aliases: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    memory_project: str = ""


@dataclass(frozen=True)
class Catalog:
    path: Path
    github_repos: tuple[str, ...]
    projects: tuple[Project, ...]


def load(path: Path = DEFAULT_PATH) -> Catalog:
    path = Path(path).expanduser().resolve()
    try:
        raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"proje katalogu okunamadi: {path}: {exc}") from exc
    if raw.get("version") != 1:
        raise ValueError(f"desteklenmeyen proje katalogu surumu: {raw.get('version')}")

    github_repos = raw.get("githubRepos", [])
    entries = raw.get("projects", [])
    if not isinstance(github_repos, list) or not all(isinstance(item, str) and item for item in github_repos):
        raise ValueError("githubRepos bos olmayan string listesi olmali")
    if len({item.lower() for item in github_repos}) != len(github_repos):
        raise ValueError("githubRepos tekrar eden repo iceriyor")
    if not isinstance(entries, list):
        raise ValueError("projects liste olmali")

    projects = []
    for entry in entries:
        if not isinstance(entry, dict) or not all(entry.get(key) for key in ("id", "path", "name")):
            raise ValueError("her proje id, path ve name icermeli")
        project_path = Path(str(entry["path"]))
        if project_path.is_absolute() or ".." in project_path.parts:
            raise ValueError(f"proje yolu workspace disina cikamaz: {project_path}")
        aliases = entry.get("aliases", ())
        keywords = entry.get("keywords", ())
        if not all(isinstance(item, str) for item in aliases) or not all(
            isinstance(item, str) for item in keywords
        ):
            raise ValueError("aliases ve keywords string listesi olmali")
        projects.append(Project(
            id=str(entry["id"]),
            path=str(entry["path"]),
            name=str(entry["name"]),
            aliases=tuple(aliases),
            keywords=tuple(keywords),
            memory_project=str(entry.get("memoryProject", "")),
        ))
    if len({item.id.lower() for item in projects}) != len(projects):
        raise ValueError("projects tekrar eden id iceriyor")
    if len({item.path.lower() for item in projects}) != len(projects):
        raise ValueError("projects tekrar eden path iceriyor")
    return Catalog(path, tuple(github_repos), tuple(projects))


def add_project(catalog: Catalog, project: Project, *, github_repo: str) -> None:
    raw = with_project(catalog, project, github_repo=github_repo)
    catalog.path.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def with_project(catalog: Catalog, project: Project, *, github_repo: str) -> dict[str, Any]:
    raw = json.loads(catalog.path.read_text(encoding="utf-8"))
    if any(item["id"].lower() == project.id.lower() for item in raw["projects"]):
        raise ValueError(f"proje id zaten kayitli: {project.id}")
    if any(item["path"].lower() == project.path.lower() for item in raw["projects"]):
        raise ValueError(f"proje yolu zaten kayitli: {project.path}")
    if github_repo.lower() in {item.lower() for item in raw["githubRepos"]}:
        raise ValueError(f"GitHub reposu zaten kayitli: {github_repo}")
    raw["githubRepos"].append(github_repo)
    entry: dict[str, Any] = {
        "id": project.id,
        "path": project.path,
        "name": project.name,
        "aliases": list(project.aliases),
        "keywords": list(project.keywords),
    }
    if project.memory_project:
        entry["memoryProject"] = project.memory_project
    raw["projects"].append(entry)
    return raw
