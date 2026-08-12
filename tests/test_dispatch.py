from __future__ import annotations

import pytest

from ghd import dispatch
from ghd.config import Config, DaemonConfig, GithubConfig
from ghd.engines.base import EngineResult
from ghd.queue import Job

CONFIG = Config(
    github=GithubConfig(owner="Emirfs", bot_marker="🤖 ghd"),
    daemon=DaemonConfig(job_timeout_minutes=7),
    engines={"review": "omp", "implement": "codex"},
    engine_settings={"omp": {"bin": "omp", "model": "gemini"},
                     "codex": {"bin": "codex"}},
)

DIFF = "--- a/src/x.py\n+++ b/src/x.py\n+def f():\n+    return 1\n"


@pytest.fixture
def fake_gh(monkeypatch):
    """PR verisi sabit; ağ yok."""
    def api(path, **kwargs):
        if path.endswith("/contents/CONTEXT.md"):
            raise dispatch.gh.GhError(["api"], 1, "not found")
        if path.endswith("/comments"):
            return []
        return {"title": "feat: x", "body": "Closes #1", "user": {"login": "Emirfs"},
                "head": {"sha": "abc1234"}}

    def run(args, **kwargs):
        if args[:2] == ["pr", "diff"]:
            return DIFF
        if any("contents/CONTEXT.md" in arg for arg in args):
            raise dispatch.gh.GhError(args, 1, "not found")
        return ""

    monkeypatch.setattr(dispatch.gh, "api", api)
    monkeypatch.setattr(dispatch.gh, "run", run)


@pytest.fixture
def fake_engine(monkeypatch):
    """Motoru yakalar — gerçek CLI çalışmaz."""
    seen: dict = {}

    class Stub:
        name = "omp"

        def run(self, prompt, *, timeout_minutes=20, cwd=None, dry_run=False):
            seen["prompt"] = prompt
            seen["timeout_minutes"] = timeout_minutes
            seen["dry_run"] = dry_run
            return Stub.result

    Stub.result = EngineResult("omp", output="guard.py:10: bug. duzelt.")
    monkeypatch.setattr(dispatch.engines, "for_job", lambda job_type, config: Stub())
    return seen, Stub


class TestPrompt:
    def test_prompt_carries_rules_pr_and_diff(self, fake_gh):
        context = dispatch.fetch_review_context("Emirfs/ghd", 1)
        prompt = dispatch.build_review_prompt(context)
        assert "Repo kurallari" in prompt
        assert "Emirfs/ghd#1" in prompt
        assert "def f():" in prompt

    def test_long_diff_is_truncated(self):
        context = dispatch.ReviewContext("Emirfs/ghd", 1, "t", "b", "x" * 50_000)
        prompt = dispatch.build_review_prompt(context)
        assert "kirpildi" in prompt
        # Motor kirpilmayi bilmeli, yoksa gormedigi koda "tanimsiz" der.
        assert "diff burada bitmiyor" in prompt
        assert len(prompt) < 50_000

    def test_missing_project_context_is_omitted(self, fake_gh):
        context = dispatch.fetch_review_context("Emirfs/ghd", 1)
        assert context.project_context == ""
        assert "Proje baglami" not in dispatch.build_review_prompt(context)

    def test_empty_description_is_labelled(self):
        context = dispatch.ReviewContext("Emirfs/ghd", 1, "t", "  ", DIFF)
        assert "(aciklama yok)" in dispatch.build_review_prompt(context)


class TestReviewPullRequest:
    def test_dry_run_does_not_run_the_engine(self, fake_gh, fake_engine):
        seen, _ = fake_engine
        outcome = dispatch.review_pull_request("Emirfs/ghd", 1, CONFIG, dry_run=True)
        assert outcome.ok
        assert seen["dry_run"] is True

    def test_timeout_comes_from_config(self, fake_gh, fake_engine):
        seen, _ = fake_engine
        dispatch.review_pull_request("Emirfs/ghd", 1, CONFIG, dry_run=False)
        assert seen["timeout_minutes"] == 7

    def test_findings_are_published(self, fake_gh, fake_engine, monkeypatch):
        published: dict = {}

        def publish_review(repo, number, findings, config, *, engine="", head_sha="",
                           dry_run=True):
            published.update(repo=repo, number=number, findings=findings, engine=engine,
                             head_sha=head_sha)
            from ghd.publish import CommentResult
            return CommentResult("created")

        monkeypatch.setattr(dispatch.publish, "publish_review", publish_review)
        outcome = dispatch.review_pull_request("Emirfs/ghd", 1, CONFIG, dry_run=False)
        assert outcome.ok
        assert published["findings"] == "guard.py:10: bug. duzelt."
        assert published["engine"] == "omp"


