"""İş tipi → motor eşlemesi ve koşum.

Şimdilik tek iş tipi uçtan uca bağlı: `review`. Diğer tipler motor katmanına
hazır ama kendi akışlarını bekliyor (`implement` worktree ister).

Prompt kurgusu tek yerde: kurallar + PR bağlamı + diff. Motorun ne göreceği
buradan okunur.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import engines, gh, publish
from .config import Config
from .queue import Job

# Kural dosyasi paketin disinda (repo kokunde) durur. Kurulu pakette bulunmaz;
# review kurallarsiz yapilmamali, o yuzden bulunamayinca is basarisiz olur.
RULES_RELATIVE = Path("rules") / "GITHUB-RULES.md"
RULES_SEARCH_PATHS = (
    Path(__file__).resolve().parents[2] / RULES_RELATIVE,   # src layout: repo koku
    Path(__file__).resolve().parent / RULES_RELATIVE,       # paket yanina kopyalanmissa
)

# Diff prompt'un yarisini gecmesin — kurallar ve baglam da sigmali.
MAX_DIFF_CHARS = 12_000

REVIEW_INSTRUCTIONS = """\
Sen bir kod inceleyicisisin. Asagidaki pull request'i incele.

Kurallar:
- Her bulgu tek satir: `dosya:satir: problem. duzeltme.`
- Ovgu yok, ozet yok, giris cumlesi yok.
- Sadece davranisi degistiren bulgulari yaz. Bicimlendirme ve stil notu yazma.
- Bulgu yoksa sadece "Bulgu yok." yaz.
- En fazla 15 bulgu; en ciddi olanlar once.
- Diff kirpilmis olabilir ve sadece degisen satirlari gosterir. Bir isim
  gorunmuyor diye "tanimlanmamis" deme — dosyanin gormedigin kismi var.
"""


@dataclass
class Outcome:
    job_type: str
    ok: bool
    detail: str = ""
    # Motorun urettigi metin. Prompt ayri alanda — ikisi karismasin.
    output: str = ""
    prompt: str = ""

    def __bool__(self) -> bool:
        return self.ok

    def __str__(self) -> str:
        return f"{self.job_type}: {'ok' if self.ok else 'HATA'} {self.detail}".strip()


def run_job(job: Job, config: Config, *, dry_run: bool = True) -> Outcome:
    """Kuyruktaki bir işi çalıştırır."""
    handler = HANDLERS.get(job.job_type)
    if handler is None:
        return Outcome(job.job_type, False, "bu is tipi icin akis yok")
    return handler(job, config, dry_run=dry_run)


def review_pull_request(repo: str, number: int, config: Config, *,
                        dry_run: bool = True) -> Outcome:
    """PR'ı motora inceletir ve bulguları yapışkan yorum olarak yazar."""
    try:
        engine = engines.for_job("review", config)
    except engines.EngineError as exc:
        return Outcome("review", False, str(exc))

    if find_rules(config) is None:
        return Outcome("review", False,
                       "kural dosyasi bulunamadi — review kurallarsiz yapilmaz")

    try:
        context = fetch_review_context(repo, number)
    except (gh.GhError, gh.GhNotFound) as exc:
        return Outcome("review", False, f"PR okunamadi: {exc}")

    prompt = build_review_prompt(context, config)
    result = engine.run(prompt, timeout_minutes=config.daemon.job_timeout_minutes,
                        dry_run=dry_run)
    if not result:
        suffix = " (dry-run)" if dry_run else ""
        return Outcome("review", False, f"{engine.name}: {result.reason}{suffix}",
                       prompt=prompt)

    if dry_run:
        return Outcome("review", True,
                       f"[dry-run] {engine.name} calisacakti, prompt {len(prompt)} karakter",
                       prompt=prompt)

    comment = publish.publish_review(repo, number, result.output, config,
                                     engine=engine.name, dry_run=False)
    if comment.action == "skipped":
        return Outcome("review", False, comment.detail, output=result.output, prompt=prompt)
    return Outcome("review", True, str(comment), output=result.output, prompt=prompt)


@dataclass
class ReviewContext:
    repo: str
    number: int
    title: str
    body: str
    diff: str
    author: str = ""
    project_context: str = ""


def fetch_review_context(repo: str, number: int) -> ReviewContext:
    """Motorun göreceği her şeyi tek yerde toplar."""
    pull = gh.api(f"/repos/{repo}/pulls/{number}") or {}
    diff = gh.run(["pr", "diff", str(number), "--repo", repo])
    return ReviewContext(
        repo=repo,
        number=number,
        title=pull.get("title", ""),
        body=pull.get("body") or "",
        diff=diff,
        author=(pull.get("user") or {}).get("login", ""),
        project_context=_fetch_project_context(repo),
    )


def build_review_prompt(context: ReviewContext, config: Config | None = None) -> str:
    """Kurallar + PR bağlamı + diff."""
    diff = context.diff
    if len(diff) > MAX_DIFF_CHARS:
        dropped = len(diff) - MAX_DIFF_CHARS
        diff = (f"{diff[:MAX_DIFF_CHARS]}\n\n"
                f"[... {dropped} karakter kirpildi — diff burada bitmiyor ...]")

    parts = [REVIEW_INSTRUCTIONS, f"## Repo kurallari\n\n{_read_rules(config)}"]
    if context.project_context:
        parts.append(f"## Proje baglami\n\n{context.project_context}")
    parts.append(
        f"## Pull request\n\n{context.repo}#{context.number} — {context.title}\n\n"
        f"{context.body.strip() or '(aciklama yok)'}"
    )
    parts.append(f"## Diff\n\n```diff\n{diff}\n```")
    return "\n\n".join(parts)


def find_rules(config: Config | None = None) -> Path | None:
    """Kural dosyasını arar: config → repo kökü → paket yanı."""
    candidates = []
    if config is not None and config.rules_path is not None:
        candidates.append(config.rules_path)
    if config is not None and config.source is not None:
        candidates.append(config.source.parent / RULES_RELATIVE)
    candidates.extend(RULES_SEARCH_PATHS)

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _read_rules(config: Config | None = None) -> str:
    path = find_rules(config)
    if path is None:
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _fetch_project_context(repo: str) -> str:
    """Repo'nun kendi `CONTEXT.md`'si — varsa motora bağlam olur."""
    try:
        raw = gh.run(["api", f"/repos/{repo}/contents/CONTEXT.md",
                      "-H", "Accept: application/vnd.github.raw"])
    except (gh.GhError, gh.GhNotFound):
        return ""
    return raw.strip()[:4_000]


def _handle_review(job: Job, config: Config, *, dry_run: bool) -> Outcome:
    return review_pull_request(job.repo, job.number, config, dry_run=dry_run)


HANDLERS = {
    "review": _handle_review,
}


def supported() -> tuple[str, ...]:
    """Şu an uçtan uca koşabilen iş tipleri."""
    return tuple(HANDLERS)
