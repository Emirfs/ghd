from __future__ import annotations

import json
from pathlib import Path

import pytest

from ghd import projects


def write_catalog(path: Path, **changes) -> Path:
    data = {
        "version": 1,
        "githubRepos": ["ghd"],
        "projects": [{
            "id": "ghd", "path": "ghd", "name": "GHD",
            "aliases": ["gheimdall"], "keywords": ["daemon"],
        }],
    }
    data.update(changes)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_loads_catalog(tmp_path: Path):
    catalog = projects.load(write_catalog(tmp_path / "PROJECTS.json"))
    assert catalog.github_repos == ("ghd",)
    assert catalog.projects[0].aliases == ("gheimdall",)


def test_rejects_duplicate_github_repo(tmp_path: Path):
    path = write_catalog(tmp_path / "PROJECTS.json", githubRepos=["ghd", "GHD"])
    with pytest.raises(ValueError, match="tekrar"):
        projects.load(path)


def test_rejects_path_outside_workspace(tmp_path: Path):
    path = write_catalog(tmp_path / "PROJECTS.json", projects=[{
        "id": "bad", "path": "../bad", "name": "Bad",
    }])
    with pytest.raises(ValueError, match="workspace disina"):
        projects.load(path)


def test_add_project_updates_both_catalog_sections(tmp_path: Path):
    path = write_catalog(tmp_path / "PROJECTS.json")
    catalog = projects.load(path)
    projects.add_project(catalog, projects.Project(
        id="demo", path="demo", name="Demo", aliases=("demo app",), keywords=("python",),
    ), github_repo="demo")
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["githubRepos"] == ["ghd", "demo"]
    assert raw["projects"][-1]["id"] == "demo"
