from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from ghd import layout, scaffold


def git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    )
    return result.stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-b", "main")
    git(tmp_path, "config", "user.email", "test@example.com")
    git(tmp_path, "config", "user.name", "test")
    return tmp_path


def commit_all(root: Path, message: str = "init") -> None:
    git(root, "add", "-A")
    git(root, "commit", "-m", message)


class TestDetectType:
    def test_stm32_wins_over_generic(self):
        assert layout.detect_type({"proj.ioc", "package.json"}) == "stm32"

    def test_falls_back_to_docs(self):
        assert layout.detect_type({"NOTES.md"}) == "docs"

    def test_kicad(self):
        assert layout.detect_type({"board.kicad_pro"}) == "kicad"


class TestBuildPlan:
    def test_creates_missing_root_files(self, repo: Path):
        (repo / "README.md").write_text("x", encoding="utf-8")
        plan = scaffold.build_plan(repo)
        created = {rel for rel, _ in plan.creates}
        assert created == {"AGENTS.md", "CONTEXT.md", "CLAUDE.md", ".gitignore"}

    def test_claude_md_points_at_agents_md(self, repo: Path):
        plan = scaffold.build_plan(repo)
        content = dict(plan.creates)["CLAUDE.md"]
        assert content.strip() == "AGENTS.md"

    def test_moves_docs_and_assets(self, repo: Path):
        for name in layout.REQUIRED_ROOT_FILES:
            (repo / name).write_text("x", encoding="utf-8")
        (repo / "DESIGN.md").write_text("d", encoding="utf-8")
        (repo / "logo.png").write_bytes(b"\x89PNG")
        plan = scaffold.build_plan(repo)
        assert ("DESIGN.md", "docs/DESIGN.md") in plan.moves
        assert ("logo.png", "assets/logo.png") in plan.moves
        assert plan.compliant

    def test_required_root_files_are_never_moved(self, repo: Path):
        for name in layout.REQUIRED_ROOT_FILES:
            (repo / name).write_text("x", encoding="utf-8")
        plan = scaffold.build_plan(repo)
        assert plan.moves == []
        assert plan.creates == []

    def test_source_extension_stays_at_root(self, repo: Path):
        (repo / "package.json").write_text("{}", encoding="utf-8")
        (repo / "main.js").write_text("//", encoding="utf-8")
        plan = scaffold.build_plan(repo)
        assert not any(src == "main.js" for src, _ in plan.moves)

    def test_script_moves_when_language_differs(self, repo: Path):
        (repo / "pyproject.toml").write_text("[project]", encoding="utf-8")
        (repo / "helper.ps1").write_text("#", encoding="utf-8")
        plan = scaffold.build_plan(repo)
        assert ("helper.ps1", "tools/helper.ps1") in plan.moves

    def test_file_named_in_build_config_is_skipped(self, repo: Path):
        (repo / "package.json").write_text('{"build":{"icon":"icon.png"}}', encoding="utf-8")
        (repo / "icon.png").write_bytes(b"\x89PNG")
        plan = scaffold.build_plan(repo)
        assert not any(src == "icon.png" for src, _ in plan.moves)
        assert ("icon.png", "derleme yapilandirmasinda geciyor") in plan.skips

    def test_protected_dirs_are_untouched(self, repo: Path):
        (repo / "proj.ioc").write_text("", encoding="utf-8")
        (repo / "Core").mkdir()
        (repo / "Drivers").mkdir()
        plan = scaffold.build_plan(repo)
        assert plan.moves == []

    def test_dead_dirs_go_to_archive(self, repo: Path):
        (repo / "old").mkdir()
        plan = scaffold.build_plan(repo)
        assert ("old", "archive/old") in plan.moves

    def test_reasoned_exemption_prevents_move(self, repo: Path):
        (repo / "legacy.ps1").write_text("# required at root", encoding="utf-8")
        (repo / ".ghd-layout.toml").write_text(
            '[exemptions]\n"legacy.ps1" = "installer expects this path"\n',
            encoding="utf-8",
        )

        plan = scaffold.build_plan(repo)

        assert not any(src == "legacy.ps1" for src, _ in plan.moves)
        assert ("legacy.ps1", "muaf: installer expects this path") in plan.skips

    def test_exemption_requires_reason(self, repo: Path):
        (repo / ".ghd-layout.toml").write_text(
            '[exemptions]\n"legacy.ps1" = ""\n', encoding="utf-8"
        )

        with pytest.raises(ValueError, match="yol = gerekce"):
            scaffold.build_plan(repo)

    def test_missing_root_file_is_noncompliant(self, repo: Path):
        assert not scaffold.build_plan(repo).compliant


class TestApplyPlan:
    def test_git_mv_preserves_history(self, repo: Path):
        (repo / "DESIGN.md").write_text("d", encoding="utf-8")
        commit_all(repo)

        plan = scaffold.build_plan(repo)
        scaffold.apply_plan(plan)
        commit_all(repo, "chore: standardize project layout")

        log = git(repo, "log", "--follow", "--oneline", "--", "docs/DESIGN.md")
        assert len(log.strip().splitlines()) == 2

    def test_untracked_file_still_moves(self, repo: Path):
        (repo / "notes.md").write_text("n", encoding="utf-8")
        plan = scaffold.build_plan(repo)
        scaffold.apply_plan(plan)
        assert (repo / "docs" / "notes.md").is_file()
        assert not (repo / "notes.md").exists()

    def test_second_run_is_a_no_op(self, repo: Path):
        (repo / "DESIGN.md").write_text("d", encoding="utf-8")
        commit_all(repo)
        scaffold.apply_plan(scaffold.build_plan(repo))
        commit_all(repo, "layout")

        assert scaffold.build_plan(repo).empty
