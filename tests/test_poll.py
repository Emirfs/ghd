from __future__ import annotations

from typing import Any

import pytest

from ghd import poll, publish
from ghd.config import Config, GithubConfig

CONFIG = Config(
    github=GithubConfig(owner="Emirfs", bot_marker="🤖 ghd", repos=("ghd", "mnemo"),
                        bot_login="gheimdall[bot]"),
    engines={"implement": "codex", "review": "claude", "triage": "ollama", "label": "ollama",
             "fix_ci": "codex", "docs_sync": "omp"},
)


def event(**kwargs: Any) -> poll.Event:
    defaults: dict[str, Any] = {
        "repo": "Emirfs/ghd",
        "number": 7,
        "updated_at": "2026-08-07T10:00:00Z",
        "title": "test",
        "url": "https://github.com/Emirfs/ghd/issues/7",
        "body": "Bu issue yeterince uzun bir govdeye sahip, triage gerekmez.",
        "author": "someone",
        "labels": ("bug",),
    }
    defaults.update(kwargs)
    return poll.Event(**defaults)


def comment(body: str, author: str = "Emirfs", updated_at: str = "2026-08-07T11:00:00Z") -> dict:
    return {"id": 1, "user": {"login": author}, "body": body, "updated_at": updated_at}


class TestQuery:
    def test_all_repos_in_one_query(self):
        query = poll.build_query(CONFIG)
        assert "repo:Emirfs/ghd" in query
        assert "repo:Emirfs/mnemo" in query
        assert query.endswith("is:open")

    def test_empty_repo_list(self):
        assert poll.build_query(Config()) == "is:open"


class TestBotFilter:
    def test_own_marked_comment_is_bot(self):
        assert poll.is_bot_actor("Emirfs", "🤖 ghd rapor", CONFIG)

    def test_own_plain_comment_is_not_bot(self):
        assert not poll.is_bot_actor("Emirfs", "/agent review", CONFIG)

    def test_github_app_marked_comment_is_bot(self):
        assert poll.is_bot_actor("gheimdall[bot]", "🤖 ghd rapor", CONFIG)

    def test_other_actor_is_never_bot(self):
        assert not poll.is_bot_actor("baskasi", "🤖 ghd rapor", CONFIG)

    def test_bot_comment_produces_no_job(self):
        jobs = poll.derive_jobs(event(comments=(comment("🤖 ghd\n/agent review"),)), CONFIG)
        assert jobs == []


class TestParseCommand:
    @pytest.mark.parametrize("body,expected", [
        ("/agent go", poll.JOB_IMPLEMENT),
        ("  /agent review", poll.JOB_REVIEW),
        ("nolur\n/agent triage\nteşekkurler", poll.JOB_TRIAGE),
        ("/AGENT LABEL", poll.JOB_LABEL),
    ])
    def test_recognized_commands(self, body: str, expected: str):
        assert poll.parse_command(body) == expected

    @pytest.mark.parametrize("body", ["", "agent go", "/agent bilinmeyen", "bak /agent go"])
    def test_unrecognized(self, body: str):
        assert poll.parse_command(body) is None


class TestDeriveIssueJobs:
    def test_agent_go_creates_implement(self):
        jobs = poll.derive_jobs(event(labels=("agent:go",)), CONFIG)
        assert [j.job_type for j in jobs] == [poll.JOB_IMPLEMENT]
        assert jobs[0].engine == "codex"

    def test_short_body_creates_triage(self):
        jobs = poll.derive_jobs(event(body="bozuk"), CONFIG)
        assert poll.JOB_TRIAGE in [j.job_type for j in jobs]

    def test_unlabeled_issue_creates_label_job(self):
        jobs = poll.derive_jobs(event(labels=()), CONFIG)
        assert poll.JOB_LABEL in [j.job_type for j in jobs]

    def test_healthy_issue_creates_nothing(self):
        assert poll.derive_jobs(event(), CONFIG) == []

    def test_working_label_stops_everything(self):
        assert poll.derive_jobs(event(labels=("agent:go", "agent:working")), CONFIG) == []

    def test_blocked_label_stops_everything(self):
        assert poll.derive_jobs(event(labels=("agent:blocked",), body="kisa"), CONFIG) == []

    def test_command_comment_creates_job(self):
        jobs = poll.derive_jobs(event(comments=(comment("/agent review"),)), CONFIG)
        assert [j.job_type for j in jobs] == [poll.JOB_REVIEW]

    def test_command_job_uses_comment_timestamp(self):
        jobs = poll.derive_jobs(
            event(comments=(comment("/agent review", updated_at="2026-08-07T12:00:00Z"),)),
            CONFIG,
        )
        assert jobs[0].updated_at == "2026-08-07T12:00:00Z"


