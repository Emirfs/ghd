from __future__ import annotations

from pathlib import Path

import pytest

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
        assert cfg.github.projects_file == Path.home() / "Projects" / "PROJECTS.json"
        assert cfg.github.app_id is None
        assert cfg.engines["implement"] == "codex"
        assert cfg.gate.status_context == "ghd/safe-to-merge"

    def test_github_app_config_expands_private_key(self, tmp_path):
        cfg = config_mod._from_dict({"github": {
            "app_id": 4567904,
            "app_private_key": str(tmp_path / "gheimdall.pem"),
            "bot_login": "gheimdall[bot]",
        }})
        assert cfg.github.app_id == 4567904
        assert cfg.github.app_private_key == tmp_path / "gheimdall.pem"
        assert cfg.github.bot_login == "gheimdall[bot]"

    def test_github_app_requires_bot_login(self, tmp_path):
        with pytest.raises(ValueError, match="bot_login"):
            config_mod._from_dict({"github": {
                "app_id": 4567904,
                "app_private_key": str(tmp_path / "gheimdall.pem"),
            }})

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

    def test_projects_catalog_overrides_inline_repos(self, tmp_path):
        catalog = tmp_path / "PROJECTS.json"
        catalog.write_text(
            '{"version":1,"githubRepos":["catalog-repo"],"projects":[]}',
            encoding="utf-8",
        )
        cfg = config_mod._from_dict({"github": {
            "projects_file": str(catalog), "repos": ["inline-repo"],
        }})
        assert cfg.github.repos == ("catalog-repo",)

    def test_empty_projects_catalog_still_overrides_inline_repos(self, tmp_path):
        catalog = tmp_path / "PROJECTS.json"
        catalog.write_text(
            '{"version":1,"githubRepos":[],"projects":[]}', encoding="utf-8"
        )
        cfg = config_mod._from_dict({"github": {
            "projects_file": str(catalog), "repos": ["inline-repo"],
        }})
        assert cfg.github.repos == ()
