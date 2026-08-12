"""GitHub'a yazan işlemler: yapışkan yorum, review, etiket.

Yapışkan yorum: gövdesi bir HTML işaretçisiyle başlayan tek yorum. Aynı
işaretçili yorum varsa yerinde güncellenir — her koşumda yeni yorum atılmaz.
`gate.py` de bu yardımcıyı kullanır.

Yazan her fonksiyon `dry_run` ile kapatılabilir ve varsayılan kapalıdır.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from . import audit, gh, guard
from .config import Config

if TYPE_CHECKING:
    from .worktree import Worktree

REVIEW_MARKER = "<!-- ghd:review -->"
REVIEW_HEAD_RE = re.compile(r"<!-- ghd:review head=([0-9a-fA-F]{7,64}) -->")
CONFLICT_MARKER_RE = re.compile(
    r"<!-- gheimdall:conflict head=([0-9a-fA-F]{7,64}) base=([0-9a-fA-F]{7,64}) -->"
)


@dataclass(frozen=True)
class CommentResult:
    action: str          # created | updated | skipped | dry-run
    comment_id: int | None = None
    detail: str = ""

    def __str__(self) -> str:
        return f"{self.action}{f' #{self.comment_id}' if self.comment_id else ''} {self.detail}".strip()


def find_sticky(repo: str, number: int, marker: str) -> int | None:
    """İşaretçiyi taşıyan yorumun kimliği. Tüm sayfalar taranır."""
    comments = gh.api(f"/repos/{repo}/issues/{number}/comments", paginate=True) or []
    for comment in comments:
        if (comment.get("body") or "").lstrip().startswith(marker):
            return int(comment["id"])
    return None


def upsert_sticky(repo: str, number: int, marker: str, body: str, *,
                  dry_run: bool = True) -> CommentResult:
    """İşaretçili yorumu günceller, yoksa açar."""
    if not body.lstrip().startswith(marker):
        body = f"{marker}\n{body}"

    if dry_run:
        return CommentResult("dry-run", detail=f"{repo}#{number} yorum ({len(body)} karakter)")

    comment_id = find_sticky(repo, number, marker)
    if comment_id is None:
        output = gh.run(["api", "-X", "POST", f"/repos/{repo}/issues/{number}/comments",
                         "-f", f"body={body}"])
        created_id = _response_id(output)
        audit.append("comment_create", repo, number, {"comment_id": created_id})
        return CommentResult("created", created_id, f"{repo}#{number}")

    gh.run(["api", "-X", "PATCH", f"/repos/{repo}/issues/comments/{comment_id}",
            "-f", f"body={body}"])
    audit.append("comment_update", repo, number, {"comment_id": comment_id})
    return CommentResult("updated", comment_id, f"{repo}#{number}")


def review_marker(head_sha: str) -> str:
    return f"<!-- ghd:review head={head_sha} -->"


def parse_review(body: str) -> tuple[str, str] | None:
    """Marked review body as `(head SHA, findings)`."""
    match = REVIEW_HEAD_RE.search(body or "")
    if match is None:
        return None
    return match.group(1), body[match.end():].strip()


def parse_conflict_proposal(body: str) -> tuple[str, str] | None:
    match = CONFLICT_MARKER_RE.search(body or "")
    return (match.group(1), match.group(2)) if match else None


def render_conflict_proposal(head_sha: str, base_sha: str, base_branch: str,
                             conflicted: list[str]) -> str:
    files = "\n".join(f"- `{path}`" for path in conflicted) or "- GitHub conflict paths"
    return (
        f"<!-- gheimdall:conflict head={head_sha} base={base_sha} -->\n"
        "## Conflict resolution proposal\n\n"
        f"PR `{base_branch}` ile cakisiyor.\n\n"
        f"**Conflicted files**\n{files}\n\n"
        "**Plan**\n"
        f"- `{base_branch}` degisikliklerini PR branchine normal merge commit ile al\n"
        "- yalniz conflicted dosyalari read-only motor onerisiyle coz\n"
        "- conflict marker, symlink, diff guard ve test kontrolu yap\n"
        "- force-push, rebase, ours/theirs kullanma\n\n"
        "Bu yoruma 🚀 reaksiyonu ver veya `agent:resolve-conflict` etiketi ekle: "
        "GHeimdall cozumu uygulasin.\n\n👀 yalniz izleme, 👎 iptal."
    )


def render_review(findings: str, config: Config, *, engine: str = "",
                  head_sha: str = "") -> str:
    """Motor çıktısını review yorumuna sarar.

    Gövde `bot_marker` ile başlar — `poll`'un döngü kırıcısı yorumun kendi
    işi olduğunu buradan anlar. İşaretçi ikinci satırda: yorumu ghd review'i
    olarak tanımaya yarar, yapışkanlık için değil.
    """
    body = (findings or "").strip() or "Bulgu yok."
    marker = review_marker(head_sha) if head_sha else REVIEW_MARKER
    return (f"{config.github.bot_marker}\n"
            f"## GHeimdall Review\n\n"
            f"<sub>Engine: `{engine or 'bilinmiyor'}`</sub>\n\n"
            f"{marker}\n\n{body}")


def add_comment(repo: str, number: int, body: str, *, dry_run: bool = True) -> CommentResult:
    """Yeni yorum açar. Mevcut yorumlara dokunmaz."""
    if dry_run:
        return CommentResult("dry-run", detail=f"{repo}#{number} yeni yorum ({len(body)} karakter)")
    output = gh.run(["api", "-X", "POST", f"/repos/{repo}/issues/{number}/comments",
                     "-f", f"body={body}"])
    comment_id = _response_id(output)
    audit.append("comment_create", repo, number, {"comment_id": comment_id})
    return CommentResult("created", comment_id, f"{repo}#{number}")


def publish_review(repo: str, number: int, findings: str, config: Config, *,
                   engine: str = "", head_sha: str = "",
                   dry_run: bool = True) -> CommentResult:
    """Review bulgularını **yeni** yorum olarak yazar.

    Yapışkan değil: her koşum ayrı yorum. Review geçmişi PR'da kalmalı —
    hangi bulgunun ne zaman çıktığı ve neyin düzeltildiği görünsün.
    (Gate raporu tersine yapışkandır; o an geçerli durumu gösterir.)

    Motorun prompt'undaki bir sırrı geri yazma ihtimaline karşı çıktı önce
    taranır — sır bulunursa hiçbir şey yayımlanmaz.
    """
    leaks = guard.scan_secrets(findings)
    if leaks:
        names = ", ".join(sorted({name for name, _ in leaks}))
        return CommentResult("skipped", detail=f"motor ciktisinda sir deseni: {names}")

    return add_comment(repo, number, render_review(findings, config, engine=engine,
                                                   head_sha=head_sha),
                       dry_run=dry_run)


def publish_revision_response(repo: str, number: int, review_comment_id: int | None,
                              config: Config, *, dry_run: bool = True) -> CommentResult:
    reference = f" Review comment ID: {review_comment_id}." if review_comment_id else ""
    body = f"{config.github.bot_marker} revision\n\nFindings addressed in a new commit.{reference}"
    return add_comment(repo, number, body, dry_run=dry_run)


def set_labels(repo: str, number: int, labels: list[str], *,
               dry_run: bool = True) -> str:
    """Etiket kümesini olduğu gibi yazar."""
    if dry_run:
        return f"[dry-run] {repo}#{number} etiketler: {', '.join(labels) or '-'}"
    issue = gh.api(f"/repos/{repo}/issues/{number}") or {}
    previous = [item.get("name", "") for item in issue.get("labels", [])]
    args = ["api", "-X", "PUT", f"/repos/{repo}/issues/{number}/labels"]
    for label in labels:
        args += ["-f", f"labels[]={label}"]
    gh.run(args)
    audit.append("label_set", repo, number, {"previous": previous, "labels": labels})
    return f"{repo}#{number} etiketler: {', '.join(labels) or '-'}"


def add_label(repo: str, number: int, label: str, *, dry_run: bool = True) -> str:
    """Tek etiket ekler, mevcutları korur."""
    if dry_run:
        return f"[dry-run] {repo}#{number} +{label}"
    issue = gh.api(f"/repos/{repo}/issues/{number}") or {}
    previous = [item.get("name", "") for item in issue.get("labels", [])]
    gh.run(["api", "-X", "POST", f"/repos/{repo}/issues/{number}/labels",
            "-f", f"labels[]={label}"])
    audit.append("label_set", repo, number,
                 {"previous": previous, "labels": [*previous, label]})
    return f"{repo}#{number} +{label}"


def commit_changes(tree: Worktree, message: str, *, dry_run: bool = True) -> str:
    """Worktree değişikliklerini dosya dosya stage edip commit'ler."""
    if dry_run:
        return f"[dry-run] {tree.branch} commit: {message}"

    paths = _changed_files(tree)
    if not paths:
        raise RuntimeError("commit edilecek degisiklik yok")
    for path in paths:
        verdict = guard.check_write(path, tree.path)
        if not verdict:
            raise RuntimeError(f"commit reddedildi: {verdict.reason}: {verdict.detail}")
        command = ["git", "add", "--", path]
        if not guard.check_command(command):
            raise RuntimeError(f"commit reddedildi: git add {path}")
        tree.git("add", "--", path)

    command = ["git", "commit", "-m", message]
    verdict = guard.check_command(command)
    if not verdict:
        raise RuntimeError(f"commit reddedildi: {verdict.reason}")
    tree.git("commit", "-m", message)
    sha = tree.git("rev-parse", "HEAD").strip()
    audit.append("commit", tree.repo, None,
                 {"sha": sha, "branch": tree.branch, "message": message})
    return f"{tree.branch} commit: {message}"