class TestResolveConflict:
    def job(self, head="abc1234"):
        return Job(repo="Emirfs/ghd", number=27, job_type="resolve_conflict", updated_at=head,
                   payload={"head_sha": head, "head_branch": "feat/x", "base_branch": "main",
                            "base_sha": "def5678"})

    def pull(self, head="abc1234", base="def5678"):
        return {"head": {"sha": head, "ref": "feat/x",
                          "repo": {"full_name": "Emirfs/ghd"}},
                "base": {"ref": "main", "sha": base}}

    def test_stale_approval_is_rejected(self, monkeypatch):
        monkeypatch.setattr(dispatch.gh, "api", lambda path: self.pull("newhead"))
        outcome = dispatch.resolve_pull_request_conflict(self.job(), CONFIG, dry_run=False)
        assert not outcome and "eski PR head" in outcome.detail

    def test_stale_base_approval_is_rejected(self, monkeypatch):
        monkeypatch.setattr(dispatch.gh, "api", lambda path: self.pull(base="newbase"))
        outcome = dispatch.resolve_pull_request_conflict(self.job(), CONFIG, dry_run=False)
        assert not outcome and "eski base head" in outcome.detail

    def test_dry_run_makes_no_worktree_or_process(self, monkeypatch):
        monkeypatch.setattr(dispatch.gh, "api", lambda path: self.pull())
        monkeypatch.setattr(dispatch.worktree, "revision_session",
                            lambda *a, **k: pytest.fail("worktree created"))
        monkeypatch.setattr(dispatch, "_run_process",
                            lambda *a, **k: pytest.fail("process started"))
        outcome = dispatch.resolve_pull_request_conflict(self.job(), CONFIG, dry_run=True)
        assert outcome.ok and "dry-run" in outcome.detail

    def test_merge_tree_output_lists_conflicted_files(self, monkeypatch, tmp_path):
        from contextlib import contextmanager
        from types import SimpleNamespace

        class Tree:
            path = tmp_path

            def git(self, *args):
                return ""

        @contextmanager
        def session(*args, **kwargs):
            yield Tree()

        output = ("tree\n100644 " + "a" * 40 + " 1\tsrc/x.py\n"
                  "100644 " + "b" * 40 + " 2\tsrc/x.py\n")
        monkeypatch.setattr(dispatch.worktree, "revision_session", session)
        monkeypatch.setattr(dispatch, "_run_process",
                            lambda *a, **k: SimpleNamespace(stdout=output, returncode=1))
        assert dispatch._inspect_conflicted_files(self.job(), CONFIG) == ["src/x.py"]

    def test_unknown_project_test_command_fails_closed(self, tmp_path):
        with pytest.raises(RuntimeError, match="test komutu bilinmiyor"):
            dispatch._run_project_tests(tmp_path)


