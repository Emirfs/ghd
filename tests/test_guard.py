from __future__ import annotations

from pathlib import Path

import pytest

from ghd import guard


class TestDeniedCommands:
    @pytest.mark.parametrize("command", [
        "git push --force origin main",
        "git push origin main --force",
        "git push -f origin main",
        "git push --force-with-lease",
        "git reset --hard HEAD~1",
        "git clean -fdx",
        "git branch -D feat/x",
        "git filter-repo --path secrets",
        "git rebase origin/main",
        "gh repo delete Emirfs/ghd",
        "gh pr merge 2 --squash",
        "git merge origin/main",
        "git commit --no-verify -m x",
        "git commit --no-gpg-sign -m x",
    ])
    def test_denied(self, command: str):
        verdict = guard.check_command(command)
        assert not verdict
        assert verdict.reason

    @pytest.mark.parametrize("command", [
        "git push origin agent/4-guard",
        "git push -u origin agent/4-guard",
        "git reset HEAD~1",
        "git clean -n",
        "git branch -d feat/x",
        "git commit -m 'feat: x'",
        "gh pr create --draft",
        "gh pr view 2",
        "pytest -q",
        "git revert abc123",
    ])
    def test_allowed(self, command: str):
        assert guard.check_command(command)

    def test_accepts_argv_list(self):
        assert not guard.check_command(["git", "push", "--force"])

    def test_empty_command_denied(self):
        assert not guard.check_command("")

    def test_verdict_is_falsy_when_denied(self):
        assert bool(guard.check_command("git push --force")) is False


class TestBranchProtection:
    def test_protection_write_denied(self):
        assert not guard.check_command(
            "gh api -X PUT /repos/Emirfs/ghd/branches/main/protection")

    def test_ordinary_api_call_allowed(self):
        assert guard.check_command("gh api /repos/Emirfs/ghd/pulls/2")


class TestDeniedPaths:
    @pytest.mark.parametrize("path", [
        ".github/workflows/ci.yml",
        ".env",
        ".env.local",
        "config/.env.production",
        "certs/server.pem",
        "keys/deploy.key",
        "secrets/auth.json",
        "home/.ssh/id_rsa",
        "id_ed25519.pub",
        ".npmrc",
    ])
    def test_denied(self, path: str):
        assert not guard.check_path(path)

    @pytest.mark.parametrize("path", [
        "src/ghd/guard.py",
        "README.md",
        ".github/ISSUE_TEMPLATE/bug.md",
        "docs/environment.md",
        "tests/test_guard.py",
    ])
    def test_allowed(self, path: str):
        assert guard.check_path(path)


class TestWritesOutside:
    def test_inside_is_fine(self, tmp_path: Path):
        assert not guard.writes_outside(tmp_path / "src" / "a.py", tmp_path)

    def test_relative_path_resolves_against_root(self, tmp_path: Path):
        assert not guard.writes_outside("src/a.py", tmp_path)

    def test_parent_escape_blocked(self, tmp_path: Path):
        assert guard.writes_outside("../../etc/passwd", tmp_path)

    def test_absolute_outside_blocked(self, tmp_path: Path):
        outside = tmp_path.parent / "baska"
        assert guard.writes_outside(outside / "a.py", tmp_path)

    def test_symlink_escape_blocked(self, tmp_path: Path):
        root = tmp_path / "wt"
        root.mkdir()
        outside = tmp_path / "disari"
        outside.mkdir()
        link = root / "kacis"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except OSError:
            pytest.skip("symlink izni yok")
        assert guard.writes_outside(link / "a.py", root)

    def test_check_write_combines_both_rules(self, tmp_path: Path):
        assert guard.check_write("src/a.py", tmp_path)
        assert not guard.check_write("../a.py", tmp_path)
        assert not guard.check_write(".env", tmp_path)


class TestSecretScan:
    @pytest.mark.parametrize("text", [
        "token = 'ghp_" + "a" * 36 + "'",
        "github_pat_" + "b" * 62,
        "aws_key = AKIAIOSFODNN7EXAMPLE",
        "-----BEGIN RSA PRIVATE KEY-----",
        "xoxb-123456789012-abcdefghijkl",
        "AIza" + "c" * 35,
        "sk-" + "d" * 32,
        "sk-ant-" + "e" * 32,
        "postgres://user:parola@localhost:5432/db",
    ])
    def test_detected(self, text: str):
        assert guard.scan_secrets(text)

    @pytest.mark.parametrize("text", [
        "def token_check(token: str) -> bool:",
        "AKIA_PREFIX = 'AKIA'",
        "postgres://localhost:5432/db",
        "sk-",
        "# BEGIN PRIVATE SECTION",
        "password = os.environ['DB_PASSWORD']",
        "ghp_short",
    ])
    def test_not_detected(self, text: str):
        assert guard.scan_secrets(text) == []

    def test_secret_is_masked(self):
        found = guard.scan_secrets("AKIAIOSFODNN7EXAMPLE")
        assert found[0][1] == "AKIA...LE"

    def test_diff_mode_ignores_removed_lines(self):
        diff = "--- a/x\n+++ b/x\n-AKIAIOSFODNN7EXAMPLE\n other\n"
        assert guard.scan_secrets(diff, diff=True) == []

    def test_diff_mode_catches_added_lines(self):
        diff = "--- a/x\n+++ b/x\n+AKIAIOSFODNN7EXAMPLE\n"
        assert guard.scan_secrets(diff, diff=True)


class TestCheckDiff:
    def test_clean_diff_passes(self):
        diff = "--- a/src/ghd/guard.py\n+++ b/src/ghd/guard.py\n+def f():\n+    return 1\n"
        assert guard.check_diff(diff)

    def test_secret_blocks(self):
        diff = "--- a/src/x.py\n+++ b/src/x.py\n+KEY = 'AKIAIOSFODNN7EXAMPLE'\n"
        verdict = guard.check_diff(diff)
        assert not verdict
        assert "sir" in verdict.reason

    def test_forbidden_path_blocks(self):
        diff = "--- a/.github/workflows/ci.yml\n+++ b/.github/workflows/ci.yml\n+on: push\n"
        assert not guard.check_diff(diff)

    def test_changed_paths_strips_git_prefix(self):
        diff = "--- a/src/x.py\n+++ b/src/x.py\n"
        assert guard.changed_paths(diff) == ["src/x.py"]

    def test_changed_paths_skips_dev_null(self):
        diff = "--- /dev/null\n+++ b/src/new.py\n"
        assert guard.changed_paths(diff) == ["src/new.py"]


class TestRuntime:
    def test_under_limit(self):
        assert guard.check_runtime(5.0, 20)

    def test_at_limit_denied(self):
        assert not guard.check_runtime(20.0, 20)

    def test_over_limit_reports_numbers(self):
        verdict = guard.check_runtime(25.5, 20)
        assert "25.5/20" in verdict.detail


class TestFirstViolation:
    def test_returns_first_denial(self):
        verdict = guard.first_violation([
            guard.ALLOWED,
            guard.check_command("git push --force"),
            guard.check_path(".env"),
        ])
        assert not verdict
        assert "force" in verdict.reason

    def test_all_allowed(self):
        assert guard.first_violation([guard.ALLOWED, guard.check_path("README.md")])
