from __future__ import annotations

from pathlib import Path

from ghd import cli, daemon, dispatch, queue
from ghd.config import Config, DaemonConfig
from ghd.queue import Job


def config(tmp_path: Path, *, maximum: int = 2) -> Config:
    return Config(daemon=DaemonConfig(
        state_dir=tmp_path,
        poll_interval_seconds=0,
        max_concurrent_jobs=maximum,
    ))


def job(number: int, job_type: str = "review") -> Job:
    return Job(repo="Emirfs/ghd", number=number, job_type=job_type,
               updated_at=f"2026-08-07T10:00:{number:02d}Z")


def statuses(cfg: Config) -> dict[str, int]:
    with queue.session(cfg.daemon.db_path) as conn:
        return queue.counts(conn)


def test_stop_is_checked_before_poll_or_queue_work(tmp_path, monkeypatch):
    cfg = config(tmp_path)
    cfg.daemon.stop_path.touch()
    monkeypatch.setattr(daemon.poll, "poll", lambda unused: (_ for _ in ()).throw(
        AssertionError("poll called")))

    assert daemon.run(cfg, once=True) == 0
    assert not cfg.daemon.db_path.exists()


def test_cycle_polls_enqueues_and_obeys_job_cap(tmp_path, monkeypatch):
    cfg = config(tmp_path, maximum=2)
    monkeypatch.setattr(daemon.poll, "poll", lambda unused: [job(1), job(2), job(3)])
    calls = []

    def run_job(item, unused, *, dry_run):
        calls.append((item.number, dry_run))
        return dispatch.Outcome(item.job_type, True, "bitti")

    monkeypatch.setattr(daemon.dispatch, "run_job", run_job)

    assert daemon.run_cycle(cfg) == 2
    assert calls == [(1, False), (2, False)]
    assert statuses(cfg) == {queue.STATUS_DONE: 2, queue.STATUS_QUEUED: 1}


def test_unsupported_job_is_blocked_without_stopping_cycle(tmp_path, monkeypatch):
    cfg = config(tmp_path)
    monkeypatch.setattr(daemon.poll, "poll",
                        lambda unused: [job(1, "triage"), job(2)])
    calls = []
    labels = []
    monkeypatch.setattr(daemon.dispatch, "run_job", lambda item, unused, *, dry_run:
                        calls.append(item.number) or dispatch.Outcome("review", True))
    monkeypatch.setattr(daemon.publish, "add_label",
                        lambda repo, number, label, *, dry_run:
                        labels.append((number, label)))

    daemon.run_cycle(cfg)

    assert calls == [2]
    assert labels == [(1, "agent:blocked")]
    assert statuses(cfg) == {queue.STATUS_BLOCKED: 1, queue.STATUS_DONE: 1}


def test_failure_is_blocked_and_labelled(tmp_path, monkeypatch):
    cfg = config(tmp_path)
    monkeypatch.setattr(daemon.poll, "poll", lambda unused: [job(1)])
    monkeypatch.setattr(daemon.dispatch, "run_job",
                        lambda *args, **kwargs: dispatch.Outcome("review", False, "motor dustu"))
    labels = []
    monkeypatch.setattr(daemon.publish, "add_label",
                        lambda repo, number, label, *, dry_run:
                        labels.append((repo, number, label, dry_run)))

    daemon.run_cycle(cfg)

    assert statuses(cfg) == {queue.STATUS_BLOCKED: 1}
    assert labels == [("Emirfs/ghd", 1, "agent:blocked", False)]


def test_dry_run_reaches_dispatch_and_makes_no_github_write(tmp_path, monkeypatch):
    cfg = config(tmp_path)
    monkeypatch.setattr(daemon.poll, "poll", lambda unused: [job(1)])
    dry_runs = []

    def run_job(item, unused, *, dry_run):
        dry_runs.append(dry_run)
        return dispatch.Outcome("review", False, "dry-run hata")

    monkeypatch.setattr(daemon.dispatch, "run_job", run_job)
    monkeypatch.setattr(daemon.publish, "add_label",
                        lambda repo, number, label, *, dry_run: dry_runs.append(dry_run))

    daemon.run_cycle(cfg, dry_run=True)

    assert dry_runs == [True, True]
    assert statuses(cfg) == {queue.STATUS_BLOCKED: 1}


def test_ctrl_c_blocks_claimed_job_and_exits_cleanly(tmp_path, monkeypatch):
    cfg = config(tmp_path)
    monkeypatch.setattr(daemon.poll, "poll", lambda unused: [job(1)])
    monkeypatch.setattr(daemon.dispatch, "run_job",
                        lambda *args, **kwargs: (_ for _ in ()).throw(KeyboardInterrupt))

    assert daemon.run(cfg, once=True) == 0
    assert statuses(cfg) == {queue.STATUS_BLOCKED: 1}


def test_daemon_retries_cycle_error_in_continuous_mode(tmp_path, monkeypatch, capsys):
    cfg = config(tmp_path)
    calls = 0

    def run_cycle(unused, *, dry_run):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("network unavailable")
        cfg.daemon.stop_path.touch()
        return 0

    monkeypatch.setattr(daemon, "run_cycle", run_cycle)

    assert daemon.run(cfg) == 0
    assert calls == 2
    assert "network unavailable" in capsys.readouterr().err


def test_once_propagates_cycle_error(tmp_path, monkeypatch):
    cfg = config(tmp_path)
    monkeypatch.setattr(daemon, "run_cycle", lambda *args, **kwargs: (_ for _ in ()).throw(
        RuntimeError("network unavailable")))

    try:
        daemon.run(cfg, once=True)
    except RuntimeError as exc:
        assert str(exc) == "network unavailable"
    else:
        raise AssertionError("cycle error was swallowed")


def test_cli_daemon_forwards_flags(tmp_path, monkeypatch):
    cfg = config(tmp_path)
    seen = {}
    monkeypatch.setattr(cli, "_load_config", lambda args: cfg)
    monkeypatch.setattr(cli.daemon_mod, "run",
                        lambda actual, *, once, dry_run:
                        seen.update(config=actual, once=once, dry_run=dry_run) or 0)

    assert cli.main(["daemon", "--once", "--dry-run"]) == 0
    assert seen == {"config": cfg, "once": True, "dry_run": True}
