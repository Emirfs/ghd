from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from ghd import engines
from ghd.config import Config
from ghd.engines import base

CONFIG = Config(
    engines={"review": "codex_review", "triage": "ollama", "implement": "codex"},
    engine_settings={
        "omp": {"bin": "omp", "extra_args": ["-p", "--no-session"],
                 "model": "google-antigravity/gemini-3.6-flash-high"},
        "codex_review": {"bin": "codex", "extra_args": ["exec", "--skip-git-repo-check",
                                                          "--sandbox", "read-only", "--ephemeral"],
                         "model": "gpt-5.6-terra"},
        "ollama": {"bin": "ollama", "model": "qwen3:4b"},
    },
)


@pytest.fixture
def fake_run(monkeypatch):
    """`subprocess.run`'ı yakalar — gerçek CLI çalıştırılmaz."""
    calls: list[dict] = []

    def run(command, **kwargs):
        calls.append({"command": command, **kwargs})
        return subprocess.CompletedProcess(command, run.returncode,
                                           stdout=run.stdout, stderr=run.stderr)

    run.returncode = 0
    run.stdout = "bulgu yok"
    run.stderr = ""
    monkeypatch.setattr(base.subprocess, "run", run)
    return calls, run


class TestBuild:
    def test_config_overrides_defaults(self):
        engine = engines.build("omp", CONFIG)
        assert engine.bin == "omp"
        assert engine.model == "google-antigravity/gemini-3.6-flash-high"
        assert engine.extra_args == ("-p", "--no-session")

    def test_defaults_apply_without_config_entry(self):
        engine = engines.build("codex", Config())
        assert engine.bin == "codex"
        assert engine.extra_args == ("exec",)

    def test_unknown_engine_falls_back_to_its_name(self):
        assert engines.build("yenimotor", Config()).bin == "yenimotor"

    def test_for_job_uses_mapping(self):
        engine = engines.for_job("review", CONFIG)
        assert engine.name == "codex_review"
        assert engine.bin == "codex"
        assert engine.model == "gpt-5.6-terra"

    def test_review_profile_does_not_change_implement_profile(self):
        engine = engines.for_job("implement", CONFIG)
        assert engine.name == "codex"
        assert engine.model == ""

    def test_unmapped_job_raises(self):
        with pytest.raises(engines.EngineError):
            engines.for_job("bilinmeyen", CONFIG)


class TestCommandShape:
    def test_model_is_passed_with_flag(self):
        command = engines.build("omp", CONFIG).build_command("PROMPT", Path("p.md"))
        assert command == ["omp", "-p", "--no-session", "--model",
                           "google-antigravity/gemini-3.6-flash-high", "@p.md"]

    def test_review_uses_terra_in_read_only_ephemeral_mode(self):
        command = engines.for_job("review", CONFIG).build_command("PROMPT")
        assert command == [
            "codex", "exec", "--skip-git-repo-check", "--sandbox", "read-only", "--ephemeral",
            "--model", "gpt-5.6-terra", "PROMPT",
        ]

    def test_ollama_takes_model_positionally_and_prompt_on_stdin(self):
        engine = engines.build("ollama", CONFIG)
        assert engine.prompt_via_stdin
        assert engine.build_command("PROMPT") == ["ollama", "run", "qwen3:4b"]

    def test_empty_model_flag_survives_config_merge(self):
        # "" bayraksiz demek; `or` ile birlesirse yanlislikla --model olur.
        assert engines.build("ollama", CONFIG).model_flag == ""


