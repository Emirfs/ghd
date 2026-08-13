from __future__ import annotations

import json
from pathlib import Path

from ghd import fleet, layout


def catalog(path: Path) -> Path:
    path.write_text(json.dumps({
        "version": 1,
        "githubRepos": ["demo", "remote-only"],
        "projects": [{"id": "demo", "path": "demo", "name": "Demo"}],
    }), encoding="utf-8")
    return path


def test_audit_reports_compliant_and_remote_only(tmp_path: Path, monkeypatch):
    root = tmp_path / "projects"
    repo = root / "demo"
    repo.mkdir(parents=True)
    (repo / ".git").mkdir()
    for name in layout.REQUIRED_ROOT_FILES:
        (repo / name).write_text("x", encoding="utf-8")
    monkeypatch.setattr(fleet.scaffold, "_git", lambda *args: "https://github.com/Emirfs/demo.git")
    checks = fleet.audit_all(catalog(tmp_path / "PROJECTS.json"), root)
    assert fleet.Check("demo", "OK", "ghd uyumlu") in checks
    assert fleet.Check("remote-only", "INFO", "daemon izliyor; yerel proje metadata kaydi yok") in checks
    assert fleet.healthy(checks)


def test_audit_fails_missing_required_files(tmp_path: Path, monkeypatch):
    root = tmp_path / "projects"
    repo = root / "demo"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.setattr(fleet.scaffold, "_git", lambda *args: "git@github.com:Emirfs/demo.git")
    checks = fleet.audit_all(catalog(tmp_path / "PROJECTS.json"), root)
    assert any(check.project == "demo" and check.status == "ERROR" for check in checks)
    assert not fleet.healthy(checks)


def test_audit_fails_owned_repo_missing_from_daemon_scope(tmp_path: Path, monkeypatch):
    root = tmp_path / "projects"
    repo = root / "demo"
    (repo / ".git").mkdir(parents=True)
    path = tmp_path / "PROJECTS.json"
    path.write_text(json.dumps({
        "version": 1,
        "githubRepos": [],
        "projects": [{"id": "demo", "path": "demo", "name": "Demo"}],
    }), encoding="utf-8")
    monkeypatch.setattr(fleet.scaffold, "_git", lambda *args: "git@github.com:Emirfs/demo.git")
    checks = fleet.audit_all(path, root)
    assert fleet.Check("demo", "ERROR", "githubRepos kaydi yok: demo") in checks
