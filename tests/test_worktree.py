from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from ghd import worktree


def git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    )
    return result.stdout


@pytest.fixture
def remote(tmp_path: Path) -> Path:
    """Uzak taklidi: bare repo + tek commit."""
    bare = tmp_path / "origin.git"
    bare.mkdir()
    git(bare, "init", "--bare", "-b", "main")

    seed = tmp_path / "seed"
    seed.mkdir()
    git(seed, "init", "-b", "main")
    git(seed, "config", "user.email", "test@example.com")
    git(seed, "config", "user.name", "test")
    (seed / "README.md").write_text("x", encoding="utf-8")
    git(seed, "add", "README.md")
    git(seed, "commit", "-m", "init")
    git(seed, "remote", "add", "origin", str(bare))
    git(seed, "push", "-u", "origin", "main")
    return bare


@pytest.fixture
def state(tmp_path: Path, remote: Path, monkeypatch) -> Path:
    """`~/.ghd` taklidi; klon hazır kurulur, ağ çağrısı yok."""
    state_dir = tmp_path / "ghdstate"
    clone = worktree.repo_path(state_dir, "Emirfs/ghd")
    clone.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "clone", str(remote), str(clone)],
                   capture_output=True, text=True, check=True)
    git(clone, "config", "user.email", "test@example.com")
    git(clone, "config", "user.name", "test")

    monkeypatch.setattr(worktree.gh, "default_branch", lambda repo: "main")
    return state_dir


class TestSlugify:
    def test_lowercases_and_dashes(self):
        assert worktree.slugify("Poller + kuyruk") == "poller-kuyruk"

    def test_strips_edges(self):
        assert worktree.slugify("--bosluk--") == "bosluk"

    def test_truncates(self):
        assert len(worktree.slugify("a" * 200)) <= worktree.SLUG_MAX

    def test_empty_falls_back(self):
        assert worktree.slugify("") == "is"
        assert worktree.slugify("///") == "is"

    @pytest.mark.parametrize("text", ["a..b", "a@{b", "a//b", 'a<b>c:"d|e?f*g'])
    def test_no_unsafe_sequences(self, text: str):
        slug = worktree.slugify(text)
        assert not any(bad in slug for bad in worktree._BAD_REF)
        assert all(c.isalnum() or c in "._-" for c in slug)


class TestNames:
    def test_branch_name(self):
        assert worktree.branch_name(4, "guard + worktree") == "agent/4-guard-worktree"

    def test_worktree_path_is_under_state_dir(self, tmp_path: Path):
        path = worktree.worktree_path(tmp_path, "Emirfs/ghd", 4)
        assert path == tmp_path / "wt" / "emirfs-ghd" / "4"

    def test_repo_path_never_touches_projects(self, tmp_path: Path):
        path = worktree.repo_path(tmp_path, "Emirfs/ghd")
        assert path.is_relative_to(tmp_path)
        assert "Projects" not in str(path)


class TestCreate:
    def test_creates_worktree_on_new_branch(self, state: Path):
        tree = worktree.create(state, "Emirfs/ghd", 4, "guard")
        assert tree.exists
        assert tree.branch == "agent/4-guard"
        assert (tree.path / "README.md").is_file()
        assert tree.git("rev-parse", "--abbrev-ref", "HEAD").strip() == "agent/4-guard"

    def test_base_branch_is_not_assumed(self, state: Path, monkeypatch):
        asked: list[str] = []
        monkeypatch.setattr(worktree.gh, "default_branch",
                            lambda repo: asked.append(repo) or "main")
        worktree.create(state, "Emirfs/ghd", 5, "x")
        assert asked == ["Emirfs/ghd"]

    def test_dry_run_writes_nothing(self, state: Path):
        tree = worktree.create(state, "Emirfs/ghd", 6, "x", dry_run=True)
        assert not tree.exists

    def test_existing_worktree_is_replaced(self, state: Path):
        first = worktree.create(state, "Emirfs/ghd", 7, "x")
        (first.path / "kirli.txt").write_text("a", encoding="utf-8")
        second = worktree.create(state, "Emirfs/ghd", 7, "x")
        assert second.path == first.path
        assert not (second.path / "kirli.txt").exists()

    def test_two_jobs_get_separate_trees(self, state: Path):
        first = worktree.create(state, "Emirfs/ghd", 8, "a")
        second = worktree.create(state, "Emirfs/ghd", 9, "b")
        assert first.path != second.path
        assert first.exists and second.exists