class TestRun:
    def test_returns_stdout(self, fake_run):
        result = engines.build("omp", CONFIG).run("PROMPT", dry_run=False)
        assert result.ok
        assert result.output == "bulgu yok"

    def test_dry_run_starts_no_process(self, fake_run):
        calls, _ = fake_run
        result = engines.build("omp", CONFIG).run("PROMPT", dry_run=True)
        assert result.ok
        assert calls == []

    def test_stdin_engine_gets_prompt_as_input(self, fake_run):
        calls, _ = fake_run
        engines.build("ollama", CONFIG).run("PROMPT", dry_run=False)
        assert calls[0]["input"] == "PROMPT"

    def test_arg_engine_gets_no_stdin(self, fake_run):
        calls, _ = fake_run
        engines.build("omp", CONFIG).run("PROMPT", dry_run=False)
        assert calls[0]["input"] is None

    def test_nonzero_exit_is_failure(self, fake_run):
        _, run = fake_run
        run.returncode = 1
        run.stderr = "model bulunamadi"
        result = engines.build("omp", CONFIG).run("PROMPT", dry_run=False)
        assert not result
        assert "model bulunamadi" in result.reason

    def test_omp_stale_clients_runtime_is_removed_and_retried(self, monkeypatch, tmp_path):
        clients = Path.home() / ".omp" / "run" / "daemons" / "deadbeef" / "clients"
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            if len(calls) == 1:
                return subprocess.CompletedProcess(
                    command, 1, stdout="",
                    stderr=f"EEXIST: file already exists, mkdir '{clients}'",
                )
            return subprocess.CompletedProcess(command, 0, stdout="ok", stderr="")

        removed = []
        moved = []
        monkeypatch.setattr(base.subprocess, "run", run)
        monkeypatch.setattr(base.os, "replace",
                            lambda source, target: moved.append((source, target)))
        monkeypatch.setattr(base.shutil, "rmtree", lambda path: removed.append(path))
        result = engines.build("omp", CONFIG).run("PROMPT", dry_run=False)
        assert result.ok
        assert len(calls) == 2
        assert moved[0][0] == clients.parent
        assert removed == [moved[0][1]]

    def test_omp_does_not_remove_runtime_outside_home(self, monkeypatch, tmp_path):
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(
                command, 1, stdout="",
                stderr=f"EEXIST: file already exists, mkdir '{tmp_path / 'clients'}'",
            )

        monkeypatch.setattr(base.subprocess, "run", run)
        monkeypatch.setattr(base.os, "replace",
                            lambda source, target: pytest.fail(f"unexpected move: {source}"))
        monkeypatch.setattr(base.shutil, "rmtree",
                            lambda path: pytest.fail(f"unexpected delete: {path}"))
        result = engines.build("omp", CONFIG).run("PROMPT", dry_run=False)
        assert not result
        assert len(calls) == 1

    def test_omp_retries_locked_runtime_cleanup(self, monkeypatch):
        clients = Path.home() / ".omp" / "run" / "daemons" / "deadbeef" / "clients"
        moves = []
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(
                command, 1 if len(calls) == 1 else 0,
                stdout="ok" if len(calls) == 2 else "",
                stderr=(f"EEXIST: file already exists, mkdir '{clients}'"
                        if len(calls) == 1 else ""),
            )

        def move(source, target):
            moves.append((source, target))
            if len(moves) == 1:
                raise PermissionError("locked")

        monkeypatch.setattr(base.subprocess, "run", run)
        monkeypatch.setattr(base.os, "replace", move)
        monkeypatch.setattr(base.shutil, "rmtree", lambda path: None)
        monkeypatch.setattr(base.time, "sleep", lambda seconds: None)
        assert engines.build("omp", CONFIG).run("PROMPT", dry_run=False).ok
        assert len(moves) == 2

    def test_missing_binary_is_reported(self, monkeypatch):
        def boom(*args, **kwargs):
            raise FileNotFoundError

        monkeypatch.setattr(base.subprocess, "run", boom)
        result = engines.build("omp", CONFIG).run("PROMPT", dry_run=False)
        assert not result
        assert "bulunamadi" in result.reason

    def test_timeout_is_reported_not_raised(self, monkeypatch):
        def boom(*args, **kwargs):
            raise subprocess.TimeoutExpired(cmd="omp", timeout=60)

        monkeypatch.setattr(base.subprocess, "run", boom)
        result = engines.build("omp", CONFIG).run("PROMPT", timeout_minutes=1, dry_run=False)
        assert not result
        assert "zaman asimi" in result.reason

    def test_timeout_is_converted_to_seconds(self, fake_run):
        calls, _ = fake_run
        engines.build("omp", CONFIG).run("PROMPT", timeout_minutes=3, dry_run=False)
        assert calls[0]["timeout"] == 180

    def test_guard_blocks_a_dangerous_engine_command(self, fake_run):
        calls, _ = fake_run
        engine = engines.Engine(name="kotu", bin="git", extra_args=("push", "--force"))
        result = engine.run("PROMPT", dry_run=False)
        assert not result
        assert "guard" in result.reason
        assert calls == []

    def test_cwd_is_passed_through(self, fake_run, tmp_path: Path):
        calls, _ = fake_run
        engines.build("omp", CONFIG).run("PROMPT", cwd=tmp_path, dry_run=False)
        assert calls[0]["cwd"] == str(tmp_path)


