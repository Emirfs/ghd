"""GitHub'ı tarar, iş üretir.

Tek `gh api /search/issues` sorgusuyla tüm izlenen repolar birden taranır —
repo başına ayrı istek 5000/saat limitini gereksiz yer.

İş türetme saf fonksiyondur (`derive_jobs`); ağ erişimi `collect_events`de.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from . import gh
from .config import Config
from .queue import Job

# Tetikleyici etiketler ve is tipleri. Kaynak: docs plani, Faz 2 tablosu.
LABEL_GO = "agent:go"
LABEL_WORKING = "agent:working"
LABEL_DONE = "agent:done"
LABEL_BLOCKED = "agent:blocked"

# Ajanin uzerinde calistigi ya da durdugu isler yeniden kuyruga girmez.
TERMINAL_LABELS = (LABEL_WORKING, LABEL_BLOCKED)

JOB_IMPLEMENT = "implement"
JOB_TRIAGE = "triage"
JOB_LABEL = "label"
JOB_REVIEW = "review"
JOB_FIX_CI = "fix_ci"
JOB_DOCS_SYNC = "docs_sync"

# Yorumdaki `/agent <komut>` -> is tipi.
COMMAND_JOBS: dict[str, str] = {
    "go": JOB_IMPLEMENT,
    "implement": JOB_IMPLEMENT,
    "revize": JOB_IMPLEMENT,
    "review": JOB_REVIEW,
    "triage": JOB_TRIAGE,
    "label": JOB_LABEL,
    "docs": JOB_DOCS_SYNC,
}

COMMAND_RE = re.compile(r"^\s*/agent\s+([a-z-]+)", re.IGNORECASE | re.MULTILINE)

# Bir issue'nun sablonlu sayilmasi icin gereken en az govde uzunlugu.
MIN_BODY_CHARS = 40


@dataclass
class Event:
    """`/search/issues` sonucundan süzülmüş tek olay."""

    repo: str
    number: int
    updated_at: str
    title: str = ""
    url: str = ""
    body: str = ""
    author: str = ""
    labels: tuple[str, ...] = ()
    is_pull_request: bool = False
    draft: bool = False
    # Yorumlar ayri cekilir; poll bunlari opsiyonel doldurur.
    comments: tuple[dict[str, Any], ...] = ()
    # PR'a ait CI durumu: "success" / "failure" / "pending" / ""
    ci_state: str = ""
    has_review: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


def build_query(config: Config) -> str:
    """Tüm izlenen repolar için tek arama sorgusu."""
    repos = " ".join(f"repo:{config.github.full_name(r)}" for r in config.github.repos)
    return f"{repos} is:open".strip()


def is_bot_actor(author: str, body: str, config: Config) -> bool:
    """Ajanın kendi ürettiği içerik mi — döngü kırıcının ilk katmanı."""
    if author and author.lower() != config.github.owner.lower():
        return False
    return body.lstrip().startswith(config.github.bot_marker)


def parse_command(body: str) -> str | None:
    """`/agent <komut>` yorumundan iş tipini çıkarır."""
    match = COMMAND_RE.search(body or "")
    if match is None:
        return None
    return COMMAND_JOBS.get(match.group(1).lower())


def needs_triage(event: Event) -> bool:
    """Gövdesi boş ya da çok kısa issue — şablonsuz sayılır."""
    return not event.is_pull_request and len((event.body or "").strip()) < MIN_BODY_CHARS


def derive_jobs(event: Event, config: Config) -> list[Job]:
    """Bir olaydan üretilecek işler. Saf fonksiyon — ağ erişimi yok."""
    if any(label in event.labels for label in TERMINAL_LABELS):
        return []

    jobs: list[Job] = []

    def add(job_type: str, updated_at: str | None = None, **payload: Any) -> None:
        jobs.append(Job(
            repo=event.repo,
            number=event.number,
            job_type=job_type,
            updated_at=updated_at or event.updated_at,
            title=event.title,
            url=event.url,
            engine=config.engine_for(job_type),
            payload=payload or None,
        ))

    # Yorum komutlari her sey icin gecerli; bot kendi yorumunu gormezden gelir.
    for comment in event.comments:
        author = comment.get("user", {}).get("login", "")
        body = comment.get("body", "") or ""
        if is_bot_actor(author, body, config):
            continue
        job_type = parse_command(body)
        if job_type is not None:
            add(job_type, updated_at=comment.get("updated_at") or comment.get("created_at"),
                comment_id=comment.get("id"), command_body=body.strip()[:500])

    if event.is_pull_request:
        if event.ci_state == "failure":
            add(JOB_FIX_CI, ci_state=event.ci_state)
        if not event.has_review and not event.draft:
            add(JOB_REVIEW)
        return jobs

    if LABEL_GO in event.labels:
        add(JOB_IMPLEMENT)
        return jobs

    if needs_triage(event):
        add(JOB_TRIAGE, reason="govde eksik ya da cok kisa")
    if not event.labels:
        add(JOB_LABEL)

    return jobs


def event_from_search_item(item: dict[str, Any]) -> Event:
    """`/search/issues` öğesini `Event`e çevirir."""
    url = item.get("html_url", "")
    return Event(
        repo=_repo_from_url(url) or _repo_from_api_url(item.get("repository_url", "")),
        number=int(item.get("number", 0)),
        updated_at=item.get("updated_at", ""),
        title=item.get("title", ""),
        url=url,
        body=item.get("body") or "",
        author=(item.get("user") or {}).get("login", ""),
        labels=tuple(label.get("name", "") for label in item.get("labels", [])),
        is_pull_request="pull_request" in item,
        draft=bool((item.get("pull_request") or {}).get("draft", item.get("draft", False))),
    )


def collect_events(config: Config, *, limit: int = 100,
                   with_comments: bool = True) -> list[Event]:
    """GitHub'ı tarar. Ağ erişimi burada."""
    if not config.github.repos:
        return []

    items = gh.search_issues(build_query(config), limit=limit)
    events = [event_from_search_item(item) for item in items]

    for event in events:
        if with_comments and not is_bot_actor(event.author, event.body, config):
            event.comments = tuple(_fetch_comments(event))
        if event.is_pull_request:
            event.ci_state = _fetch_ci_state(event)
            event.has_review = _has_review(event)
    return events


