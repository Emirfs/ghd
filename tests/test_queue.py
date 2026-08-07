from __future__ import annotations

from pathlib import Path

import pytest

from ghd import queue


@pytest.fixture
def conn(tmp_path: Path):
    with queue.session(tmp_path / "state.sqlite") as connection:
        yield connection


def job(number: int = 1, updated_at: str = "2026-08-07T10:00:00Z",
        job_type: str = "implement") -> queue.Job:
    return queue.Job(
        repo="Emirfs/ghd", number=number, job_type=job_type,
        updated_at=updated_at, title="test", url="https://example.invalid",
    )


class TestEventHash:
    def test_same_event_same_hash(self):
        assert job().event_hash == job().event_hash

    def test_updated_at_changes_hash(self):
        assert job().event_hash != job(updated_at="2026-08-07T11:00:00Z").event_hash

    def test_job_type_changes_hash(self):
        assert job().event_hash != job(job_type="review").event_hash


class TestEnqueue:
    def test_first_enqueue_returns_id(self, conn):
        assert queue.enqueue(conn, job()) is not None

    def test_second_enqueue_is_deduped(self, conn):
        queue.enqueue(conn, job())
        assert queue.enqueue(conn, job()) is None
        assert len(queue.pending(conn)) == 1

    def test_new_updated_at_creates_new_job(self, conn):
        queue.enqueue(conn, job())
        assert queue.enqueue(conn, job(updated_at="2026-08-07T12:00:00Z")) is not None
        assert len(queue.pending(conn)) == 2

    def test_dedupe_survives_after_job_is_done(self, conn):
        job_id = queue.enqueue(conn, job())
        queue.finish(conn, job_id, "bitti")
        # Is kuyruktan cikti ama olay gorulmus sayilir — tekrar is uretmemeli.
        assert queue.enqueue(conn, job()) is None

    def test_enqueue_all_returns_only_new(self, conn):
        added = queue.enqueue_all(conn, [job(), job(), job(number=2)])
        assert len(added) == 2

    def test_payload_round_trips(self, conn):
        item = job()
        item.payload = {"reason": "govde eksik"}
        queue.enqueue(conn, item)
        assert queue.pending(conn)[0].payload == {"reason": "govde eksik"}


class TestClaim:
    def test_claim_marks_running(self, conn):
        queue.enqueue(conn, job())
        claimed = queue.claim(conn)
        assert claimed is not None
        assert claimed.status == queue.STATUS_RUNNING
        assert claimed.attempts == 1

    def test_claim_returns_none_when_empty(self, conn):
        assert queue.claim(conn) is None

    def test_running_job_is_not_reclaimed(self, conn):
        queue.enqueue(conn, job())
        queue.claim(conn)
        assert queue.claim(conn) is None

    def test_attempt_limit_blocks_job(self, conn):
        job_id = queue.enqueue(conn, job())
        queue.claim(conn)
        # Basarisiz kosum isi kuyruga geri koyar; ikinci deneme hakki yok.
        conn.execute("UPDATE jobs SET status = ? WHERE id = ?", (queue.STATUS_QUEUED, job_id))
        conn.commit()
        assert queue.claim(conn) is None
        assert queue.counts(conn)[queue.STATUS_BLOCKED] == 1


class TestCounts:
    def test_counts_by_status(self, conn):
        first = queue.enqueue(conn, job())
        queue.enqueue(conn, job(number=2))
        queue.finish(conn, first)
        assert queue.counts(conn) == {queue.STATUS_DONE: 1, queue.STATUS_QUEUED: 1}
