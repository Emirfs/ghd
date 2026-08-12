from __future__ import annotations

import sqlite3
import subprocess
from pathlib import Path

from ghd import cli, doctor
from ghd.config import Config, DaemonConfig, GithubConfig


def config(tmp_path: Path, *, source: bool = True) -> Config:
    return Config(
        daemon=DaemonConfig(state_dir=tmp_path / "state"),
        github=GithubConfig(repos=("ghd",)),
        engines={"review": "omp"},
        source=tmp_path / "config.toml" if source else None,
    )


def test_missing_config_is_error(tmp_path: Path):
    check = doctor.check_config(config(tmp_path, source=False))
    assert check.status == doctor.ERROR


def test_github_api_failure_is_error(monkeypatch):
    monkeypatch.setattr(doctor.gh, "available", lambda: True)
    monkeypatch.setattr(doctor.gh, "api", lambda path: (_ for _ in ()).throw(
        doctor.gh.GhError(["api", path], 1, "tls failed")))
    check = doctor.check_github()
    assert check.status == doctor.ERROR
    assert "tls failed" in check.detail


def test_github_app_checks_configured_repo(monkeypatch, tmp_path):
    cfg = Config(
        daemon=DaemonConfig(state_dir=tmp_path),
        github=GithubConfig(owner="Emirfs", repos=("ghd",), app_id=1,
                            app_private_key=tmp_path / "app.pem",
                            bot_login="gheimdall[bot]"),
    )
    paths = []
    monkeypatch.setattr(doctor.gh, "available", lambda: True)
    monkeypatch.setattr(doctor.gh, "api", lambda path: paths.append(path) or {})
    check = doctor.check_github(cfg)
    assert check == doctor.Check("github", doctor.OK, "API erisimi var: gheimdall[bot]")
    assert paths == ["/repos/Emirfs/ghd"]


def test_missing_engine_is_error(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(doctor.shutil, "which", lambda binary: None)
    checks = doctor.check_engines(config(tmp_path))
    assert checks == [doctor.Check("engine:omp", doctor.ERROR, "omp bulunamadi")]


def test_stop_switch_is_error(tmp_path: Path):
    cfg = config(tmp_path)
    cfg.daemon.state_dir.mkdir(parents=True)
    cfg.daemon.stop_path.write_text("stop", encoding="utf-8")
    assert doctor.check_state(cfg).status == doctor.ERROR


def test_absent_database_is_healthy_and_not_created(tmp_path: Path):
    cfg = config(tmp_path)
    check = doctor.check_queue(cfg)
    assert check.status == doctor.OK
    assert not cfg.daemon.db_path.exists()


def test_blocked_queue_is_warning(tmp_path: Path):
    cfg = config(tmp_path)
    cfg.daemon.state_dir.mkdir(parents=True)
    with sqlite3.connect(cfg.daemon.db_path) as conn:
        conn.execute("CREATE TABLE jobs (status TEXT NOT NULL)")
        conn.execute("INSERT INTO jobs VALUES ('blocked')")
    check = doctor.check_queue(cfg)
    assert check.status == doctor.WARN
    assert "blocked=1" in check.detail


def test_failed_scheduled_task_is_error(monkeypatch):
    completed = subprocess.CompletedProcess(
        [], 0, stdout='{"State":"Ready","LastTaskResult":1,"LastRunTime":"now"}',
        stderr="",
    )
    monkeypatch.setattr(doctor.subprocess, "run", lambda *args, **kwargs: completed)
    check = doctor.check_task()
    assert check.status == doctor.ERROR
    assert "last_result=1" in check.detail


def test_running_scheduled_task_is_healthy(monkeypatch):
    completed = subprocess.CompletedProcess(
        [], 0, stdout='{"State":"Running","LastTaskResult":267009,"LastRunTime":"now"}',
        stderr="",
    )
    monkeypatch.setattr(doctor.subprocess, "run", lambda *args, **kwargs: completed)
    assert doctor.check_task().status == doctor.OK


def test_cli_doctor_exit_code(monkeypatch, tmp_path: Path, capsys):
    cfg = config(tmp_path)
    checks = [doctor.Check("github", doctor.ERROR, "offline")]
    monkeypatch.setattr(cli.config_mod, "load", lambda path=None: cfg)
    monkeypatch.setattr(cli.doctor, "run", lambda actual: checks)
    assert cli.main(["doctor"]) == 1
    assert "ERROR github" in capsys.readouterr().out
