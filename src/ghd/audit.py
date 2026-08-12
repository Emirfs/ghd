"""Append-only action log and forward-only undo operations."""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import gh, guard

DEFAULT_PATH = Path.home() / ".ghd" / "audit.jsonl"
UNDO_ROOT = Path.home() / ".ghd" / "undo"
REVERSIBLE = {"pr_create", "commit", "push", "comment_create", "label_set"}
IRREVERSIBLE = {"status_write", "comment_update"}
_configured_path: Path | None = None


class AuditError(RuntimeError):
    pass


@dataclass(frozen=True)
class Entry:
    id: str
    ts: str
    action: str
    repo: str
    number: int | None
    detail: dict[str, Any] = field(default_factory=dict)
    reverted_by: str | None = None


def configure(path: Path) -> None:
    global _configured_path
    _configured_path = Path(path)


def append(action: str, repo: str, number: int | None = None,
           detail: dict[str, Any] | None = None, *, path: Path | None = None) -> Entry:
    now = datetime.now(timezone.utc)
    path = _path(path)
    existing_ids = {entry.id for entry in read(path=path)}
    entry_id = ""
    while not entry_id or entry_id in existing_ids:
        entry_id = f"{now:%Y%m%d-%H%M%S}-{secrets.token_hex(2)[:3]}"
    entry = Entry(
        id=entry_id,
        ts=now.isoformat(timespec="seconds"), action=action, repo=repo,
        number=number, detail=detail or {},
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    needs_newline = path.is_file() and path.stat().st_size > 0
    if needs_newline:
        with path.open("rb") as handle:
            handle.seek(-1, 2)
            needs_newline = handle.read(1) != b"\n"
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        if needs_newline:
            handle.write("\n")
        handle.write(json.dumps(asdict(entry), ensure_ascii=False, separators=(",", ":")) + "\n")
    return entry


def read(*, path: Path | None = None, limit: int | None = None,
         repo: str | None = None, action: str | None = None) -> list[Entry]:
    path = _path(path)
    if not path.is_file():
        return []
    entries: list[Entry] = []
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                raw = json.loads(line)
                entry = Entry(**raw)
            except (json.JSONDecodeError, TypeError, KeyError):
                continue
            if repo and entry.repo.lower() != repo.lower():
                continue
            if action and entry.action != action:
                continue
            entries.append(entry)
    return entries[-limit:] if limit is not None else entries


def find(entry_id: str, *, path: Path | None = None) -> Entry:
    entries = read(path=path)
    target = next((entry for entry in entries if entry.id == entry_id), None)
    if target is None:
        raise AuditError(f"audit kaydi bulunamadi: {entry_id}")
    if any(entry.action == "revert" and entry.detail.get("target_id") == entry_id
           for entry in entries):
        raise AuditError(f"audit kaydi zaten geri alinmis: {entry_id}")
    return target


def undo(entry_id: str, *, path: Path | None = None, state_dir: Path | None = None,
         dry_run: bool = True) -> str:
    resolved_path = _path(path)
    target = find(entry_id, path=resolved_path)
    if target.action in IRREVERSIBLE:
        return f"geri alinamaz: {target.action} ({target.id})"
    if target.action not in REVERSIBLE:
        raise AuditError(f"geri alma desteklenmiyor: {target.action}")
    plan = _undo_plan(target)
    if dry_run:
        return f"[dry-run] {plan}"

    detail = _apply_undo(target, Path(state_dir or resolved_path.parent))
    reverted = append("revert", target.repo, target.number,
                      {"target_id": target.id, **detail}, path=resolved_path)
    return f"{plan}; audit={reverted.id}"


def format_entries(entries: Iterable[Entry]) -> str:
    return "\n".join(
        f"{entry.id}  {entry.action:<14} {entry.repo}"
        f"{f'#{entry.number}' if entry.number is not None else ''}"
        for entry in entries
    )


def latest_sha(repo: str, branch: str, *, path: Path | None = None) -> str:
    for entry in reversed(read(path=path, repo=repo)):
        if (entry.action == "commit" and entry.detail.get("branch") == branch
                and entry.detail.get("sha")):
            return str(entry.detail["sha"])
    return ""


def _path(path: Path | None) -> Path:
    return Path(path or os.environ.get("GHD_AUDIT_PATH") or _configured_path or DEFAULT_PATH)


def _undo_plan(entry: Entry) -> str:
    if entry.action == "pr_create":
        return f"PR #{entry.detail.get('pr') or entry.number} kapatilacak; branch korunacak"
    if entry.action in {"commit", "push"}:
        return f"{entry.detail.get('sha', '<sha>')} icin revert PR acilacak"
    if entry.action == "comment_create":
        return f"yorum {entry.detail.get('comment_id')} silinecek"
    return f"etiketler geri yuklenecek: {entry.detail.get('previous', [])}"


def _apply_undo(entry: Entry, state_dir: Path) -> dict[str, Any]:
    if entry.action == "pr_create":
        pr = int(entry.detail.get("pr") or entry.number or 0)
        gh.run(["pr", "close", str(pr), "--repo", entry.repo,
                "--comment", f"Closed by ghd undo for audit {entry.id}. Branch preserved."])
        return {"pr": pr}
    if entry.action == "comment_create":
        comment_id = int(entry.detail.get("comment_id") or 0)
        if not comment_id:
            raise AuditError("yorum kimligi audit kaydinda yok")
        gh.run(["api", "-X", "DELETE", f"/repos/{entry.repo}/issues/comments/{comment_id}"])
        return {"comment_id": comment_id}
    if entry.action == "label_set":
        labels = list(entry.detail.get("previous") or [])
        args = ["api", "-X", "PUT", f"/repos/{entry.repo}/issues/{entry.number}/labels"]
        args += ["-f", "labels[]="] if not labels else []
        for label in labels:
            args += ["-f", f"labels[]={label}"]
        gh.run(args)
        return {"labels": labels}
    return _revert_commit(entry, state_dir)


def _revert_commit(entry: Entry, state_dir: Path) -> dict[str, Any]:
    sha = str(entry.detail.get("sha") or "")
    if not re.fullmatch(r"[0-9a-fA-F]{7,64}", sha):
        raise AuditError("commit SHA audit kaydinda yok veya gecersiz")
    root = state_dir / "undo" / re.sub(r"[^a-zA-Z0-9._-]", "-", entry.repo) / entry.id
    branch = f"revert/{entry.id.lower()}"
    if root.exists():
        shutil.rmtree(root)
    root.parent.mkdir(parents=True, exist_ok=True)
    gh.run(["repo", "clone", entry.repo, str(root)], timeout=600)
    commands = [
        ["git", "switch", "-c", branch],
        ["git", "revert", "--no-edit", sha],
        ["git", "push", "-u", "origin", branch],
    ]
    for command in commands:
        verdict = guard.check_command(command)
        if not verdict:
            raise AuditError(f"undo guard reddetti: {verdict.reason}")
        _run_git(command, root)
    title = f"revert: undo {entry.id}"
    url = gh.run(["pr", "create", "--draft", "--repo", entry.repo, "--head", branch,
                  "--title", title, "--body", f"Reverts `{sha}`.\n\nAudit: `{entry.id}`"]).strip()
    return {"sha": sha, "branch": branch, "pr_url": url}


def _run_git(command: list[str], cwd: Path) -> None:
    result = subprocess.run(command, cwd=str(cwd), capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
    if result.returncode != 0:
        raise AuditError(f"{' '.join(command)} basarisiz: {result.stderr.strip()[:300]}")
