"""Read-only daemon health checks."""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from . import engines, gh
from .config import Config

OK = "OK"
WARN = "WARN"
ERROR = "ERROR"
TASK_RUNNING = 267009


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str


def run(config: Config) -> list[Check]:
    checks = [check_config(config), check_github(config), *check_engines(config),
              check_state(config), check_queue(config)]
    checks.append(check_task() if sys.platform == "win32" else
                  Check("scheduled task", WARN, "yalnizca Windows'ta kontrol edilir"))
    return checks


def healthy(checks: list[Check]) -> bool:
    return all(check.status == OK for check in checks)


def render(checks: list[Check]) -> str:
    width = max((len(check.name) for check in checks), default=0)
    return "\n".join(f"{check.status:<5} {check.name:<{width}}  {check.detail}"
                     for check in checks)


def check_config(config: Config) -> Check:
    if config.source is None:
        return Check("config", ERROR, "config.toml bulunamadi; varsayilanlar kullaniliyor")
    if not config.github.repos:
        return Check("config", ERROR, f"{config.source}: izlenen repo yok")
    return Check("config", OK, f"{config.source}: {len(config.github.repos)} repo")


def check_github(config: Config | None = None) -> Check:
    if not gh.available():
        return Check("github", ERROR, "gh CLI bulunamadi")
    try:
        github = (config or Config()).github
        if github.app_id is not None:
            if not github.repos:
                return Check("github", ERROR, "GitHub App icin test reposu yok")
            repo = github.full_name(github.repos[0])
            gh.api(f"/repos/{repo}")
            login = github.bot_login
        else:
            user = gh.api("/user") or {}
            login = user.get("login") or "kimligi belirsiz"
    except (gh.GhError, gh.GhNotFound) as exc:
        return Check("github", ERROR, str(exc))
    return Check("github", OK, f"API erisimi var: {login}")


def check_engines(config: Config) -> list[Check]:
    checks = []
    for name in sorted(set(config.engines.values())):
        binary = engines.build(name, config).bin
        path = shutil.which(binary)
        status = OK if path else ERROR
        checks.append(Check(f"engine:{name}", status, path or f"{binary} bulunamadi"))
    if not checks:
        checks.append(Check("engines", WARN, "motor eslemesi yok"))
    return checks


def check_state(config: Config) -> Check:
    state = config.daemon.state_dir
    if config.daemon.stop_path.exists():
        return Check("state", ERROR, f"STOP aktif: {config.daemon.stop_path}")
    if not state.is_dir():
        return Check("state", WARN, f"dizin henuz yok: {state}")
    return Check("state", OK, str(state))


def check_queue(config: Config) -> Check:
    path = config.daemon.db_path
    if not path.is_file():
        return Check("queue", OK, "state.sqlite henuz yok; kuyruk bos")
    try:
        uri = f"{path.resolve().as_uri()}?mode=ro"
        with sqlite3.connect(uri, uri=True) as conn:
            rows = conn.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status").fetchall()
    except (OSError, sqlite3.Error) as exc:
        return Check("queue", ERROR, f"okunamadi: {exc}")
    counts = {status: count for status, count in rows}
    detail = ", ".join(f"{key}={value}" for key, value in sorted(counts.items())) or "bos"
    if counts.get("running", 0):
        return Check("queue", WARN, detail)
    if counts.get("blocked", 0):
        return Check("queue", WARN, detail)
    return Check("queue", OK, detail)


def check_task() -> Check:
    script = (
        "$ErrorActionPreference='Stop';"
        "$t=Get-ScheduledTask -TaskName 'ghd' -TaskPath '\\';"
        "$i=Get-ScheduledTaskInfo -TaskName 'ghd' -TaskPath '\\';"
        "@{State=[string]$t.State;LastTaskResult=$i.LastTaskResult;"
        "LastRunTime=[string]$i.LastRunTime}|ConvertTo-Json -Compress"
    )
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return Check("scheduled task", ERROR, str(exc))
    if result.returncode != 0:
        detail = (result.stderr or "ghd task bulunamadi").strip().splitlines()[0]
        return Check("scheduled task", ERROR, detail)
    try:
        data = json.loads(result.stdout)
        code = int(data.get("LastTaskResult", -1))
    except (TypeError, ValueError, json.JSONDecodeError):
        return Check("scheduled task", ERROR, "task sonucu cozumlenemedi")
    state = data.get("State") or "Unknown"
    detail = f"state={state}, last_result={code}, last_run={data.get('LastRunTime') or '-'}"
    if code not in (0, TASK_RUNNING):
        return Check("scheduled task", ERROR, detail)
    if state not in ("Ready", "Running"):
        return Check("scheduled task", WARN, detail)
    return Check("scheduled task", OK, detail)
