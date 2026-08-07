"""Motor kayıt defteri.

Her CLI aynı deseni izler: `bin` + `extra_args` + prompt. Farklılıklar
`config.toml`'un `[engines.<ad>]` tablosunda, kodda değil — yeni bir motor
eklemek yapılandırmaya bir tablo yazmaktır.
"""

from __future__ import annotations

from ..config import Config
from .base import Engine, EngineError, EngineResult, MAX_PROMPT_CHARS, truncate_prompt

# Yapilandirmada tablo yoksa kullanilan varsayilanlar.
DEFAULTS: dict[str, dict[str, object]] = {
    # omp uzun prompt'u argüman olarak alinca cokuyor; `@dosya` ile veriliyor.
    "omp": {"bin": "omp", "extra_args": ("-p", "--no-session", "--no-tools"),
            "prompt_file_prefix": "@"},
    "codex": {"bin": "codex", "extra_args": ("exec",)},
    "claude": {"bin": "claude", "extra_args": ("-p",)},
    "opencode": {"bin": "opencode", "extra_args": ("run",)},
    "ollama": {"bin": "ollama", "extra_args": ("run",), "prompt_via_stdin": True,
               "model_flag": ""},
}

__all__ = [
    "Engine", "EngineError", "EngineResult", "MAX_PROMPT_CHARS",
    "truncate_prompt", "build", "for_job",
]


def build(name: str, config: Config) -> Engine:
    """Adı verilen motoru yapılandırmadan üretir."""
    settings = dict(DEFAULTS.get(name, {}))
    settings.update(config.engine_settings.get(name, {}))

    binary = str(settings.get("bin") or name)
    extra = settings.get("extra_args") or ()
    model = str(settings.get("model") or "")

    return Engine(
        name=name,
        bin=binary,
        extra_args=tuple(str(arg) for arg in extra),
        model=model,
        # `or` degil: bos model_flag "bayraksiz, pozisyonel" demek (ollama).
        model_flag=str(settings["model_flag"]) if "model_flag" in settings else "--model",
        prompt_via_stdin=bool(settings.get("prompt_via_stdin", False)),
        prompt_file_prefix=str(settings.get("prompt_file_prefix") or ""),
        env={str(k): str(v) for k, v in (settings.get("env") or {}).items()},
    )


def for_job(job_type: str, config: Config) -> Engine:
    """İş tipine eşlenmiş motoru üretir."""
    name = config.engine_for(job_type)
    if not name:
        raise EngineError(f"'{job_type}' isi icin motor eslenmemis — config'e bak")
    return build(name, config)