class TestRevisePullRequest:
    def revision_job(self):
        return Job(repo="Emirfs/ghd", number=1, job_type="revise", updated_at="t:9",
                   payload={"comment_id": 9, "findings": "x.py:1: bug. fix.",
                            "reviewed_head": "abc1234"})

    def pull(self, *, repo="Emirfs/ghd", branch="fix/x"):
        return {
            "title": "fix: x", "body": "body",
            "head": {"sha": "abc1234", "ref": branch,
                     "repo": {"full_name": repo, "default_branch": "main"}},
        }

    def test_fork_is_rejected_before_engine(self, monkeypatch):
        monkeypatch.setattr(dispatch.gh, "api", lambda path: self.pull(repo="fork/ghd"))
        monkeypatch.setattr(dispatch.engines, "for_job",
                            lambda *a: pytest.fail("engine should not be selected"))
        outcome = dispatch.revise_pull_request(self.revision_job(), CONFIG, dry_run=False)
        assert not outcome and "fork" in outcome.detail

    def test_default_branch_head_is_rejected(self, monkeypatch):
        monkeypatch.setattr(dispatch.gh, "api", lambda path: self.pull(branch="main"))
        outcome = dispatch.revise_pull_request(self.revision_job(), CONFIG, dry_run=False)
        assert not outcome and "default branch" in outcome.detail

    def test_stale_review_is_rejected(self, monkeypatch):
        pull = self.pull()
        pull["head"]["sha"] = "def5678"
        monkeypatch.setattr(dispatch.gh, "api", lambda path: pull)
        outcome = dispatch.revise_pull_request(self.revision_job(), CONFIG, dry_run=False)
        assert not outcome and "eski PR head" in outcome.detail

    def test_dry_run_creates_no_worktree_write_or_process(self, monkeypatch):
        seen = []
        monkeypatch.setattr(dispatch.gh, "api", lambda path: self.pull())
        monkeypatch.setattr(dispatch, "_fetch_project_context", lambda repo: "context")
        monkeypatch.setattr(dispatch.worktree, "revision_session",
                            lambda *a, **k: pytest.fail("worktree created"))
        monkeypatch.setattr(dispatch.publish, "publish_revision_response",
                            lambda *a, **k: pytest.fail("GitHub write"))

        class Engine:
            name = "codex"

            def run(self, prompt, **kwargs):
                seen.append(kwargs)
                return EngineResult("codex")

        monkeypatch.setattr(dispatch.engines, "for_job", lambda kind, cfg: Engine())
        outcome = dispatch.revise_pull_request(self.revision_job(), CONFIG, dry_run=True)
        assert outcome.ok
        assert seen == [{"timeout_minutes": 7,
                         "cwd": CONFIG.daemon.state_dir / "wt" / "emirfs-ghd" / "1",
                         "dry_run": True}]

    def test_guard_blocks_before_commit_and_push(self, monkeypatch, tmp_path):
        from contextlib import contextmanager

        class Tree:
            path = tmp_path
            branch = "fix/x"

            def git(self, *args):
                if args[0] == "ls-files":
                    return ""
                if args[0] == "diff":
                    return "--- a/.env\n+++ b/.env\n+SECRET=x\n"
                return ""

        @contextmanager
        def session(*args, **kwargs):
            yield Tree()

        class Engine:
            name = "codex"

            def run(self, *args, **kwargs):
                return EngineResult("codex")

        monkeypatch.setattr(dispatch.gh, "api", lambda path: self.pull())
        monkeypatch.setattr(dispatch.engines, "for_job", lambda kind, cfg: Engine())
        monkeypatch.setattr(dispatch.worktree, "revision_session", session)
        monkeypatch.setattr(dispatch.publish, "commit_changes",
                            lambda *a, **k: pytest.fail("commit called"))
        monkeypatch.setattr(dispatch.publish, "push_existing_branch",
                            lambda *a, **k: pytest.fail("push called"))
        outcome = dispatch.revise_pull_request(self.revision_job(), CONFIG, dry_run=False)
        assert not outcome and "guard reddetti" in outcome.detail

    def test_findings_are_committed_pushed_and_answered(self, monkeypatch, tmp_path):
        from contextlib import contextmanager

        events = []

        class Tree:
            path = tmp_path
            branch = "fix/x"

            def git(self, *args):
                if args[0] == "ls-files":
                    return ""
                if args[0] == "diff":
                    return "--- a/x.py\n+++ b/x.py\n-old\n+fixed\n"
                return ""

        @contextmanager
        def session(*args, **kwargs):
            events.append("enter")
            try:
                yield Tree()
            finally:
                events.append("exit")

        class Engine:
            name = "codex"

            def run(self, *args, **kwargs):
                events.append("engine")
                return EngineResult("codex", output="fixed")

        monkeypatch.setattr(dispatch.gh, "api", lambda path: self.pull())
        monkeypatch.setattr(dispatch.engines, "for_job", lambda kind, cfg: Engine())
        monkeypatch.setattr(dispatch.worktree, "revision_session", session)
        monkeypatch.setattr(dispatch.publish, "commit_changes",
                            lambda *a, **k: events.append("commit"))
        monkeypatch.setattr(dispatch.publish, "push_existing_branch",
                            lambda *a, **k: events.append("push"))
        monkeypatch.setattr(dispatch.publish, "publish_revision_response",
                            lambda *a, **k: events.append("response")
                            or dispatch.publish.CommentResult("created"))

        outcome = dispatch.revise_pull_request(self.revision_job(), CONFIG, dry_run=False)

        assert outcome.ok
        assert events == ["enter", "engine", "commit", "push", "exit", "response"]


