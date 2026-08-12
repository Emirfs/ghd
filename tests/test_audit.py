from __future__ import annotations

import json
import subprocess

import pytest

from ghd import audit
from ghd.config import Config, DaemonConfig
from ghd.engines.base import EngineResult


def add(path, action="comment_create", **detail):
    return audit.append(action, "Emirfs/ghd", 13, detail, path=path)


def test_append_only_100_records(tmp_path):
    path = tmp_path / "audit.jsonl"
    lines = []
    for index in range(100):
        add(path, index=index)
        current = path.read_text(encoding="utf-8").splitlines()
        assert current[:len(lines)] == lines
        lines = current
    assert len(lines) == 100
    assert len({json.loads(line)["id"] for line in lines}) == 100


def test_broken_line_is_skipped(tmp_path):
    path = tmp_path / "audit.jsonl"
    first = add(path)
    with path.open("a", encoding="utf-8") as handle:
        handle.write('{"half":')
    second = add(path, action="label_set")
    assert [entry.id for entry in audit.read(path=path)] == [first.id, second.id]


def test_filters_and_limit(tmp_path):
    path = tmp_path / "audit.jsonl"
    add(path, action="comment_create")
    wanted = add(path, action="label_set")
    add(path, action="label_set")
    assert audit.read(path=path, action="label_set", limit=1)[0].id != wanted.id
    assert audit.read(path=path, repo="other/repo") == []


def test_unknown_id_is_clean_error(tmp_path):
    with pytest.raises(audit.AuditError, match="bulunamadi"):
        audit.undo("missing", path=tmp_path / "audit.jsonl")


def test_dry_run_writes_nothing(tmp_path, monkeypatch):
    path = tmp_path / "audit.jsonl"
    entry = add(path, comment_id=8)
    before = path.read_bytes()
    monkeypatch.setattr(audit.gh, "run", lambda args, **kwargs: pytest.fail("network"))
    assert "dry-run" in audit.undo(entry.id, path=path)
    assert path.read_bytes() == before


def test_same_id_cannot_be_reverted_twice(tmp_path, monkeypatch):
    path = tmp_path / "audit.jsonl"
    entry = add(path, comment_id=8)
    monkeypatch.setattr(audit.gh, "run", lambda args, **kwargs: "")
    audit.undo(entry.id, path=path, dry_run=False)
    with pytest.raises(audit.AuditError, match="zaten"):
        audit.undo(entry.id, path=path, dry_run=False)


def test_pr_close_preserves_branch(tmp_path, monkeypatch):
    path = tmp_path / "audit.jsonl"
    entry = add(path, action="pr_create", pr=22, branch="agent/13-audit")
    calls = []
    monkeypatch.setattr(audit.gh, "run", lambda args, **kwargs: calls.append(args) or "")
    audit.undo(entry.id, path=path, dry_run=False)
    assert calls[0][:3] == ["pr", "close", "22"]
    assert "delete" not in " ".join(calls[0])


def test_comment_delete(tmp_path, monkeypatch):
    path = tmp_path / "audit.jsonl"
    entry = add(path, comment_id=91)
    calls = []
    monkeypatch.setattr(audit.gh, "run", lambda args, **kwargs: calls.append(args) or "")
    audit.undo(entry.id, path=path, dry_run=False)
    assert "DELETE" in calls[0]


def test_labels_restore_previous_set(tmp_path, monkeypatch):
    path = tmp_path / "audit.jsonl"
    entry = add(path, action="label_set", previous=["bug", "agent:go"])
    calls = []
    monkeypatch.setattr(audit.gh, "run", lambda args, **kwargs: calls.append(args) or "")
    audit.undo(entry.id, path=path, dry_run=False)
    assert "labels[]=bug" in calls[0]
    assert "labels[]=agent:go" in calls[0]


def test_labels_restore_empty_set_explicitly(tmp_path, monkeypatch):
    path = tmp_path / "audit.jsonl"
    entry = add(path, action="label_set", previous=[])
    calls = []
    monkeypatch.setattr(audit.gh, "run", lambda args, **kwargs: calls.append(args) or "")
    audit.undo(entry.id, path=path, dry_run=False)
    assert "labels[]=" in calls[0]


def test_configured_path_is_used(tmp_path, monkeypatch):
    path = tmp_path / "state" / "audit.jsonl"
    monkeypatch.delenv("GHD_AUDIT_PATH", raising=False)
    monkeypatch.setattr(audit, "_configured_path", None)
    audit.configure(path)
    audit.append("comment_create", "Emirfs/ghd", 1)
    assert path.is_file()


def test_status_write_reports_irreversible_without_write(tmp_path):
    path = tmp_path / "audit.jsonl"
    entry = add(path, action="status_write")
    before = path.read_bytes()
    assert "geri alinamaz" in audit.undo(entry.id, path=path, dry_run=False)
    assert path.read_bytes() == before


