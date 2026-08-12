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

from . import engines, gh, guard
from .config import Config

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
         config: Config | None = None, dry_run: bool = True) -> str:
    resolved_path = _path(path)
    target = find(entry_id, path=resolved_path)
    if target.action in IRREVERSIBLE:
        return f"geri alinamaz: {target.action} ({target.id})"
    if target.action not in REVERSIBLE:
        raise AuditError(f"geri alma desteklenmiyor: {target.action}")
    plan = _undo_plan(target)
    if dry_run:
        return f"[dry-run] {plan}"

    detail = _apply_undo(target, Path(state_dir or resolved_path.parent), config)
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


def _apply_undo(entry: Entry, state_dir: Path, config: Config | None) -> dict[str, Any]:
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
    return _revert_commit(entry, state_dir, config)


def _revert_commit(entry: Entry, state_dir: Path, config: Config | None) -> dict[str, Any]:
    sha = str(entry.detail.get("sha") or "")
    if not re.fullmatch(r"[0-9a-fA-F]{7,64}", sha):
        raise AuditError("commit SHA audit kaydinda yok veya gecersiz")
    root = state_dir / "undo" / re.sub(r"[^a-zA-Z0-9._-]", "-", entry.repo) / entry.id
    branch = f"revert/{entry.id.lower()}"
    if root.exists():
        shutil.rmtree(root)
    root.parent.mkdir(parents=True, exist_ok=True)
    gh.run(["repo", "clone", entry.repo, str(root)], timeout=600)
    source_branch = str(entry.detail.get("branch") or "")
    if source_branch and _run_git(["git", "merge-base", "--is-ancestor", sha, "HEAD"],
                                  root, check=False).returncode != 0:
        _run_guarded_git(["git", "fetch", "origin", source_branch], root)
        _run_guarded_git(["git", "switch", "--detach", "FETCH_HEAD"], root)
    _run_guarded_git(["git", "switch", "-c", branch], root)
    revert = _run_git(["git", "revert", "--no-commit", sha], root, check=False)
    conflicted = _git_output(["git", "diff", "--name-only", "--diff-filter=U"], root).splitlines()
    if revert.returncode != 0:
        if not conflicted:
            raise AuditError(f"git revert basarisiz: {revert.stderr.strip()[:300]}")
        _resolve_conflicts(entry, root, conflicted, config)
    _run_guarded_git(["git", "commit", "-m", f"revert: undo {entry.id}"], root)
    _run_guarded_git(["git", "push", "-u", "origin", branch], root)
    title = f"revert: undo {entry.id}"
    url = gh.run(["pr", "create", "--draft", "--repo", entry.repo, "--head", branch,
                  "--title", title, "--body", f"Reverts `{sha}`.\n\nAudit: `{entry.id}`"]).strip()
    return {"sha": sha, "branch": branch, "pr_url": url}


def _resolve_conflicts(entry: Entry, root: Path, conflicted: list[str],
                       config: Config | None) -> None:
    if config is None:
        raise AuditError(f"revert conflict: {', '.join(conflicted)}; cozum motoru yok")
    try:
        engine = engines.for_job("review", config)
    except engines.EngineError as exc:
        raise AuditError(f"revert conflict cozum motoru bulunamadi: {exc}") from exc
    if not _read_only_engine(engine):
        raise AuditError("revert conflict motoru read-only/no-tools degil")
    files: dict[str, str] = {}
    for path in conflicted:
        verdict = guard.check_write(path, root)
        if not verdict:
            raise AuditError(f"conflict okuma reddedildi: {verdict.reason}: {path}")
        files[path] = (root / path).read_text(encoding="utf-8", errors="replace")
    prompt = (
        "Resolve this git revert conflict. Return only a JSON object mapping each listed "
        "path to its complete resolved file content. Include every listed path and no others. "
        "Preserve current intended behavior while removing the target commit's changes.\n\n"
        f"Target commit: {entry.detail.get('sha')}\n"
        f"Conflicted files:\n{json.dumps(files, ensure_ascii=False)}"
    )
    result = engine.run(prompt, timeout_minutes=config.daemon.job_timeout_minutes,
                        cwd=root, dry_run=False)
    if not result:
        raise AuditError(f"revert conflict cozulemedi: {result.reason}")
    resolved = _json_object(result.output)
    if set(resolved) != set(conflicted) or not all(isinstance(value, str) for value in resolved.values()):
        raise AuditError("conflict motoru eksik veya kapsam disi dosya dondurdu")
    for path, content in resolved.items():
        if re.search(r"(?m)^(<<<<<<<|=======|>>>>>>>)", content):
            raise AuditError(f"conflict marker kaldi: {path}")
        verdict = guard.check_write(path, root)
        if not verdict:
            raise AuditError(f"conflict yazimi reddedildi: {verdict.reason}: {path}")
        (root / path).write_text(content, encoding="utf-8")
    for path in conflicted:
        _run_guarded_git(["git", "add", "--", path], root)
    unresolved = _git_output(["git", "ls-files", "-u"], root)
    diff = _git_output(["git", "diff", "--cached"], root)
    if unresolved:
        raise AuditError("conflict motoru tum cakismalari cozmedi")
    verdict = guard.check_diff(diff)
    if not verdict:
        raise AuditError(f"conflict diff guard reddetti: {verdict.reason}: {verdict.detail}")


def _read_only_engine(engine: engines.Engine) -> bool:
    args = set(engine.extra_args)
    return "--no-tools" in args or ("--sandbox" in args and "read-only" in args)


def _json_object(output: str) -> dict[str, Any]:
    text = output.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AuditError("conflict motoru gecerli JSON dondurmedi") from exc
    if not isinstance(value, dict):
        raise AuditError("conflict motoru JSON nesnesi dondurmedi")
    return value


def _run_guarded_git(command: list[str], cwd: Path) -> None:
    verdict = guard.check_command(command)
    if not verdict:
        raise AuditError(f"undo guard reddetti: {verdict.reason}")
    _run_git(command, cwd)


def _git_output(command: list[str], cwd: Path) -> str:
    return _run_git(command, cwd).stdout.strip()


def _run_git(command: list[str], cwd: Path, *, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(command, cwd=str(cwd), capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
    if check and result.returncode != 0:
        raise AuditError(f"{' '.join(command)} basarisiz: {result.stderr.strip()[:300]}")
    return result