class TestDerivePullRequestJobs:
    def dirty_event(self, **kwargs):
        extra = {"mergeable_state": "dirty", "head_branch": "feat/x", "base_branch": "main",
                 "base_sha": "def5678"}
        extra.update(kwargs.pop("extra", {}))
        return event(is_pull_request=True, head_sha="abc1234", extra=extra, **kwargs)

    def test_dirty_pr_creates_conflict_proposal(self):
        jobs = poll.derive_jobs(self.dirty_event(), CONFIG)
        assert poll.JOB_CONFLICT_PROPOSAL in [job.job_type for job in jobs]

    def test_existing_proposal_is_not_duplicated(self):
        body = publish.render_conflict_proposal("abc1234", "def5678", "main", ["x.py"])
        jobs = poll.derive_jobs(self.dirty_event(comments=(comment(body),)), CONFIG)
        assert poll.JOB_CONFLICT_PROPOSAL not in [job.job_type for job in jobs]

    def test_owner_rocket_approves_resolution(self):
        body = publish.render_conflict_proposal("abc1234", "def5678", "main", ["x.py"])
        proposal = {**comment(body), "reactions_data": [{
            "content": "rocket", "created_at": "2026-08-07T12:00:00Z",
            "user": {"login": "Emirfs"},
        }]}
        jobs = poll.derive_jobs(self.dirty_event(comments=(proposal,)), CONFIG)
        resolve = next(job for job in jobs if job.job_type == poll.JOB_RESOLVE_CONFLICT)
        assert resolve.payload["head_sha"] == "abc1234"

    def test_other_users_rocket_does_not_approve(self):
        body = publish.render_conflict_proposal("abc1234", "def5678", "main", ["x.py"])
        proposal = {**comment(body), "reactions_data": [{
            "content": "rocket", "user": {"login": "someone"},
        }]}
        jobs = poll.derive_jobs(self.dirty_event(comments=(proposal,)), CONFIG)
        assert poll.JOB_RESOLVE_CONFLICT not in [job.job_type for job in jobs]

    def test_other_rocket_does_not_change_owner_dedupe_stamp(self):
        body = publish.render_conflict_proposal("abc1234", "def5678", "main", ["x.py"])
        proposal = {**comment(body), "reactions_data": [
            {"content": "rocket", "created_at": "2026-08-07T12:00:00Z",
             "user": {"login": "Emirfs"}},
            {"content": "rocket", "created_at": "2026-08-07T13:00:00Z",
             "user": {"login": "someone"}},
        ]}
        jobs = poll.derive_jobs(self.dirty_event(comments=(proposal,)), CONFIG)
        resolve = next(job for job in jobs if job.job_type == poll.JOB_RESOLVE_CONFLICT)
        assert resolve.updated_at.endswith("2026-08-07T12:00:00Z")

    def test_label_approves_resolution(self):
        jobs = poll.derive_jobs(
            self.dirty_event(labels=(poll.LABEL_RESOLVE_CONFLICT,)), CONFIG)
        assert poll.JOB_RESOLVE_CONFLICT in [job.job_type for job in jobs]

    def test_red_ci_creates_fix_ci(self):
        jobs = poll.derive_jobs(
            event(is_pull_request=True, ci_state="failure", has_review=True), CONFIG)
        assert [j.job_type for j in jobs] == [poll.JOB_FIX_CI]

    def test_unreviewed_pr_creates_review(self):
        jobs = poll.derive_jobs(
            event(is_pull_request=True, ci_state="success", head_sha="abc1234"), CONFIG)
        assert [j.job_type for j in jobs] == [poll.JOB_REVIEW]
        assert jobs[0].updated_at == "abc1234"

    def test_draft_pr_is_reviewed(self):
        jobs = poll.derive_jobs(
            event(is_pull_request=True, ci_state="success", draft=True,
                  head_sha="abc1234"), CONFIG)
        assert [j.job_type for j in jobs] == [poll.JOB_REVIEW]

    def test_same_head_is_not_reviewed_twice(self):
        body = publish.render_review("x.py:1: bug. fix.", CONFIG, head_sha="abc1234")
        jobs = poll.derive_jobs(event(
            is_pull_request=True, head_sha="abc1234", comments=(comment(body),),
        ), CONFIG)
        assert [j.job_type for j in jobs] == [poll.JOB_REVISE]

    def test_new_head_is_reviewed_again(self):
        body = publish.render_review("x.py:1: bug. fix.", CONFIG, head_sha="abc1234")
        jobs = poll.derive_jobs(event(
            is_pull_request=True, head_sha="def5678", comments=(comment(body),),
        ), CONFIG)
        assert [j.job_type for j in jobs] == [poll.JOB_REVIEW]

    def test_no_findings_stops_chain(self):
        body = publish.render_review("Bulgu yok.", CONFIG, head_sha="abc1234")
        jobs = poll.derive_jobs(event(
            is_pull_request=True, head_sha="abc1234", comments=(comment(body),),
        ), CONFIG)
        assert jobs == []

    def test_only_latest_review_for_head_creates_revision(self):
        first_body = publish.render_review("x.py:1: old bug. fix.", CONFIG,
                                           head_sha="abc1234")
        second_body = publish.render_review("x.py:2: new bug. fix.", CONFIG,
                                            head_sha="abc1234")
        first = comment(first_body, updated_at="2026-08-07T12:00:00Z")
        second = {**comment(second_body, updated_at="2026-08-07T13:00:00Z"), "id": 2}
        jobs = poll.derive_jobs(event(
            is_pull_request=True, head_sha="abc1234", comments=(first, second),
        ), CONFIG)
        assert [j.job_type for j in jobs] == [poll.JOB_REVISE]
        assert jobs[0].payload["comment_id"] == 2
        assert "new bug" in jobs[0].payload["findings"]
        assert jobs[0].engine == "codex"

    def test_latest_clean_review_supersedes_old_findings(self):
        finding = publish.render_review("x.py:1: bug. fix.", CONFIG, head_sha="abc1234")
        clean = publish.render_review("Bulgu yok.", CONFIG, head_sha="abc1234")
        jobs = poll.derive_jobs(event(
            is_pull_request=True,
            head_sha="abc1234",
            comments=(
                comment(finding, updated_at="2026-08-07T12:00:00Z"),
                {**comment(clean, updated_at="2026-08-07T13:00:00Z"), "id": 2},
            ),
        ), CONFIG)
        assert jobs == []

    def test_pr_never_gets_triage_or_label(self):
        jobs = poll.derive_jobs(
            event(is_pull_request=True, body="", labels=(), head_sha="abc1234"), CONFIG)
        assert [j.job_type for j in jobs] == [poll.JOB_REVIEW]


