from __future__ import annotations

import json

import pytest

from ghd import gh


@pytest.fixture
def recorder(monkeypatch):
    """`gh` çağrılarını kaydeder, sabit stdout döner."""
    calls: list[list[str]] = []

    def fake_run(args, *, timeout=gh.DEFAULT_TIMEOUT, check=True):
        calls.append(args)
        return fake_run.stdout

    fake_run.stdout = "{}"
    monkeypatch.setattr(gh, "run", fake_run)
    return calls, fake_run


class TestApi:
    def test_read_without_params_stays_default(self, recorder):
        calls, fake = recorder
        fake.stdout = '{"a": 1}'
        assert gh.api("/repos/x/y") == {"a": 1}
        assert "-X" not in calls[0]

    def test_params_force_get(self, recorder):
        calls, _ = recorder
        gh.api("/search/issues", params={"q": "is:open"})
        assert calls[0][:3] == ["api", "-X", "GET"]
        assert "q=is:open" in calls[0]

    def test_empty_output_is_none(self, recorder):
        calls, fake = recorder
        fake.stdout = "   "
        assert gh.api("/repos/x/y") is None

    def test_paginate_flattens_chunks(self, recorder):
        calls, fake = recorder
        fake.stdout = "[{'x': 1}]".replace("'", '"') + "\n" + '[{"x": 2}]'
        assert gh.api("/repos/x/y/issues", paginate=True) == [{"x": 1}, {"x": 2}]

    def test_paginate_unwraps_search_items(self, recorder):
        calls, fake = recorder
        fake.stdout = json.dumps({"items": [{"n": 1}]}) + json.dumps({"items": [{"n": 2}]})
        assert gh.api("/search/issues", paginate=True) == [{"n": 1}, {"n": 2}]


class TestSearchIssues:
    def test_query_is_sent_as_get(self, recorder):
        calls, fake = recorder
        fake.stdout = json.dumps({"items": [{"number": 1}]})
        assert gh.search_issues("repo:Emirfs/ghd is:open") == [{"number": 1}]
        assert calls[0][:3] == ["api", "-X", "GET"]
        assert "q=repo:Emirfs/ghd is:open" in calls[0]

    def test_per_page_is_capped_at_100(self, recorder):
        calls, fake = recorder
        fake.stdout = json.dumps({"items": []})
        gh.search_issues("q", limit=500)
        assert "per_page=100" in calls[0]


class TestEnsureLabel:
    def test_dry_run_makes_no_call(self, recorder):
        calls, _ = recorder
        assert gh.ensure_label("Emirfs/ghd", "agent:go", "aciklama", dry_run=True).startswith("[dry-run]")
        assert calls == []

    def test_uses_force_so_it_is_idempotent(self, recorder):
        calls, _ = recorder
        gh.ensure_label("Emirfs/ghd", "agent:go", "aciklama")
        assert "--force" in calls[0]

    def test_failure_is_reported_not_raised(self, monkeypatch):
        def boom(args, **kwargs):
            raise gh.GhError(args, 1, "already exists")

        monkeypatch.setattr(gh, "run", boom)
        assert "basarisiz" in gh.ensure_label("Emirfs/ghd", "agent:go", "x")