class TestRemove:
    def test_remove_deletes_directory(self, state: Path):
        tree = worktree.create(state, "Emirfs/ghd", 10, "x")
        worktree.remove(state, "Emirfs/ghd", 10)
        assert not tree.path.exists()

    def test_branch_survives_removal(self, state: Path):
        worktree.create(state, "Emirfs/ghd", 11, "x")
        worktree.remove(state, "Emirfs/ghd", 11)
        branches = git(worktree.repo_path(state, "Emirfs/ghd"), "branch", "--list")
        assert "agent/11-x" in branches

    def test_remove_is_idempotent(self, state: Path):
        worktree.create(state, "Emirfs/ghd", 12, "x")
        worktree.remove(state, "Emirfs/ghd", 12)
        worktree.remove(state, "Emirfs/ghd", 12)

    def test_dry_run_keeps_tree(self, state: Path):
        tree = worktree.create(state, "Emirfs/ghd", 13, "x")
        worktree.remove(state, "Emirfs/ghd", 13, dry_run=True)
        assert tree.exists

    def test_orphan_directory_is_cleaned(self, state: Path):
        path = worktree.worktree_path(state, "Emirfs/ghd", 14)
        path.mkdir(parents=True)
        (path / "artik.txt").write_text("x", encoding="utf-8")
        worktree.remove(state, "Emirfs/ghd", 14)
        assert not path.exists()


class TestSession:
    def test_cleans_up_on_success(self, state: Path):
        with worktree.session(state, "Emirfs/ghd", 15, "x") as tree:
            path = tree.path
            assert tree.exists
        assert not path.exists()

    def test_cleans_up_on_error(self, state: Path):
        with pytest.raises(RuntimeError):
            with worktree.session(state, "Emirfs/ghd", 16, "x") as tree:
                path = tree.path
                raise RuntimeError("motor coktu")
        assert not path.exists()
        assert worktree.list_worktrees(worktree.repo_path(state, "Emirfs/ghd")) == [
            worktree.repo_path(state, "Emirfs/ghd")
        ]

    def test_keep_leaves_tree_for_inspection(self, state: Path):
        with worktree.session(state, "Emirfs/ghd", 17, "x", keep=True) as tree:
            path = tree.path
        assert path.exists()


class TestRevisionSession:
    def test_checks_out_verified_remote_head_and_cleans_up(self, state: Path):
        clone = worktree.repo_path(state, "Emirfs/ghd")
        git(clone, "switch", "-c", "fix/review")
        (clone / "fix.txt").write_text("fixed", encoding="utf-8")
        git(clone, "add", "fix.txt")
        git(clone, "commit", "-m", "fix: seed review branch")
        head_sha = git(clone, "rev-parse", "HEAD").strip()
        git(clone, "push", "origin", "fix/review")
        git(clone, "switch", "main")

        with worktree.revision_session(
            state, "Emirfs/ghd", 18, "fix/review", head_sha,
        ) as tree:
            path = tree.path
            assert tree.git("rev-parse", "HEAD").strip() == head_sha
            assert tree.git("rev-parse", "--abbrev-ref", "HEAD").strip() == "HEAD"

        assert not path.exists()

    def test_rejects_changed_remote_head(self, state: Path):
        with pytest.raises(worktree.WorktreeError, match="PR head degisti"):
            worktree.create_revision(state, "Emirfs/ghd", 18, "main", "deadbee")


class TestEnsureClone:
    def test_existing_clone_is_reused(self, state: Path, monkeypatch):
        def boom(*args, **kwargs):
            raise AssertionError("klon zaten var, gh cagrilmamali")

        monkeypatch.setattr(worktree.gh, "run", boom)
        assert worktree.ensure_clone(state, "Emirfs/ghd").is_dir()

    def test_clone_failure_is_wrapped(self, tmp_path: Path, monkeypatch):
        def boom(*args, **kwargs):
            raise worktree.gh.GhError(["repo", "clone"], 1, "not found")

        monkeypatch.setattr(worktree.gh, "run", boom)
        with pytest.raises(worktree.WorktreeError):
            worktree.ensure_clone(tmp_path, "Emirfs/yok")