class TestTruncate:
    def test_short_prompt_untouched(self):
        assert base.truncate_prompt("kisa", limit=100) == "kisa"

    def test_long_prompt_keeps_both_ends(self):
        text = "BAS" + "x" * 500 + "SON"
        cut = base.truncate_prompt(text, limit=200)
        assert len(cut) < len(text)
        assert cut.startswith("BAS")
        assert cut.endswith("SON")
        assert "kirpildi" in cut

    def test_run_truncates_before_calling(self, fake_run, monkeypatch):
        calls, _ = fake_run
        monkeypatch.setattr(base, "MAX_PROMPT_CHARS", 100)
        engines.build("omp", CONFIG).run("y" * 5_000, dry_run=False)
        assert len(calls[0]["command"][-1]) <= 100


class TestPromptFile:
    """omp uzun prompt'u argüman olarak alinca cokuyor; @dosya ile veriliyor."""

    def test_omp_uses_file_prefix_by_default(self):
        assert engines.build("omp", Config()).prompt_file_prefix == "@"

    def test_prompt_goes_to_a_file_not_the_argv(self, fake_run):
        calls, _ = fake_run
        engines.build("omp", CONFIG).run("UZUN " * 5_000, dry_run=False)
        argument = calls[0]["command"][-1]
        assert argument.startswith("@")
        assert "UZUN" not in argument

    def test_file_contains_the_prompt_and_is_removed(self, monkeypatch):
        seen: dict = {}

        def run(command, **kwargs):
            path = Path(command[-1][1:])
            seen["path"] = path
            seen["content"] = path.read_text(encoding="utf-8")
            return subprocess.CompletedProcess(command, 0, stdout="ok", stderr="")

        monkeypatch.setattr(base.subprocess, "run", run)
        engines.build("omp", CONFIG).run("PROMPT ICERIGI", dry_run=False)
        assert seen["content"] == "PROMPT ICERIGI"
        assert not seen["path"].exists()

    def test_file_is_removed_even_when_the_engine_fails(self, monkeypatch):
        seen: dict = {}

        def boom(command, **kwargs):
            seen["path"] = Path(command[-1][1:])
            raise subprocess.TimeoutExpired(cmd="omp", timeout=1)

        monkeypatch.setattr(base.subprocess, "run", boom)
        result = engines.build("omp", CONFIG).run("PROMPT", dry_run=False)
        assert not result
        assert not seen["path"].exists()

    def test_dry_run_creates_no_file(self, fake_run):
        calls, _ = fake_run
        result = engines.build("omp", CONFIG).run("PROMPT", dry_run=True)
        assert result.ok
        assert calls == []


class TestCleanOutput:
    def test_ansi_spinner_is_stripped(self):
        assert base.clean_output("\x1b[?25l\x1b[1G bulgu \x1b[K\x1b[?25h") == "bulgu"

    def test_thinking_block_is_dropped(self):
        assert base.clean_output("Thinking...\n...done thinking.\n\nPONG") == "PONG"

    def test_plain_output_survives(self):
        assert base.clean_output("  guard.py:10: bug  ") == "guard.py:10: bug"

    def test_run_cleans_before_returning(self, fake_run):
        _, run = fake_run
        run.stdout = "\x1b[?25lThinking\n...done thinking.\n\nguard.py:10: bug"
        result = engines.build("ollama", CONFIG).run("PROMPT", dry_run=False)
        assert result.output == "guard.py:10: bug"


class TestCommandText:
    def test_long_tokens_are_shortened(self):
        text = base.command_text(["omp", "-p", "z" * 200])
        assert len(text) < 100
        assert text.startswith("omp -p")
