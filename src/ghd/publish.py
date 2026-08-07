"""GitHub'a yazan işlemler: yapışkan yorum, review, etiket.

Yapışkan yorum: gövdesi bir HTML işaretçisiyle başlayan tek yorum. Aynı
işaretçili yorum varsa yerinde güncellenir — her koşumda yeni yorum atılmaz.
`gate.py` de bu yardımcıyı kullanır.

Yazan her fonksiyon `dry_run` ile kapatılabilir ve varsayılan kapalıdır.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import gh, guard
from .config import Config

REVIEW_MARKER = "<!-- ghd:review -->"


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
        gh.run(["api", "-X", "POST", f"/repos/{repo}/issues/{number}/comments",
                "-f", f"body={body}"])
        return CommentResult("created", detail=f"{repo}#{number}")

    gh.run(["api", "-X", "PATCH", f"/repos/{repo}/issues/comments/{comment_id}",
            "-f", f"body={body}"])
    return CommentResult("updated", comment_id, f"{repo}#{number}")


def render_review(findings: str, config: Config, *, engine: str = "") -> str:
    """Motor çıktısını review yorumuna sarar.

    Gövde `bot_marker` ile başlar — `poll`'un döngü kırıcısı yorumun kendi
    işi olduğunu buradan anlar. İşaretçi ikinci satırda: yorumu ghd review'i
    olarak tanımaya yarar, yapışkanlık için değil.
    """
    body = (findings or "").strip() or "Bulgu yok."
    return (f"{config.github.bot_marker} review · motor: `{engine or 'bilinmiyor'}`\n"
            f"{REVIEW_MARKER}\n\n{body}")


def add_comment(repo: str, number: int, body: str, *, dry_run: bool = True) -> CommentResult:
    """Yeni yorum açar. Mevcut yorumlara dokunmaz."""
    if dry_run:
        return CommentResult("dry-run", detail=f"{repo}#{number} yeni yorum ({len(body)} karakter)")
    gh.run(["api", "-X", "POST", f"/repos/{repo}/issues/{number}/comments",
            "-f", f"body={body}"])
    return CommentResult("created", detail=f"{repo}#{number}")


def publish_review(repo: str, number: int, findings: str, config: Config, *,
                   engine: str = "", dry_run: bool = True) -> CommentResult:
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

    return add_comment(repo, number, render_review(findings, config, engine=engine),
                       dry_run=dry_run)


def set_labels(repo: str, number: int, labels: list[str], *,
               dry_run: bool = True) -> str:
    """Etiket kümesini olduğu gibi yazar."""
    if dry_run:
        return f"[dry-run] {repo}#{number} etiketler: {', '.join(labels) or '-'}"
    args = ["api", "-X", "PUT", f"/repos/{repo}/issues/{number}/labels"]
    for label in labels:
        args += ["-f", f"labels[]={label}"]
    gh.run(args)
    return f"{repo}#{number} etiketler: {', '.join(labels) or '-'}"


def add_label(repo: str, number: int, label: str, *, dry_run: bool = True) -> str:
    """Tek etiket ekler, mevcutları korur."""
    if dry_run:
        return f"[dry-run] {repo}#{number} +{label}"
    gh.run(["api", "-X", "POST", f"/repos/{repo}/issues/{number}/labels",
            "-f", f"labels[]={label}"])
    return f"{repo}#{number} +{label}"