def push_branch(tree: Worktree, *, dry_run: bool = True) -> str:
    """Yalnızca agent branch'ini origin'e push eder."""
    if not tree.branch.startswith("agent/"):
        raise RuntimeError(f"push reddedildi: agent branch'i degil: {tree.branch}")
    if dry_run:
        return f"[dry-run] push -u origin {tree.branch}"

    command = ["git", "push", "-u", "origin", tree.branch]
    verdict = guard.check_command(command)
    if not verdict:
        raise RuntimeError(f"push reddedildi: {verdict.reason}")
    tree.git("push", "-u", "origin", tree.branch)
    repo = getattr(tree, "repo", "")
    audit.append("push", repo, None,
                 {"sha": audit.latest_sha(repo, tree.branch), "branch": tree.branch})
    return f"push -u origin {tree.branch}"


def push_existing_branch(tree: Worktree, *, dry_run: bool = True) -> str:
    """Push detached revision commit to existing PR branch without rewriting history."""
    if dry_run:
        return f"[dry-run] push origin HEAD:{tree.branch}"
    command = ["git", "push", "origin", f"HEAD:{tree.branch}"]
    verdict = guard.check_command(command)
    if not verdict:
        raise RuntimeError(f"push reddedildi: {verdict.reason}")
    tree.git("push", "origin", f"HEAD:{tree.branch}")
    repo = getattr(tree, "repo", "")
    audit.append("push", repo, None,
                 {"sha": audit.latest_sha(repo, tree.branch), "branch": tree.branch})
    return f"push origin HEAD:{tree.branch}"


