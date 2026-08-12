from __future__ import annotations

from dataclasses import replace

import pytest

from ghd import gate
from ghd.config import Config, GateConfig

CONFIG = Config(gate=GateConfig(require_approval=True, max_changed_files=2, max_changed_lines=20))


def facts(**changes) -> gate.PullRequestFacts:
    defaults = {
        "repo": "Emirfs/ghd",
        "number": 3,
        "title": "feat(gate): add merge safety",
        "body": "Adds deterministic checks.\n\nCloses #3",
        "mergeable_state": "clean",
        "checks": (gate.CheckFact("test", "success"),),
        "reviews": (
            gate.ReviewFact("reviewer", "APPROVED", "2026-08-07T10:00:00Z", "abc123"),
        ),
        "commits": (
            gate.CommitFact("abc123", "feat(gate): add checks", "2026-08-07T09:00:00Z"),
        ),
        "changed_files": (gate.ChangedFile("src/ghd/gate.py", 5, 2),),
        "diff": "+safe = True",
        "author": "author",
        "head_sha": "abc123",
    }
    defaults.update(changes)
    return gate.PullRequestFacts(**defaults)


def result(report: gate.GateReport, number: int) -> gate.CheckResult:
    return next(item for item in report.checks if item.number == number)


def test_healthy_pr_passes_all_checks():
    report = gate.evaluate(facts(), CONFIG)
    assert report.state == "success"
    assert report.label == "safe-to-merge"
    assert all(item.passed and not item.warning for item in report.checks)


@pytest.mark.parametrize(
    "number,changes",
    [
        (1, {"title": "not conventional"}),
        (2, {"body": "No linked issue"}),
        (3, {"mergeable_state": "dirty"}),
        (4, {"checks": (gate.CheckFact("test", "failure"),)}),
        (5, {"reviews": ()}),
        (
            6,
            {
                "commits": (
                    gate.CommitFact("abc123", "feat: first", "2026-08-07T09:00:00Z"),
                    gate.CommitFact("def456", "fix: later", "2026-08-07T11:00:00Z"),
                ),
                "head_sha": "def456",
            },
        ),
        (
            7,
            {
                "author": "author",
                "reviews": (
                    gate.ReviewFact("AUTHOR", "APPROVED", "2026-08-07T10:00:00Z", "abc123"),
                ),
            },
        ),
        (8, {"codeowners": "src/ghd/* @owner"}),
        (9, {"diff": "+api_key = 'abcdefghijk12345'"}),
        (10, {"changed_files": (gate.ChangedFile(".github/workflows/test.yml", 1, 0),)}),
        (11, {"commits": (gate.CommitFact("abc123", "fixup! repair gate"),)}),
    ],
)
def test_each_blocking_check_can_fail(number: int, changes: dict):
    report = gate.evaluate(facts(**changes), CONFIG)
    assert not result(report, number).passed
    assert report.state == "failure"
    assert report.label == "needs-work"


def test_size_limit_is_warning_not_failure():
    changed = (
        gate.ChangedFile("one.py", 10, 1),
        gate.ChangedFile("two.py", 10, 1),
        gate.ChangedFile("three.py", 1, 0),
    )
    report = gate.evaluate(facts(changed_files=changed), CONFIG)
    size = result(report, 12)
    assert size.passed
    assert size.warning
    assert report.state == "success"
    assert report.label == "risky"


def test_description_link_is_optional_when_configured():
    config = replace(CONFIG, gate=replace(CONFIG.gate, require_linked_issue=False))
    assert result(gate.evaluate(facts(body="Useful description"), config), 2).passed


def test_approval_is_optional_when_configured():
    config = replace(CONFIG, gate=replace(CONFIG.gate, require_approval=False))
    assert result(gate.evaluate(facts(reviews=()), config), 5).passed


def test_latest_review_state_replaces_old_approval():
    reviews = (
        gate.ReviewFact("reviewer", "APPROVED", "2026-08-07T09:00:00Z", "abc123"),
        gate.ReviewFact("reviewer", "CHANGES_REQUESTED", "2026-08-07T10:00:00Z", "abc123"),
    )
    assert not result(gate.evaluate(facts(reviews=reviews), CONFIG), 5).passed


def test_codeowners_approval_passes():
    report = gate.evaluate(facts(codeowners="src/ghd/* @reviewer"), CONFIG)
    assert result(report, 8).passed


def test_missing_codeowners_file_is_skipped():
    check = result(gate.evaluate(facts(codeowners=""), CONFIG), 8)
    assert check.passed
    assert "skipped" in check.detail