def poll(config: Config, *, limit: int = 100) -> list[Job]:
    """Tara ve üretilecek işleri döner. Kuyruğa yazmaz — çağıran yazar."""
    jobs: list[Job] = []
    for event in collect_events(config, limit=limit):
        if is_bot_actor(event.author, event.body, config):
            continue
        jobs.extend(derive_jobs(event, config))
    return dedupe(jobs)


def dedupe(jobs: Iterable[Job]) -> list[Job]:
    """Aynı hash'li işleri tek koşum içinde teke indirir."""
    seen: set[str] = set()
    unique: list[Job] = []
    for job in jobs:
        key = job.event_hash
        if key in seen:
            continue
        seen.add(key)
        unique.append(job)
    return unique


def _fetch_comments(event: Event) -> list[dict[str, Any]]:
    try:
        data = gh.api(f"/repos/{event.repo}/issues/{event.number}/comments")
    except (gh.GhError, gh.GhNotFound):
        return []
    return data if isinstance(data, list) else []


def _fetch_ci_state(event: Event) -> str:
    try:
        pr = gh.api(f"/repos/{event.repo}/pulls/{event.number}")
        sha = (pr or {}).get("head", {}).get("sha", "")
        if not sha:
            return ""
        status = gh.api(f"/repos/{event.repo}/commits/{sha}/status")
    except (gh.GhError, gh.GhNotFound):
        return ""
    return (status or {}).get("state", "")


def _has_review(event: Event) -> bool:
    try:
        reviews = gh.api(f"/repos/{event.repo}/pulls/{event.number}/reviews")
    except (gh.GhError, gh.GhNotFound):
        return True  # bilinmiyorsa is uretme
    return bool(reviews)


def _repo_from_url(html_url: str) -> str:
    parts = html_url.split("/")
    if len(parts) >= 5 and parts[2].endswith("github.com"):
        return f"{parts[3]}/{parts[4]}"
    return ""


def _repo_from_api_url(api_url: str) -> str:
    parts = api_url.rstrip("/").split("/")
    if len(parts) >= 2:
        return f"{parts[-2]}/{parts[-1]}"
    return ""
