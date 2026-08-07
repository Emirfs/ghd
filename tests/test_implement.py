from __future__ import annotations

import subprocess
from contextlib import contextmanager
from pathlib import Path

import pytest

from ghd import cli, dispatch, publish, worktree
from ghd.config import Config, DaemonConfig
from ghd.engines.base import EngineResult
from ghd.queue import Job


CONFIG = Config(
    daemon=DaemonConfig(job_timeout_minutes=7),
    engines={"implement": "codex"},
)
CLEAN_DIFF = "--- a/x.py\n+++ b/x.py\n-old\n+new\n"


class Tree:
    branch = "agent/12-implement"

    def __init__(self, path: Path, diff: str = CLEAN_DIFF):
        self.path = path
        self.diff = diff
        self.calls: list[tuple[str, ...]] = []

    def git(self, *args: str) -> str:
        self.calls.append(args)
        if args[0] == "ls-files":
            return ""
        if args[0] == "diff":
            return self.diff
        if args[:2] == ("status", "--porcelain"):
            return " M x.py\0"
        return ""


@pytest.fixture
def flow(monkeypatch, tmp_path: Path):
    tree = Tree(tmp_path)
    events: list[str] = []

    @contextmanager
    def session(*args, **kwargs):
        events.append("enter")
        try:
            yield tree
        finally:
            events.append("exit")

    class Engine:
        name = "codex"
        result = EngineResult("codex", output="implemented")

        def run(self, prompt, **kwargs):
            events.append("engine")
            self.prompt = prompt
            self.kwargs = kwargs
            return self.result

    engine = Engine()
    monkeypatch.setattr(dispatch.gh, "api", lambda path: {
        "title": "Implement feature", "body": "Acceptance criteria",
    })
    monkeypatch.setattr(dispatch.engines, "for_job", lambda kind, cfg: engine)
    monkeypatch.setattr(dispatch.worktree, "session", session)
    monkeypatch.setattr(dispatch.publish, "add_label",
                        lambda repo, number, label, **kwargs: events.append(label) or label)
    monkeypatch.setattr(dispatch.publish, "commit_changes",
                        lambda *args, **kwargs: events.append("commit") or "commit")
    monkeypatch.setattr(dispatch.publish, "push_branch",
                        lambda *args, **kwargs: events.append("push") or "push")
    monkeypatch.setattr(dispatch.publish, "create_draft_pr",
                        lambda *args, **kwargs: events.append("pr") or "pr-url")
    return tree, engine, events


def test_implement_happy_path(flow):
    tree, engine, events = flow
    outcome = dispatch.implement_issue("Emirfs/ghd", 12, CONFIG, dry_run=False)
    assert outcome.ok
    assert engine.kwargs["cwd"] == tree.path
    assert "Repo kurallari" in engine.prompt
    assert "Acceptance criteria" in engine.prompt
    assert events == ["agent:working", "enter", "engine", "commit", "push", "pr",
                      "exit", "agent:done"]


def test_empty_diff_is_blocked_without_publish(flow):
    tree, _, events = flow
    tree.diff = ""
    outcome = dispatch.implement_issue("Emirfs/ghd", 12, CONFIG, dry_run=False)
    assert not outcome
    assert "degisiklik uretmedi" in outcome.detail
    assert "push" not in events and "pr" not in events
    assert events[-2:] == ["exit", "agent:blocked"]


@pytest.mark.parametrize("diff", [
    "--- a/x.py\n+++ b/x.py\n+KEY = 'AKIAIOSFODNN7EXAMPLE'\n",
    "--- a/.github/workflows/ci.yml\n+++ b/.github/workflows/ci.yml\n+on: push\n",
])
def test_guard_rejection_blocks_before_commit(flow, diff):
    tree, _, events = flow
    tree.diff = diff
    outcome = dispatch.implement_issue("Emirfs/ghd", 12, CONFIG, dry_run=False)
    assert not outcome
    assert "guard reddetti" in outcome.detail
    assert "commit" not in events and "push" not in events


