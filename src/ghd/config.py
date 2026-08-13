"""`config.toml` yükleyici.

Şablon: `config.example.toml` — buradaki varsayılanlar onunla aynı kalmalı.
Yapılandırma dosyası makineye özeldir, repoya girmez.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import projects

# Ajanın kendi ürettiği işleri tanıması için kullandığı etiketler. Repo metadata.
AGENT_LABELS: dict[str, str] = {
    "agent:go": "ghd bu issue'yu otonom cozsun",
    "agent:working": "ghd uzerinde calisiyor",
    "agent:done": "ghd draft PR acti",
    "agent:blocked": "ghd durdu — insan mudahalesi gerekiyor",
    "agent:resolve-conflict": "GHeimdall PR conflict cozumunu uygulasin",
}

DEFAULT_CONFIG_NAMES = ("config.toml",)


@dataclass(frozen=True)
class DaemonConfig:
    poll_interval_seconds: int = 300
    max_concurrent_jobs: int = 2
    job_timeout_minutes: int = 20
    state_dir: Path = Path.home() / ".ghd"

    @property
    def db_path(self) -> Path:
        return self.state_dir / "state.sqlite"

    @property
    def audit_path(self) -> Path:
        return self.state_dir / "audit.jsonl"

    @property
    def stop_path(self) -> Path:
        return self.state_dir / "STOP"


@dataclass(frozen=True)
class GithubConfig:
    owner: str = "Emirfs"
    bot_marker: str = "<!-- gheimdall -->"
    repos: tuple[str, ...] = ()
    app_id: int | None = None
    app_private_key: Path | None = None
    bot_login: str = ""
    projects_file: Path | None = None

    def full_name(self, repo: str) -> str:
        return repo if "/" in repo else f"{self.owner}/{repo}"


@dataclass(frozen=True)
class GateConfig:
    status_context: str = "ghd/safe-to-merge"
    require_linked_issue: bool = True
    require_approval: bool = False
    max_changed_files: int = 40
    max_changed_lines: int = 1500


@dataclass(frozen=True)
class Config:
    daemon: DaemonConfig = field(default_factory=DaemonConfig)
    github: GithubConfig = field(default_factory=GithubConfig)
    gate: GateConfig = field(default_factory=GateConfig)
    # is tipi -> motor adi
    engines: dict[str, str] = field(default_factory=dict)
    # motor adi -> motor ayarlari (bin, model, extra_args)
    engine_settings: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Kural dosyasi paketin disinda durur; kurulu pakette yolu buradan verilir.
    rules_path: Path | None = None
    source: Path | None = None

    def engine_for(self, job_type: str) -> str | None:
        return self.engines.get(job_type)


def find_config(start: Path | None = None) -> Path | None:
    """`config.toml`'u önce verilen dizinde, sonra `~/.ghd/` altında arar."""
    roots = [start or Path.cwd(), Path.home() / ".ghd"]
    for root in roots:
        for name in DEFAULT_CONFIG_NAMES:
            candidate = root / name
            if candidate.is_file():
                return candidate
    return None


def load(path: Path | None = None) -> Config:
    """Yapılandırmayı yükler. Dosya yoksa varsayılanlarla döner."""
    if path is None:
        path = find_config()
    if path is None:
        return Config()

    with path.open("rb") as handle:
        raw = tomllib.load(handle)
    return _from_dict(raw, source=path)


def _from_dict(raw: dict[str, Any], source: Path | None = None) -> Config:
    daemon_raw = raw.get("daemon", {})
    github_raw = raw.get("github", {})
    gate_raw = raw.get("gate", {})
    engines_raw = dict(raw.get("engines", {}))

    # [engines.omp] gibi alt tablolar is tipi degil motor ayaridir.
    engine_settings = {k: v for k, v in engines_raw.items() if isinstance(v, dict)}
    engines = {k: v for k, v in engines_raw.items() if isinstance(v, str)}

    state_dir = Path(daemon_raw.get("state_dir", "~/.ghd")).expanduser()

    daemon = DaemonConfig(
        poll_interval_seconds=int(daemon_raw.get("poll_interval_seconds", 300)),
        max_concurrent_jobs=int(daemon_raw.get("max_concurrent_jobs", 2)),
        job_timeout_minutes=int(daemon_raw.get("job_timeout_minutes", 20)),
        state_dir=state_dir,
    )
    app_id = int(github_raw["app_id"]) if github_raw.get("app_id") else None
    bot_login = github_raw.get("bot_login", "")
    if app_id is not None and not bot_login:
        raise ValueError("github.bot_login GitHub App kimligi icin zorunlu")
    projects_file = Path(github_raw.get("projects_file", projects.DEFAULT_PATH)).expanduser()
    catalog_repos: tuple[str, ...] | None = None
    if projects_file.is_file():
        catalog_repos = projects.load(projects_file).github_repos
    github = GithubConfig(
        owner=github_raw.get("owner", "Emirfs"),
        bot_marker=github_raw.get("bot_marker", "<!-- gheimdall -->"),
        repos=(catalog_repos if catalog_repos is not None
               else tuple(github_raw.get("repos", ()))),
        app_id=app_id,
        app_private_key=(Path(github_raw["app_private_key"]).expanduser()
                         if github_raw.get("app_private_key") else None),
        bot_login=bot_login,
        projects_file=projects_file,
    )
    gate = GateConfig(
        status_context=gate_raw.get("status_context", "ghd/safe-to-merge"),
        require_linked_issue=bool(gate_raw.get("require_linked_issue", True)),
        require_approval=bool(gate_raw.get("require_approval", False)),
        max_changed_files=int(gate_raw.get("max_changed_files", 40)),
        max_changed_lines=int(gate_raw.get("max_changed_lines", 1500)),
    )
    rules_raw = raw.get("rules_path") or daemon_raw.get("rules_path")
    return Config(
        daemon=daemon,
        github=github,
        gate=gate,
        engines=engines,
        engine_settings=engine_settings,
        rules_path=Path(rules_raw).expanduser() if rules_raw else None,
        source=source,
    )
