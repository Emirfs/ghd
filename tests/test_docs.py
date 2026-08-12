from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

import pytest

from ghd import cli, dispatch, docs
from ghd.config import Config, DaemonConfig
from ghd.engines.base import EngineResult


RULES = "# Rules\n\nDo not merge."
CONFIG = Config(
    daemon=DaemonConfig(job_timeout_minutes=7),
    engines={"docs_sync": "omp"},
)


def write(path: Path, text: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def kinds(root: Path) -> set[str]:
    return {signal.kind for signal in docs.detect(root, RULES)}


def test_no_signal(tmp_path: Path):
    write(tmp_path / "README.md", "# Project\n")
    write(tmp_path / "CONTEXT.md", "Modules: `app.py`\n")
    write(tmp_path / "src/app.py")
    assert docs.detect(tmp_path, RULES) == []


def test_readme_missing_path_signal(tmp_path: Path):
    write(tmp_path / "README.md", "See `docs/setup.md`.\n")
    assert "missing_path" in kinds(tmp_path)


def test_readme_missing_install_file_signal(tmp_path: Path):
    write(tmp_path / "README.md", "Copy `config.example.toml` first.\n")
    assert "missing_path" in kinds(tmp_path)


def test_external_state_path_is_not_repo_path(tmp_path: Path):
    write(tmp_path / "README.md", "State lives at `~/.ghd/STOP`.\n")
    assert "missing_path" not in kinds(tmp_path)


def test_readme_missing_script_signal(tmp_path: Path):
    write(tmp_path / "README.md", "Run `npm run check`.\n")
    write(tmp_path / "package.json", '{"scripts":{"test":"vitest"}}')
    assert "missing_command" in kinds(tmp_path)


def test_agents_core_mismatch_is_warning(tmp_path: Path):
    write(tmp_path / "AGENTS.md", """<!-- ghd:core:start -->
old rules
<!-- ghd:core:end -->
""")
    signal = docs.detect(tmp_path, RULES)[0]
    assert signal.kind == "core_mismatch"
    assert signal.warning_only


@pytest.mark.parametrize(("context", "files", "expected"), [
    ("`src/missing.py`", (), "context_missing_module"),
    ("", ("src/new.py",), "context_unlisted_module"),
])
def test_context_module_signals(tmp_path: Path, context, files, expected):
    write(tmp_path / "CONTEXT.md", context)
    for file in files:
        write(tmp_path / file)
    assert expected in kinds(tmp_path)


class Tree:
    branch = "agent/0-docs-sync"

    def __init__(self, path: Path):
        self.path = path

    def git(self, *args: str) -> str:
        if args[0] == "ls-files":
            return ""
        if args[0] == "diff":
            return "--- a/README.md\n+++ b/README.md\n-old\n+new\n"
        if args[:2] == ("status", "--porcelain"):
            return " M README.md\0"
        return ""


@pytest.fixture
def flow(monkeypatch, tmp_path: Path):
    tree = Tree(tmp_path)
    events = []

    @contextmanager
    def session(*args, **kwargs):
        yield tree

    class Engine:
        name = "omp"

        def run(self, prompt, **kwargs):
            events.append("engine")
            return EngineResult("omp", output="updated")

    monkeypatch.setattr(docs, "_read_rules", lambda config: RULES)
    monkeypatch.setattr(docs.engines, "for_job", lambda kind, config: Engine())
    monkeypatch.setattr(docs.worktree, "session", session)
    monkeypatch.setattr(docs.worktree, "revision_session", session)
    monkeypatch.setattr(docs.publish, "commit_changes",
                        lambda *args, **kwargs: events.append("commit"))
    monkeypatch.setattr(docs.publish, "push_branch",
                        lambda *args, **kwargs: events.append("push"))
    monkeypatch.setattr(docs.publish, "push_existing_branch",
                        lambda *args, **kwargs: events.append("push-existing"))
    monkeypatch.setattr(docs, "_create_docs_pr",
                        lambda *args, **kwargs: events.append("pr") or "new-pr")
    monkeypatch.setattr(docs, "_find_docs_pr", lambda repo, branch: None)
    return tree, events


def test_no_signal_opens_no_pr(flow, monkeypatch):
    _, events = flow
    monkeypatch.setattr(docs, "detect", lambda root, rules: [])
    outcome = docs.sync("Emirfs/ghd", CONFIG, dry_run=False)
    assert outcome.ok
    assert events == []
    assert "PR acilmadi" in outcome.detail


def test_existing_docs_pr_is_updated_not_reopened(flow, monkeypatch):
    _, events = flow
    monkeypatch.setattr(docs, "detect", lambda root, rules: [
        docs.Signal("missing_path", "README.md: `old.md` yok"),
    ])
    monkeypatch.setattr(docs, "_find_docs_pr", lambda repo, branch: {
        "url": "existing-pr", "head_sha": "abc1234",
    })
    outcome = docs.sync("Emirfs/ghd", CONFIG, dry_run=False)
    assert outcome.ok
    assert events == ["engine", "commit", "push-existing"]
    assert "existing-pr" in outcome.detail


def test_core_warning_does_not_run_engine_or_open_pr(flow, monkeypatch):
    _, events = flow
    monkeypatch.setattr(docs, "detect", lambda root, rules: [
        docs.Signal("core_mismatch", "run sync", warning_only=True),
    ])
    assert docs.sync("Emirfs/ghd", CONFIG, dry_run=False).ok
    assert events == []


def test_cli_docs_defaults_to_dry_run(monkeypatch):
    seen = {}
    monkeypatch.setattr(cli.config_mod, "load", lambda path=None: CONFIG)
    monkeypatch.setattr(
        cli.docs, "sync",
        lambda repo, cfg, *, dry_run=True:
        seen.update(repo=repo, dry_run=dry_run) or docs.SyncResult(True, "plan"),
    )
    assert cli.main(["docs", "ghd"]) == 0
    assert seen == {"repo": "Emirfs/ghd", "dry_run": True}
