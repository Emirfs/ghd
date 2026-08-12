from __future__ import annotations

import pytest

from ghd import publish
from ghd.config import Config, GithubConfig

CONFIG = Config(github=GithubConfig(owner="Emirfs", bot_marker="🤖 ghd"))


@pytest.fixture
def gh_calls(monkeypatch):
    """`gh` sarmalayıcısını yakalar — ağ yok."""
    calls: list[list[str]] = []

    def run(args, **kwargs):
        calls.append(args)
        return ""

    def api(path, **kwargs):
        calls.append(["api", path])
        return api.comments

    api.comments = []
    monkeypatch.setattr(publish.gh, "run", run)
    monkeypatch.setattr(publish.gh, "api", api)
    return calls, api


def comment(body: str, comment_id: int = 11) -> dict:
    return {"id": comment_id, "body": body}


class TestFindSticky:
    def test_finds_marker_comment(self, gh_calls):
        _, api = gh_calls
        api.comments = [comment("baska"), comment(f"{publish.REVIEW_MARKER}\nx", 42)]
        assert publish.find_sticky("Emirfs/ghd", 1, publish.REVIEW_MARKER) == 42

    def test_returns_none_without_marker(self, gh_calls):
        _, api = gh_calls
        api.comments = [comment("baska")]
        assert publish.find_sticky("Emirfs/ghd", 1, publish.REVIEW_MARKER) is None

    def test_reads_every_page(self, gh_calls):
        calls, api = gh_calls
        api.comments = []
        publish.find_sticky("Emirfs/ghd", 1, publish.REVIEW_MARKER)
        assert calls == [["api", "/repos/Emirfs/ghd/issues/1/comments"]]


class TestUpsertSticky:
    def test_dry_run_writes_nothing(self, gh_calls):
        calls, _ = gh_calls
        result = publish.upsert_sticky("Emirfs/ghd", 1, publish.REVIEW_MARKER, "govde")
        assert result.action == "dry-run"
        assert calls == []

    def test_creates_when_absent(self, gh_calls):
        calls, api = gh_calls
        api.comments = []
        result = publish.upsert_sticky("Emirfs/ghd", 1, publish.REVIEW_MARKER, "govde",
                                       dry_run=False)
        assert result.action == "created"
        assert "POST" in calls[-1]

    def test_updates_when_present(self, gh_calls):
        calls, api = gh_calls
        api.comments = [comment(f"{publish.REVIEW_MARKER}\neski", 42)]
        result = publish.upsert_sticky("Emirfs/ghd", 1, publish.REVIEW_MARKER, "yeni",
                                       dry_run=False)
        assert result.action == "updated"
        assert result.comment_id == 42
        assert "PATCH" in calls[-1]
        assert "/repos/Emirfs/ghd/issues/comments/42" in calls[-1]

    def test_marker_is_prepended_when_missing(self, gh_calls):
        calls, api = gh_calls
        api.comments = []
        publish.upsert_sticky("Emirfs/ghd", 1, publish.REVIEW_MARKER, "govde", dry_run=False)
        body = [arg for arg in calls[-1] if arg.startswith("body=")][0]
        assert body.startswith(f"body={publish.REVIEW_MARKER}")

    def test_marker_is_not_duplicated(self, gh_calls):
        calls, api = gh_calls
        api.comments = []
        publish.upsert_sticky("Emirfs/ghd", 1, publish.REVIEW_MARKER,
                              f"{publish.REVIEW_MARKER}\ngovde", dry_run=False)
        body = [arg for arg in calls[-1] if arg.startswith("body=")][0]
        assert body.count(publish.REVIEW_MARKER) == 1


