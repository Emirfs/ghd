"""İzole git worktree yönetimi.

Her iş `~/.ghd/wt/<repo>/<issue>` altında kendi worktree'sinde koşar.
Kullanıcının `~/Projects` altındaki çalışma dizinlerine asla dokunulmaz —
klonlar da `~/.ghd/repos/` altına iner.

İş bitince worktree silinir, branch uzakta kalır.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from . import gh

BRANCH_PREFIX = "agent"
SLUG_MAX = 40

# Windows dosya adinda yasakli karakterler + git ref'te sorun cikaranlar.
_UNSAFE = re.compile(r"[^a-zA-Z0-9._-]+")
_TRIM = re.compile(r"^[-._]+|[-._]+$")

# Git ref adinda yasak diziler.
_BAD_REF = ("..", "@{", "//")


class WorktreeError(RuntimeError):
    """Worktree işlemi başarısız."""


@dataclass
class Worktree:
    path: Path
    branch: str
    repo: str
    base: str
    repo_dir: Path

    def git(self, *args: str) -> str:
        return _git(self.path, *args)

    @property
    def exists(self) -> bool:
        return self.path.is_dir()


def slugify(text: str, *, max_length: int = SLUG_MAX) -> str:
    """Başlığı git ref ve Windows yolu için güvenli hale getirir."""
    slug = _UNSAFE.sub("-", (text or "").strip().lower())
    slug = _TRIM.sub("", slug)[:max_length]
    slug = _TRIM.sub("", slug)
    for bad in _BAD_REF:
        slug = slug.replace(bad, "-")
    return slug or "is"


def branch_name(number: int, title: str) -> str:
    return f"{BRANCH_PREFIX}/{number}-{slugify(title)}"


def worktree_path(state_dir: Path, repo: str, number: int) -> Path:
    return Path(state_dir) / "wt" / slugify(repo.replace("/", "-")) / str(number)


def repo_path(state_dir: Path, repo: str) -> Path:
    return Path(state_dir) / "repos" / slugify(repo.replace("/", "-"))


def ensure_clone(state_dir: Path, repo: str, *, dry_run: bool = False) -> Path:
    """Repo `~/.ghd/repos/` altında yoksa klonlar. Kullanıcı dizinlerine dokunmaz."""
    target = repo_path(state_dir, repo)
    if (target / ".git").is_dir():
        return target
    if dry_run:
        return target

    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        gh.run(["repo", "clone", repo, str(target)], timeout=600)
    except (gh.GhError, gh.GhNotFound) as exc:
        raise WorktreeError(f"{repo} klonlanamadi: {exc}") from exc
    return target


def create(state_dir: Path, repo: str, number: int, title: str, *,
           base: str | None = None, dry_run: bool = False) -> Worktree:
    """İş için izole worktree açar."""
    repo_dir = ensure_clone(state_dir, repo, dry_run=dry_run)
    branch = branch_name(number, title)
    path = worktree_path(state_dir, repo, number)

    if dry_run:
        return Worktree(path=path, branch=branch, repo=repo,
                        base=base or "origin/<default>", repo_dir=repo_dir)

    # Default branch varsayilmaz — repolarda main ve master karisik.
    base_ref = base or f"origin/{gh.default_branch(repo)}"
    _git(repo_dir, "fetch", "origin", "--prune")

    # Yarim kalmis kayit varsa once temizle, sonra ayni yola yeniden ac.
    if path.exists():
        remove(state_dir, repo, number)
    prune(repo_dir)

    path.parent.mkdir(parents=True, exist_ok=True)
    args = ["worktree", "add", str(path), "-b", branch, base_ref]
    try:
        _git(repo_dir, *args)
    except WorktreeError:
        # Branch zaten varsa uzerine yeniden olusturmak yerine ona baglan.
        _git(repo_dir, "worktree", "add", str(path), branch)

    return Worktree(path=path, branch=branch, repo=repo, base=base_ref, repo_dir=repo_dir)


def create_revision(state_dir: Path, repo: str, number: int, branch: str,
                    head_sha: str) -> Worktree:
    """Open detached worktree at verified remote PR head."""
    repo_dir = ensure_clone(state_dir, repo)
    path = worktree_path(state_dir, repo, number)
    _git(repo_dir, "fetch", "origin", branch)
    fetched = _git(repo_dir, "rev-parse", "FETCH_HEAD").strip()
    if fetched.lower() != head_sha.lower():
        raise WorktreeError(f"PR head degisti: beklenen {head_sha}, uzak {fetched}")
    if path.exists():
        remove(state_dir, repo, number)
    prune(repo_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    _git(repo_dir, "worktree", "add", "--detach", str(path), fetched)
    return Worktree(path=path, branch=branch, repo=repo, base=fetched, repo_dir=repo_dir)


def remove(state_dir: Path, repo: str, number: int, *, dry_run: bool = False) -> str:
    """Worktree'yi siler. Branch uzakta kalır."""
    path = worktree_path(state_dir, repo, number)
    repo_dir = repo_path(state_dir, repo)
    if dry_run:
        return f"[dry-run] worktree remove {path}"

    if (repo_dir / ".git").is_dir():
        try:
            _git(repo_dir, "worktree", "remove", str(path), "--force")
        except WorktreeError:
            pass  # kayit bozuksa asagidaki dizin silme + prune toparlar
        prune(repo_dir)

    if path.exists():
        shutil.rmtree(path, ignore_errors=True)
    return f"worktree silindi: {path}"


def prune(repo_dir: Path) -> None:
    """Ölü worktree kayıtlarını temizler."""
    if not (Path(repo_dir) / ".git").is_dir():
        return
    try:
        _git(repo_dir, "worktree", "prune")
    except WorktreeError:
        pass


def list_worktrees(repo_dir: Path) -> list[Path]:
    out = _git(repo_dir, "worktree", "list", "--porcelain")
    return [Path(line[9:]) for line in out.splitlines() if line.startswith("worktree ")]


@contextmanager
def session(state_dir: Path, repo: str, number: int, title: str, *,
            base: str | None = None, keep: bool = False) -> Iterator[Worktree]:
    """Worktree açar, çıkışta siler — hata durumunda da."""
    tree = create(state_dir, repo, number, title, base=base)
    try:
        yield tree
    finally:
        if not keep:
            remove(state_dir, repo, number)


@contextmanager
def revision_session(state_dir: Path, repo: str, number: int, branch: str,
                     head_sha: str, *, keep: bool = False) -> Iterator[Worktree]:
    tree = create_revision(state_dir, repo, number, branch, head_sha)
    try:
        yield tree
    finally:
        if not keep:
            remove(state_dir, repo, number)


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode != 0:
        raise WorktreeError(f"git {' '.join(args)} basarisiz: {result.stderr.strip()}")
    return result.stdout
