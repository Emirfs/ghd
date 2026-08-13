"""Poll, queue, and dispatch jobs in a daemon loop.

Jobs run sequentially, so the configured maximum is a per-cycle work cap and
the same repo/number can never overlap. Unsupported jobs are explicitly
blocked; leaving one queued would prevent later supported jobs from running.
"""

from __future__ import annotations

import sys
import time

from . import dispatch, poll, publish, queue
from .config import Config


def _block(conn, job: queue.Job, note: str, *, dry_run: bool) -> None:
    queue.block(conn, job.id, note)
    try:
        publish.add_label(job.repo, job.number, "agent:blocked", dry_run=dry_run)
    except Exception:
        pass


def run_cycle(config: Config, *, dry_run: bool = False) -> int:
    """Poll once and process at most the configured number of jobs."""
    if config.daemon.stop_path.exists():
        return 0

    jobs = poll.poll(config)
    processed = 0
    supported = set(dispatch.supported())

    with queue.session(config.daemon.db_path) as conn:
        queue.enqueue_all(conn, jobs)

        for _ in range(max(0, config.daemon.max_concurrent_jobs)):
            if config.daemon.stop_path.exists():
                break

            job = queue.claim(conn)
            if job is None:
                break
            processed += 1

            try:
                if job.job_type not in supported:
                    _block(conn, job, "bu is tipi icin akis yok", dry_run=dry_run)
                    continue

                outcome = dispatch.run_job(job, config, dry_run=dry_run)
                if outcome.ok:
                    queue.finish(conn, job.id, outcome.detail)
                    continue

                _block(conn, job, outcome.detail, dry_run=dry_run)
            except KeyboardInterrupt:
                queue.block(conn, job.id, "daemon kullanici tarafindan durduruldu")
                raise
            except Exception as exc:
                _block(conn, job, f"{type(exc).__name__}: {exc}", dry_run=dry_run)

    return processed


def run(config: Config, *, once: bool = False, dry_run: bool = False) -> int:
    """Run until STOP, Ctrl+C, or one completed cycle when requested."""
    try:
        while not config.daemon.stop_path.exists():
            try:
                run_cycle(config, dry_run=dry_run)
            except Exception as exc:
                if once:
                    raise
                print(
                    f"daemon cycle failed; retrying: {type(exc).__name__}: {exc}",
                    file=sys.stderr,
                    flush=True,
                )
            if once:
                break
            time.sleep(config.daemon.poll_interval_seconds)
    except KeyboardInterrupt:
        return 0
    return 0