@pytest.mark.parametrize("path", ["key.pem", ".env", "config/.env.local"])
def test_each_forbidden_path_form_fails(path: str):
    report = gate.evaluate(facts(changed_files=(gate.ChangedFile(path),)), CONFIG)
    assert not result(report, 10).passed


def test_non_required_failed_check_does_not_fail_ci():
    checks = (gate.CheckFact("optional", "failure", required=False),)
    assert result(gate.evaluate(facts(checks=checks), CONFIG), 4).passed


def test_render_comment_starts_with_sticky_marker():
    rendered = gate.render_comment(gate.evaluate(facts(), CONFIG))
    assert rendered.startswith("<!-- ghd:merge-safety -->")
    assert "| 1 | Title | PASS |" in rendered


def test_find_sticky_comment(monkeypatch):
    monkeypatch.setattr(gate.gh, "api", lambda *args, **kwargs: [
        {"id": 1, "body": "ordinary"},
        {"id": 2, "body": f"{gate.STICKY_MARKER}\nreport"},
    ])
    assert gate.find_sticky_comment("ghd", 3) == 2


def test_find_sticky_comment_returns_none(monkeypatch):
    monkeypatch.setattr(gate.gh, "api", lambda *args, **kwargs: [])
    assert gate.find_sticky_comment("ghd", 3) is None


def test_publish_dry_run_makes_no_gh_call(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("gh must not be called")

    monkeypatch.setattr(gate.gh, "api", forbidden)
    monkeypatch.setattr(gate.gh, "run", forbidden)
    output = gate.publish("ghd", 3, gate.evaluate(facts(), CONFIG))
    assert output.startswith("[dry-run]")


def test_publish_updates_existing_sticky_comment(monkeypatch):
    api_calls = []
    run_calls = []
    audit_calls = []

    def fake_api(path, **kwargs):
        api_calls.append(path)
        if path.endswith("/comments"):
            return [{"id": 42, "body": gate.STICKY_MARKER}]
        if path.endswith("/issues/3"):
            return {"labels": [{"name": "bug"}, {"name": "needs-work"}]}
        return None

    monkeypatch.setattr(gate.gh, "api", fake_api)
    monkeypatch.setattr(gate.gh, "run", lambda args: run_calls.append(args) or "")
    monkeypatch.setattr(gate.audit, "append",
                        lambda *args, **kwargs: audit_calls.append((args, kwargs)))
    output = gate.publish("ghd", 3, gate.evaluate(facts(), CONFIG), dry_run=False)
    assert "comment updated" in output
    assert any(
        "PATCH" in call and any(item.endswith("/issues/comments/42") for item in call)
        for call in run_calls
    )
    assert not any(
        "POST" in call and any(item.endswith("/comments") for item in call)
        for call in run_calls
    )
    label_call = next(call for call in run_calls if "PUT" in call)
    assert "labels[]=bug" in label_call
    assert "labels[]=safe-to-merge" in label_call
    assert "labels[]=needs-work" not in label_call
    assert any(call[0][:3] == ("status_write", "Emirfs/ghd", 3) for call in audit_calls)


def test_fetch_facts_collects_api_data(monkeypatch):
    encoded = "c3JjL2doZC8qIEByZXZpZXdlcg=="

    def fake_api(path, **kwargs):
        if path.endswith("/pulls/3"):
            return {
                "title": "feat: gate",
                "body": "Closes #3",
                "mergeable_state": "clean",
                "user": {"login": "author"},
                "head": {"sha": "head"},
                "base": {"sha": "base", "ref": "main"},
            }
        if path.endswith("/reviews"):
            return [{"user": {"login": "reviewer"}, "state": "APPROVED"}]
        if path.endswith("/commits"):
            return [{"sha": "head", "commit": {"message": "feat: gate", "committer": {"date": "now"}}}]
        if path.endswith("/files"):
            return [{"filename": "src/ghd/gate.py", "additions": 2, "deletions": 1, "patch": "+safe"}]
        if path.endswith("/required_status_checks"):
            return {"contexts": ["test"]}
        if path.endswith("/check-runs"):
            return {"check_runs": [{"name": "test", "conclusion": "success"}]}
        if path.endswith("/statuses"):
            return []
        if "/contents/.github/CODEOWNERS" in path:
            return {"content": encoded}
        raise AssertionError(path)

    monkeypatch.setattr(gate.gh, "api", fake_api)
    collected = gate.fetch_facts("ghd", 3)
    assert collected.repo == "Emirfs/ghd"
    assert collected.head_sha == "head"
    assert collected.checks == (gate.CheckFact("test", "success"),)
    assert collected.changed_files[0].path == "src/ghd/gate.py"
    assert "@reviewer" in collected.codeowners