class TestRenderReview:
    def test_bot_marker_leads_so_the_loop_breaker_sees_it(self):
        body = publish.render_review("bulgu", CONFIG, engine="omp")
        assert body.startswith(CONFIG.github.bot_marker)

    def test_visible_heading_uses_bot_identity(self):
        body = publish.render_review("bulgu", CONFIG, engine="omp")
        assert "## GHeimdall Review" in body
        assert "ghd review" not in body

    def test_review_marker_is_present(self):
        assert publish.REVIEW_MARKER in publish.render_review("bulgu", CONFIG)

    def test_head_sha_is_embedded_and_parsed(self):
        body = publish.render_review("x.py:1: bug. fix.", CONFIG, head_sha="abc1234")
        assert publish.parse_review(body) == ("abc1234", "x.py:1: bug. fix.")

    def test_poll_treats_it_as_bot_written(self):
        from ghd import poll

        body = publish.render_review("bulgu", CONFIG, engine="omp")
        assert poll.is_bot_actor(CONFIG.github.owner, body, CONFIG)

    def test_engine_is_named(self):
        assert "omp" in publish.render_review("bulgu", CONFIG, engine="omp")

    def test_empty_findings_say_so(self):
        assert "Bulgu yok." in publish.render_review("   ", CONFIG)


class TestPublishReview:
    def test_secret_in_engine_output_blocks_publishing(self, gh_calls):
        calls, _ = gh_calls
        result = publish.publish_review("Emirfs/ghd", 1,
                                        "sizdi: AKIAIOSFODNN7EXAMPLE", CONFIG,
                                        dry_run=False)
        assert result.action == "skipped"
        assert "sir" in result.detail
        assert calls == []

    def test_clean_output_is_published(self, gh_calls):
        _, api = gh_calls
        api.comments = []
        result = publish.publish_review("Emirfs/ghd", 1, "guard.py:10: bug", CONFIG,
                                        dry_run=False)
        assert result.action == "created"

    def test_every_run_opens_a_new_comment(self, gh_calls):
        """Review geçmişi kalmalı — ikinci koşum birinciyi ezmez."""
        calls, api = gh_calls
        api.comments = [comment(f"{CONFIG.github.bot_marker} review\n"
                                f"{publish.REVIEW_MARKER}\neski bulgu", 42)]
        result = publish.publish_review("Emirfs/ghd", 1, "yeni bulgu", CONFIG,
                                        dry_run=False)
        assert result.action == "created"
        assert "POST" in calls[-1]
        assert not any("PATCH" in call for call in calls)

    def test_existing_comments_are_not_even_read(self, gh_calls):
        calls, api = gh_calls
        publish.publish_review("Emirfs/ghd", 1, "bulgu", CONFIG, dry_run=False)
        assert not any(call[0] == "api" and len(call) == 2 for call in calls)

    def test_dry_run_by_default(self, gh_calls):
        calls, _ = gh_calls
        assert publish.publish_review("Emirfs/ghd", 1, "bulgu", CONFIG).action == "dry-run"
        assert calls == []


class TestAddComment:
    def test_dry_run_writes_nothing(self, gh_calls):
        calls, _ = gh_calls
        assert publish.add_comment("Emirfs/ghd", 1, "govde").action == "dry-run"
        assert calls == []

    def test_posts_a_new_comment(self, gh_calls):
        calls, _ = gh_calls
        assert publish.add_comment("Emirfs/ghd", 1, "govde", dry_run=False).action == "created"
        assert "POST" in calls[-1]


class TestRevisionPush:
    def test_push_existing_branch_has_no_force_flag(self, monkeypatch, tmp_path):
        calls = []

        class Tree:
            branch = "fix/existing"

            def git(self, *args):
                calls.append(args)
                return ""

        publish.push_existing_branch(Tree(), dry_run=False)
        assert calls == [("push", "origin", "HEAD:fix/existing")]
        assert "force" not in " ".join(calls[0])


class TestLabels:
    def test_set_labels_dry_run(self, gh_calls):
        calls, _ = gh_calls
        assert "[dry-run]" in publish.set_labels("Emirfs/ghd", 1, ["bug"])
        assert calls == []

    def test_set_labels_writes_each_label(self, gh_calls):
        calls, _ = gh_calls
        publish.set_labels("Emirfs/ghd", 1, ["bug", "agent:done"], dry_run=False)
        assert "labels[]=bug" in calls[-1]
        assert "labels[]=agent:done" in calls[-1]

    def test_add_label_keeps_existing(self, gh_calls):
        calls, _ = gh_calls
        publish.add_label("Emirfs/ghd", 1, "agent:working", dry_run=False)
        assert "POST" in calls[-1]
        assert "labels[]=agent:working" in calls[-1]
