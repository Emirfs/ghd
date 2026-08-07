"""sqlite iş kuyruğu + döngü kırıcı.

`~/.ghd/state.sqlite` — repoya girmez.

İki tablo:
- `seen_events`: görülen her olayın hash'i. Aynı olay ikinci kez iş üretmez.
- `jobs`: kuyruk. Bir iş başına tek deneme; başarısızsa `blocked`.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

# Is basina tek deneme — dongu kirici. Basarisiz is elle geri alinir.
MAX_ATTEMPTS = 1

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_DONE = "done"
STATUS_BLOCKED = "blocked"

SCHEMA = """
CREATE TABLE IF NOT EXISTS seen_events (
    event_hash TEXT PRIMARY KEY,
    repo       TEXT NOT NULL,
    number     INTEGER NOT NULL,
    job_type   TEXT NOT NULL,
    seen_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    event_hash        TEXT NOT NULL UNIQUE,
    repo              TEXT NOT NULL,
    number            INTEGER NOT NULL,
    job_type          TEXT NOT NULL,
    engine            TEXT,
    title             TEXT NOT NULL DEFAULT '',
    url               TEXT NOT NULL DEFAULT '',
    payload           TEXT NOT NULL DEFAULT '{}',
    status            TEXT NOT NULL DEFAULT 'queued',
    attempts          INTEGER NOT NULL DEFAULT 0,
    note              TEXT NOT NULL DEFAULT '',
    source_updated_at TEXT NOT NULL DEFAULT '',
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS jobs_status_idx ON jobs (status, id);
"""


@dataclass
class Job:
    repo: str
    number: int
    job_type: str
    updated_at: str
    title: str = ""
    url: str = ""
    engine: str | None = None
    payload: dict[str, Any] | None = None
    id: int | None = None
    status: str = STATUS_QUEUED
    attempts: int = 0
    note: str = ""

    @property
    def event_hash(self) -> str:
        return event_hash(self.repo, self.number, self.updated_at, self.job_type)

    def __str__(self) -> str:
        engine = self.engine or "-"
        return f"{self.repo}#{self.number} {self.job_type} -> {engine}"


def event_hash(repo: str, number: int, updated_at: str, job_type: str) -> str:
    """Döngü kırıcı anahtarı: aynı olay + aynı iş tipi = aynı hash."""
    raw = f"{repo}|{number}|{updated_at}|{job_type}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: Path) -> sqlite3.Connection:
    """Bağlantı açar, şemayı garanti eder."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


@contextmanager
def session(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Bağlantıyı açar ve çıkışta kapatır."""
    conn = connect(db_path)
    try:
        yield conn
    finally:
        conn.close()


def seen(conn: sqlite3.Connection, job: Job) -> bool:
    row = conn.execute(
        "SELECT 1 FROM seen_events WHERE event_hash = ?", (job.event_hash,)
    ).fetchone()
    return row is not None


def mark_seen(conn: sqlite3.Connection, job: Job) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO seen_events (event_hash, repo, number, job_type, seen_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (job.event_hash, job.repo, job.number, job.job_type, _now()),
    )


def enqueue(conn: sqlite3.Connection, job: Job) -> int | None:
    """İşi kuyruğa yazar. Olay daha önce görüldüyse `None` döner."""
    if seen(conn, job):
        return None

    now = _now()
    cursor = conn.execute(
        "INSERT OR IGNORE INTO jobs"
        " (event_hash, repo, number, job_type, engine, title, url, payload, status,"
        "  attempts, note, source_updated_at, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '', ?, ?, ?)",
        (
            job.event_hash, job.repo, job.number, job.job_type, job.engine,
            job.title, job.url, json.dumps(job.payload or {}, ensure_ascii=False),
            STATUS_QUEUED, job.updated_at, now, now,
        ),
    )
    mark_seen(conn, job)
    conn.commit()
    if cursor.rowcount == 0:
        return None
    job.id = cursor.lastrowid
    return cursor.lastrowid


def enqueue_all(conn: sqlite3.Connection, jobs: Iterable[Job]) -> list[Job]:
    """Yeni olan işleri kuyruğa yazar, yazılanları döner."""
    added: list[Job] = []
    for job in jobs:
        if enqueue(conn, job) is not None:
            added.append(job)
    return added


def pending(conn: sqlite3.Connection, limit: int = 50) -> list[Job]:
    rows = conn.execute(
        "SELECT * FROM jobs WHERE status = ? ORDER BY id LIMIT ?",
        (STATUS_QUEUED, limit),
    ).fetchall()
    return [_row_to_job(row) for row in rows]


def claim(conn: sqlite3.Connection) -> Job | None:
    """Sıradaki işi `running` yapar ve döner. Deneme hakkı bitmişse `blocked` yazar."""
    row = conn.execute(
        "SELECT * FROM jobs WHERE status = ? ORDER BY id LIMIT 1", (STATUS_QUEUED,)
    ).fetchone()
    if row is None:
        return None

    job = _row_to_job(row)
    if job.attempts >= MAX_ATTEMPTS:
        block(conn, job.id, "deneme hakki bitti")
        return None

    conn.execute(
        "UPDATE jobs SET status = ?, attempts = attempts + 1, updated_at = ? WHERE id = ?",
        (STATUS_RUNNING, _now(), job.id),
    )
    conn.commit()
    job.status = STATUS_RUNNING
    job.attempts += 1
    return job


def finish(conn: sqlite3.Connection, job_id: int | None, note: str = "") -> None:
    _set_status(conn, job_id, STATUS_DONE, note)


def block(conn: sqlite3.Connection, job_id: int | None, note: str) -> None:
    _set_status(conn, job_id, STATUS_BLOCKED, note)


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status").fetchall()
    return {row["status"]: row["n"] for row in rows}


def _set_status(conn: sqlite3.Connection, job_id: int | None, status: str, note: str) -> None:
    if job_id is None:
        return
    conn.execute(
        "UPDATE jobs SET status = ?, note = ?, updated_at = ? WHERE id = ?",
        (status, note, _now(), job_id),
    )
    conn.commit()


def _row_to_job(row: sqlite3.Row) -> Job:
    job = Job(
        repo=row["repo"],
        number=row["number"],
        job_type=row["job_type"],
        updated_at=row["source_updated_at"],
        title=row["title"],
        url=row["url"],
        engine=row["engine"],
        payload=json.loads(row["payload"] or "{}"),
        id=row["id"],
        status=row["status"],
        attempts=row["attempts"],
        note=row["note"],
    )
    return job