class TestReviewFailures:
    def test_engine_failure_is_reported(self, fake_gh, fake_engine):
        _, stub = fake_engine
        stub.result = EngineResult("omp", ok=False, reason="zaman asimi (7 dk)")
        outcome = dispatch.review_pull_request("Emirfs/ghd", 1, CONFIG, dry_run=False)
        assert not outcome
        assert "zaman asimi" in outcome.detail

    def test_unmapped_engine_is_reported(self, fake_gh, monkeypatch):
        def boom(job_type, config):
            raise dispatch.engines.EngineError("motor eslenmemis")

        monkeypatch.setattr(dispatch.engines, "for_job", boom)
        outcome = dispatch.review_pull_request("Emirfs/ghd", 1, CONFIG, dry_run=False)
        assert not outcome

    def test_unreadable_pr_is_reported(self, fake_engine, monkeypatch):
        def boom(path, **kwargs):
            raise dispatch.gh.GhError(["api"], 1, "404")

        monkeypatch.setattr(dispatch.gh, "api", boom)
        outcome = dispatch.review_pull_request("Emirfs/ghd", 1, CONFIG, dry_run=False)
        assert not outcome
        assert "PR okunamadi" in outcome.detail

    def test_secret_in_output_blocks_the_comment(self, fake_gh, fake_engine):
        _, stub = fake_engine
        stub.result = EngineResult("omp", output="anahtar: AKIAIOSFODNN7EXAMPLE")
        outcome = dispatch.review_pull_request("Emirfs/ghd", 1, CONFIG, dry_run=False)
        assert not outcome
        assert "sir" in outcome.detail


class TestRules:
    """Kural dosyası review'in temeli — sessizce boş gitmemeli."""

    def test_repo_layout_is_found(self):
        assert dispatch.find_rules() is not None

    def test_config_path_wins(self, tmp_path):
        rules = tmp_path / "kendi-kurallarim.md"
        rules.write_text("kural", encoding="utf-8")
        cfg = Config(rules_path=rules)
        assert dispatch.find_rules(cfg) == rules

    def test_config_directory_is_searched(self, tmp_path):
        (tmp_path / "rules").mkdir()
        rules = tmp_path / "rules" / "GITHUB-RULES.md"
        rules.write_text("kural", encoding="utf-8")
        cfg = Config(source=tmp_path / "config.toml")
        assert dispatch.find_rules(cfg) == rules

    def test_missing_rules_fail_the_job(self, fake_gh, fake_engine, monkeypatch):
        monkeypatch.setattr(dispatch, "RULES_SEARCH_PATHS", ())
        outcome = dispatch.review_pull_request("Emirfs/ghd", 1, CONFIG, dry_run=False)
        assert not outcome
        assert "kural dosyasi bulunamadi" in outcome.detail

    def test_rules_reach_the_prompt(self, fake_gh):
        context = dispatch.fetch_review_context("Emirfs/ghd", 1)
        assert "push --force" in dispatch.build_review_prompt(context)


class TestOutcomeFields:
    def test_prompt_and_output_are_separate(self, fake_gh, fake_engine, monkeypatch):
        monkeypatch.setattr(dispatch.publish, "publish_review",
                            lambda *a, **k: __import__("ghd.publish", fromlist=["x"])
                            .CommentResult("created"))
        outcome = dispatch.review_pull_request("Emirfs/ghd", 1, CONFIG, dry_run=False)
        assert outcome.output == "guard.py:10: bug. duzelt."
        assert "Repo kurallari" in outcome.prompt

    def test_dry_run_carries_prompt_not_output(self, fake_gh, fake_engine):
        outcome = dispatch.review_pull_request("Emirfs/ghd", 1, CONFIG, dry_run=True)
        assert outcome.prompt
        assert outcome.output == ""

    def test_dry_run_failure_is_labelled(self, fake_gh, fake_engine):
        _, stub = fake_engine
        stub.result = EngineResult("omp", ok=False, reason="guard reddetti: merge")
        outcome = dispatch.review_pull_request("Emirfs/ghd", 1, CONFIG, dry_run=True)
        assert not outcome
        assert "(dry-run)" in outcome.detail


class TestRunJob:
    def test_review_job_is_routed(self, fake_gh, fake_engine):
        job = Job(repo="Emirfs/ghd", number=1, job_type="review", updated_at="t")
        assert dispatch.run_job(job, CONFIG, dry_run=True).ok

    def test_unsupported_job_type_fails_cleanly(self):
        job = Job(repo="Emirfs/ghd", number=1, job_type="triage", updated_at="t")
        outcome = dispatch.run_job(job, CONFIG, dry_run=True)
        assert not outcome
        assert "akis yok" in outcome.detail

    def test_supported_lists_review(self):
        assert "review" in dispatch.supported()
