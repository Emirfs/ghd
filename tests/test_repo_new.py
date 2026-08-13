from __future__ import annotations

import json
from pathlib import Path

import pytest

from ghd import repo_new


def catalog(path: Path) -> Path:
    path.write_text(json.dumps({"version": 1, "githubRepos": [], "projects": []}),
                    encoding="utf-8")
    return path


def test_plan_is_dry_and_uses_safe_defaults(tmp_path: Path):
    path = catalog(tmp_path / "PROJECTS.json")
    root = tmp_path / "root"
    root.mkdir()
    plan = repo_new.build_plan("demo-app", projects_root=root,
                               catalog_path=path, visibility="private", project_type="python")
    assert plan.root == tmp_path / "root" / "demo-app"
    assert plan.visibility == "private"
    assert not plan.root.exists()


def test_plan_rejects_non_kebab_case(tmp_path: Path):
    with pytest.raises(ValueError, match="kebab-case"):
        repo_new.build_plan("Demo_App", projects_root=tmp_path,
                            catalog_path=catalog(tmp_path / "PROJECTS.json"),
                            visibility="private", project_type="python")


def test_apply_creates_scaffold_and_catalog_entry(tmp_path: Path, monkeypatch):
    path = catalog(tmp_path / "PROJECTS.json")
    root = tmp_path / "root"
    root.mkdir()
    plan = repo_new.build_plan("demo-app", projects_root=root,
                               catalog_path=path, visibility="private", project_type="python")
    calls = []
    monkeypatch.setattr(repo_new, "_run", lambda command, *, cwd: calls.append((command, cwd)) or "")
    repo_new.apply(plan, description="Demo App")
    assert (plan.root / "README.md").is_file()
    assert calls[0][0] == ["git", "init", "-b", "main"]
    assert calls[-1][0][:4] == ["gh", "repo", "create", "Emirfs/demo-app"]
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["githubRepos"] == ["demo-app"]
