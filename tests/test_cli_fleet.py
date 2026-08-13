from __future__ import annotations

import json
from pathlib import Path

from ghd import cli


def test_project_repos_uses_catalog_and_skips_external(tmp_path: Path, monkeypatch):
    (tmp_path / "PROJECTS.json").write_text(json.dumps({
        "version": 1,
        "githubRepos": ["owned"],
        "projects": [
            {"id": "owned", "path": "owned", "name": "Owned"},
            {"id": "external", "path": "external", "name": "External"},
        ],
    }), encoding="utf-8")
    for name in ("owned", "external", "unregistered"):
        (tmp_path / name / ".git").mkdir(parents=True)

    def git(root, *args):
        owner = "Emirfs" if root.name == "owned" else "other"
        return f"https://github.com/{owner}/{root.name}.git"

    monkeypatch.setattr(cli.scaffold, "_git", git)
    assert cli._project_repos(tmp_path) == [(tmp_path / "owned")]


def test_new_command_defaults_to_dry_run(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "PROJECTS_ROOT", tmp_path)
    (tmp_path / "PROJECTS.json").write_text(
        '{"version":1,"githubRepos":[],"projects":[]}', encoding="utf-8"
    )
    monkeypatch.setattr(cli.repo_new, "apply", lambda *args, **kwargs: (_ for _ in ()).throw(
        AssertionError("apply called")))
    assert cli.main(["new", "demo-app", "--type", "python"]) == 0
    assert "dry-run" in capsys.readouterr().out


def test_audit_command_returns_failure_for_error(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(cli, "PROJECTS_ROOT", tmp_path)
    monkeypatch.setattr(cli.fleet, "audit_all", lambda *args: [
        cli.fleet.Check("demo", "ERROR", "eksik")
    ])
    assert cli.main(["audit", "--all"]) == 1