def test_engine_timeout_is_blocked_and_session_cleans_up(flow):
    _, engine, events = flow
    engine.result = EngineResult("codex", ok=False, reason="zaman asimi (7 dk)")
    outcome = dispatch.implement_issue("Emirfs/ghd", 12, CONFIG, dry_run=False)
    assert not outcome
    assert "zaman asimi" in outcome.detail
    assert "exit" in events
    assert events[-1] == "agent:blocked"


def test_dry_run_creates_no_worktree_or_github_write(flow, monkeypatch):
    _, engine, events = flow
    monkeypatch.setattr(dispatch, "_fetch_project_context", lambda repo: "context")
    outcome = dispatch.implement_issue("Emirfs/ghd", 12, CONFIG, dry_run=True)
    assert outcome.ok
    assert engine.kwargs["dry_run"] is True
    assert events == ["engine"]
    assert "draft PR" in outcome.detail


def test_implement_job_is_registered(flow):
    job = Job(repo="Emirfs/ghd", number=12, job_type="implement", updated_at="t")
    assert dispatch.run_job(job, CONFIG, dry_run=True).ok
    assert "implement" in dispatch.supported()


def test_publish_writers_default_to_dry_run(monkeypatch, tmp_path: Path):
    tree = Tree(tmp_path)
    monkeypatch.setattr(publish.gh, "run",
                        lambda *args, **kwargs: pytest.fail("gh write in dry-run"))
    publish.commit_changes(tree, "feat: x")
    publish.push_branch(tree)
    publish.create_draft_pr("Emirfs/ghd", 12, tree.branch, "feat: x")
    assert tree.calls == []


def test_push_rejects_non_agent_branch(tmp_path: Path):
    tree = Tree(tmp_path)
    tree.branch = "main"
    with pytest.raises(RuntimeError, match="agent branch"):
        publish.push_branch(tree, dry_run=False)


def test_commit_changes_uses_temporary_git_repo(tmp_path: Path):
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.name", "ghd test"], check=True)
    subprocess.run([
        "git", "-C", str(tmp_path), "config", "user.email", "ghd@example.invalid",
    ], check=True)
    tracked = tmp_path / "value.txt"
    tracked.write_text("before\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "value.txt"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-m", "chore: seed"],
                   check=True, capture_output=True)
    tracked.write_text("after\n", encoding="utf-8")
    tree = worktree.Worktree(tmp_path, "agent/12-implement", "Emirfs/ghd", "main", tmp_path)

    publish.commit_changes(tree, "feat: update value", dry_run=False)

    assert tree.git("log", "-1", "--pretty=%s").strip() == "feat: update value"


def test_create_draft_pr_never_merges_or_marks_ready(monkeypatch):
    calls = []
    monkeypatch.setattr(publish.gh, "run", lambda args: calls.append(args) or "pr-url")

    assert publish.create_draft_pr(
        "Emirfs/ghd", 12, "agent/12-implement", "feat: implement", dry_run=False,
    ) == "pr-url"
    command = calls[0]
    assert command[:3] == ["pr", "create", "--draft"]
    assert "Closes #12" in command
    assert "merge" not in command
    assert "ready" not in command


def test_cli_run_dry_run_passes_no_write_flag(monkeypatch):
    seen = {}
    monkeypatch.setattr(cli.config_mod, "load", lambda path=None: CONFIG)
    monkeypatch.setattr(
        cli.dispatch, "implement_issue",
        lambda repo, issue, cfg, *, dry_run=True:
        seen.update(repo=repo, issue=issue, dry_run=dry_run)
        or dispatch.Outcome("implement", True, "plan"),
    )
    assert cli.main(["run", "ghd", "12", "--dry-run"]) == 0
    assert seen == {"repo": "Emirfs/ghd", "issue": 12, "dry_run": True}
