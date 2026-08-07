from __future__ import annotations

import pytest

from ghd import dispatch
from ghd.config import Config, DaemonConfig, GithubConfig
from ghd.engines.base import EngineResult
from ghd.queue import Job

CONFIG = Config(
    github=GithubConfig(owner="Emirfs", bot_marker="🤖 ghd"),
    daemon=DaemonConfig(job_timeout_minutes=7),
    engines={"review": "omp"},
    engine_settings={"omp": {"bin": "omp", "model": "gemini"}},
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
        return {"title": "feat: x", "body": "Closes #1", "user": {"login": "Emirfs"}}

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

        def publish_review(repo, number, findings, config, *, engine="", dry_run=True):
            published.update(repo=repo, number=number, findings=findings, engine=engine)
            from ghd.publish import CommentResult
            return CommentResult("created")

        monkeypatch.setattr(dispatch.publish, "publish_review", publish_review)
        outcome = dispatch.review_pull_request("Emirfs/ghd", 1, CONFIG, dry_run=False)
        assert outcome.ok
        assert published["findings"] == "guard.py:10: bug. duzelt."
        assert published["engine"] == "omp"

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
        job = Job(repo="Emirfs/ghd", number=1, job_type="implement", updated_at="t")
        outcome = dispatch.run_job(job, CONFIG, dry_run=True)
        assert not outcome
        assert "akis yok" in outcome.detail

    def test_supported_lists_review(self):
        assert "review" in dispatch.supported()