class TestSearchItem:
    def test_issue_item(self):
        item = {
            "number": 12,
            "title": "bozuk",
            "html_url": "https://github.com/Emirfs/mnemo/issues/12",
            "updated_at": "2026-08-07T10:00:00Z",
            "body": "govde",
            "user": {"login": "Emirfs"},
            "labels": [{"name": "bug"}],
        }
        parsed = poll.event_from_search_item(item)
        assert parsed.repo == "Emirfs/mnemo"
        assert parsed.number == 12
        assert parsed.labels == ("bug",)
        assert not parsed.is_pull_request

    def test_pull_request_item(self):
        item = {
            "number": 3,
            "html_url": "https://github.com/Emirfs/ghd/pull/3",
            "updated_at": "2026-08-07T10:00:00Z",
            "pull_request": {"draft": True},
            "user": {"login": "Emirfs"},
            "labels": [],
        }
        parsed = poll.event_from_search_item(item)
        assert parsed.is_pull_request
        assert parsed.draft

    def test_repo_falls_back_to_api_url(self):
        item = {
            "number": 1,
            "repository_url": "https://api.github.com/repos/Emirfs/ODU",
            "updated_at": "2026-08-07T10:00:00Z",
            "labels": [],
        }
        assert poll.event_from_search_item(item).repo == "Emirfs/ODU"


class TestDedupe:
    def test_same_job_twice_in_one_run(self):
        jobs = poll.derive_jobs(event(body="kisa", labels=()), CONFIG)
        assert len(poll.dedupe(jobs + jobs)) == len(jobs)


class TestPoll:
    def test_poll_skips_bot_authored_events(self, monkeypatch):
        monkeypatch.setattr(poll.gh, "search_issues", lambda *a, **k: [{
            "number": 1,
            "html_url": "https://github.com/Emirfs/ghd/issues/1",
            "updated_at": "2026-08-07T10:00:00Z",
            "body": "🤖 ghd otomatik acti",
            "user": {"login": "Emirfs"},
            "labels": [],
        }])
        assert poll.poll(CONFIG) == []

    def test_poll_produces_jobs(self, monkeypatch):
        monkeypatch.setattr(poll.gh, "search_issues", lambda *a, **k: [{
            "number": 5,
            "title": "yap",
            "html_url": "https://github.com/Emirfs/ghd/issues/5",
            "updated_at": "2026-08-07T10:00:00Z",
            "body": "Bu issue yeterince uzun bir govdeye sahip, triage gerekmez.",
            "user": {"login": "Emirfs"},
            "labels": [{"name": "agent:go"}],
        }])
        monkeypatch.setattr(poll, "_fetch_comments", lambda event: [])
        jobs = poll.poll(CONFIG)
        assert [j.job_type for j in jobs] == [poll.JOB_IMPLEMENT]

    def test_poll_without_repos_makes_no_call(self):
        assert poll.poll(Config()) == []