def test_commit_undo_uses_revert_and_never_reset(tmp_path, monkeypatch):
    path = tmp_path / "audit.jsonl"
    entry = add(path, action="commit", sha="abcdef1234567")
    gh_calls = []
    git_calls = []
    monkeypatch.setattr(audit.gh, "run", lambda args, **kwargs: gh_calls.append(args) or "url")
    monkeypatch.setattr(audit.guard, "check_command", lambda command: type("V", (), {
        "__bool__": lambda self: True, "reason": ""})())

    def run(command, **kwargs):
        git_calls.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(audit.subprocess, "run", run)
    audit.undo(entry.id, path=path, state_dir=tmp_path, dry_run=False)
    text = " ".join(part for command in git_calls for part in command)
    assert "git revert --no-commit abcdef1234567" in text
    assert "git commit -m revert: undo" in text
    assert "reset" not in text
    assert "force" not in text
    assert any(call[:2] == ["pr", "create"] for call in gh_calls)


def test_conflict_is_resolved_by_implement_engine(tmp_path, monkeypatch):
    entry = audit.Entry("id", "ts", "commit", "Emirfs/ghd", None,
                        {"sha": "abcdef1234567"})
    seen = {}

    class Engine:
        extra_args = ("--no-tools",)

        def run(self, prompt, **kwargs):
            seen.update(prompt=prompt, **kwargs)
            return EngineResult("omp", output='{"x.py": "fixed\\n"}')

    outputs = {
        ("ls-files", "-u"): "",
        ("diff", "--cached"): "diff --git a/x.py b/x.py\n+fixed",
    }
    (tmp_path / "x.py").write_text("<<<<<<< HEAD\na\n=======\nb\n>>>>>>> old\n")
    git_calls = []
    monkeypatch.setattr(audit.engines, "for_job", lambda kind, cfg: Engine())
    monkeypatch.setattr(audit, "_git_output",
                        lambda command, root: outputs[tuple(command[1:])])
    monkeypatch.setattr(audit, "_run_guarded_git",
                        lambda command, root: git_calls.append(command))
    monkeypatch.setattr(audit.guard, "check_diff", lambda diff: type("V", (), {
        "__bool__": lambda self: True, "reason": "", "detail": ""})())
    cfg = Config(daemon=DaemonConfig(job_timeout_minutes=9))
    audit._resolve_conflicts(entry, tmp_path, ["x.py"], cfg)
    assert seen["cwd"] == tmp_path
    assert seen["timeout_minutes"] == 9
    assert "<<<<<<< HEAD" in seen["prompt"]
    assert (tmp_path / "x.py").read_text() == "fixed\n"
    assert ["git", "add", "--", "x.py"] in git_calls


def test_conflict_engine_cannot_change_unrelated_files(tmp_path, monkeypatch):
    entry = audit.Entry("id", "ts", "commit", "Emirfs/ghd", None,
                        {"sha": "abcdef1234567"})

    class Engine:
        extra_args = ("--no-tools",)

        def run(self, prompt, **kwargs):
            return EngineResult("omp", output='{"x.py": "fixed", "unrelated.py": "bad"}')

    (tmp_path / "x.py").write_text("conflict")
    monkeypatch.setattr(audit.engines, "for_job", lambda kind, cfg: Engine())
    with pytest.raises(audit.AuditError, match="kapsam disi"):
        audit._resolve_conflicts(entry, tmp_path, ["x.py"], Config())


def test_conflict_markers_are_rejected(tmp_path, monkeypatch):
    entry = audit.Entry("id", "ts", "commit", "Emirfs/ghd", None, {"sha": "abcdef1"})

    class Engine:
        extra_args = ("--no-tools",)

        def run(self, prompt, **kwargs):
            return EngineResult("omp", output='{"x.py": "<<<<<<< HEAD\\nnot fixed"}')

    (tmp_path / "x.py").write_text("conflict")
    monkeypatch.setattr(audit.engines, "for_job", lambda kind, cfg: Engine())
    with pytest.raises(audit.AuditError, match="marker"):
        audit._resolve_conflicts(entry, tmp_path, ["x.py"], Config())


def test_conflict_engine_must_be_read_only(tmp_path, monkeypatch):
    entry = audit.Entry("id", "ts", "commit", "Emirfs/ghd", None, {"sha": "abcdef1"})
    engine = type("Engine", (), {"extra_args": ("exec",)})()
    monkeypatch.setattr(audit.engines, "for_job", lambda kind, cfg: engine)
    with pytest.raises(audit.AuditError, match="read-only"):
        audit._resolve_conflicts(entry, tmp_path, ["x.py"], Config())


def test_conflict_symlink_outside_worktree_is_not_read(tmp_path, monkeypatch):
    outside = tmp_path.parent / "secret.txt"
    outside.write_text("secret")
    link = tmp_path / "x.py"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("symlink creation unavailable")
    entry = audit.Entry("id", "ts", "commit", "Emirfs/ghd", None, {"sha": "abcdef1"})
    engine = type("Engine", (), {"extra_args": ("--no-tools",)})()
    monkeypatch.setattr(audit.engines, "for_job", lambda kind, cfg: engine)
    with pytest.raises(audit.AuditError, match="okuma reddedildi"):
        audit._resolve_conflicts(entry, tmp_path, ["x.py"], Config())
