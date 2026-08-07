from __future__ import annotations

from pathlib import Path

from ghd import config as config_mod

EXAMPLE = Path(__file__).resolve().parents[1] / "config.example.toml"


class TestLoad:
    def test_no_config_anywhere_falls_back_to_defaults(self, tmp_path: Path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
        cfg = config_mod.load()
        assert cfg.source is None
        assert cfg.daemon.poll_interval_seconds == 300
        assert cfg.github.owner == "Emirfs"

    def test_example_config_parses(self):
        cfg = config_mod.load(EXAMPLE)
        assert "ghd" in cfg.github.repos
        assert cfg.engines["implement"] == "codex"
        assert cfg.gate.status_context == "ghd/safe-to-merge"

    def test_engine_subtables_are_not_job_types(self):
        cfg = config_mod.load(EXAMPLE)
        assert "omp" not in cfg.engines
        assert cfg.engine_settings["omp"]["bin"] == "omp"

    def test_state_dir_expands_tilde(self):
        cfg = config_mod.load(EXAMPLE)
        assert "~" not in str(cfg.daemon.state_dir)
        assert cfg.daemon.db_path.name == "state.sqlite"

    def test_full_name_adds_owner(self):
        cfg = config_mod.Config()
        assert cfg.github.full_name("ghd") == "Emirfs/ghd"
        assert cfg.github.full_name("other/repo") == "other/repo"

    def test_engine_for_unknown_job_is_none(self):
        cfg = config_mod.load(EXAMPLE)
        assert cfg.engine_for("bilinmeyen") is None