def create_draft_pr(repo: str, number: int, branch: str, title: str, *,
                    body: str = "", dry_run: bool = True) -> str:
    """Issue'yu kapatacak draft PR açar."""
    if not branch.startswith("agent/"):
        raise RuntimeError(f"PR reddedildi: agent branch'i degil: {branch}")
    closing = f"Closes #{number}"
    pr_body = f"{body.strip()}\n\n{closing}".strip() if body.strip() else closing
    if dry_run:
        return f"[dry-run] draft PR {repo} <- {branch}: {title} ({closing})"

    command = ["gh", "pr", "create", "--draft", "--repo", repo,
               "--head", branch, "--title", title, "--body", pr_body]
    verdict = guard.check_command(command)
    if not verdict:
        raise RuntimeError(f"PR reddedildi: {verdict.reason}")
    output = gh.run(command[1:]).strip()
    pr = _pr_number(output)
    audit.append("pr_create", repo, number, {"branch": branch, "pr": pr})
    return output or f"draft PR acildi: {repo} <- {branch}"


def _response_id(output: str) -> int | None:
    try:
        return int(json.loads(output).get("id"))
    except (AttributeError, TypeError, ValueError, json.JSONDecodeError):
        return None


def _pr_number(output: str) -> int | None:
    match = re.search(r"/pull/(\d+)(?:\D|$)", output or "")
    return int(match.group(1)) if match else None


def _changed_files(tree: Worktree) -> list[str]:
    """Porcelain -z çıktısından stage edilmesi gereken yolları çıkarır."""
    entries = tree.git("status", "--porcelain", "-z").split("\0")
    paths: list[str] = []
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if not entry:
            continue
        status = entry[:2]
        paths.append(entry[3:])
        if "R" in status or "C" in status:
            if index < len(entries) and entries[index]:
                paths.append(entries[index])
                index += 1
    return list(dict.fromkeys(path for path in paths if Path(path).name))
