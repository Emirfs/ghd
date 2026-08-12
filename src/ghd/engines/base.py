"""Motor sözleşmesi ve koşum katmanı.

Bir motor, prompt alıp metin döndüren bir CLI'dır. Süreç başlatan tek yer
burasıdır — komut `guard`'dan geçmeden çalışmaz, duvar saati limiti burada
uygulanır.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Sequence

from .. import guard

# Windows komut satiri siniri ~32k; prompt argüman olarak gidiyor.
MAX_PROMPT_CHARS = 24_000

# ollama TTY olmadan da spinner basar; qwen3 gibi modeller dusunme bloğu yazar.
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07]*\x07")
THINKING_RE = re.compile(r"^.*?\.\.\.done thinking\.\s*", re.DOTALL)
OMP_CLIENTS_EEXIST_RE = re.compile(
    r"EEXIST: file already exists, mkdir ['\"]([^'\"]+[\\/]clients)['\"]"
)


class EngineError(RuntimeError):
    """Motor çalıştırılamadı."""


@dataclass
class EngineResult:
    engine: str
    output: str = ""
    ok: bool = True
    reason: str = ""
    elapsed_seconds: float = 0.0
    command: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return self.ok


@dataclass
class Engine:
    """Bir CLI motorunun yapılandırması."""

    name: str
    bin: str
    extra_args: tuple[str, ...] = ()
    model: str = ""
    model_flag: str = "--model"
    # Prompt'u argüman yerine stdin'den veren motorlar icin.
    prompt_via_stdin: bool = False
    # Prompt'u gecici dosyaya yazip `<onek><yol>` argümani veren motorlar icin.
    # omp uzun prompt'u argüman olarak alinca access violation ile cokuyor.
    prompt_file_prefix: str = ""
    env: dict[str, str] = field(default_factory=dict)

    def build_command(self, prompt: str, prompt_path: Path | None = None) -> list[str]:
        args = [self.bin, *self.extra_args]
        if self.model:
            # ollama modeli bayraksiz, pozisyonel bekler: `ollama run <model>`.
            args += [self.model_flag, self.model] if self.model_flag else [self.model]
        if self.prompt_via_stdin:
            return args
        if self.prompt_file_prefix:
            args.append(f"{self.prompt_file_prefix}{prompt_path or '<prompt>'}")
        else:
            args.append(prompt)
        return args

    def run(self, prompt: str, *, timeout_minutes: int = 20, cwd: Path | None = None,
            dry_run: bool = False) -> EngineResult:
        """Motoru çalıştırır. `dry_run` ile hiçbir süreç başlatılmaz."""
        # Limit acikca gecilir: varsayilan parametre import aninda baglanir.
        prompt = truncate_prompt(prompt, MAX_PROMPT_CHARS)
        command = self.build_command(prompt)

        verdict = guard.check_command(command)
        if not verdict:
            return EngineResult(self.name, ok=False,
                                reason=f"guard reddetti: {verdict.reason}",
                                command=tuple(command))

        if dry_run:
            return EngineResult(self.name, output="", ok=True,
                                reason="dry-run — motor calistirilmadi",
                                command=tuple(command))

        if self.prompt_file_prefix:
            with _prompt_file(prompt) as path:
                return self._spawn(self.build_command(prompt, path), prompt, timeout_minutes, cwd)
        return self._spawn(command, prompt, timeout_minutes, cwd)

    def _spawn(self, command: list[str], prompt: str, timeout_minutes: int,
               cwd: Path | None) -> EngineResult:
        started = time.monotonic()
        completed = self._run_process(command, prompt, timeout_minutes, cwd)
        if (isinstance(completed, subprocess.CompletedProcess)
                and completed.returncode != 0
                and self.name == "omp"
                and _clear_stale_omp_runtime(completed.stderr or "")):
            completed = self._run_process(command, prompt, timeout_minutes, cwd)
        if isinstance(completed, EngineResult):
            return completed

        elapsed = time.monotonic() - started
        if completed.returncode != 0:
            return EngineResult(self.name, output=completed.stdout or "", ok=False,
                                reason=f"cikis kodu {completed.returncode}: "
                                       f"{(completed.stderr or '').strip()[:300]}",
                                elapsed_seconds=elapsed, command=tuple(command))

        return EngineResult(self.name, output=clean_output(completed.stdout or ""),
                            elapsed_seconds=elapsed, command=tuple(command))

    def _run_process(self, command: list[str], prompt: str, timeout_minutes: int,
                     cwd: Path | None) -> subprocess.CompletedProcess[str] | EngineResult:
        try:
            return subprocess.run(
                command,
                input=prompt if self.prompt_via_stdin else None,
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout_minutes * 60,
                cwd=str(cwd) if cwd else None,
                env=_merged_env(self.env),
            )
        except FileNotFoundError:
            return EngineResult(self.name, ok=False, reason=f"{self.bin} bulunamadi",
                                command=tuple(command))
        except subprocess.TimeoutExpired:
            return EngineResult(self.name, ok=False,
                                 reason=f"zaman asimi ({timeout_minutes} dk)",
                                 command=tuple(command))


@contextmanager
def _prompt_file(prompt: str) -> Iterator[Path]:
    """Prompt'u geçici dosyaya yazar, koşum bitince siler."""
    handle = tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8", delete=False)
    try:
        handle.write(prompt)
        handle.close()
        yield Path(handle.name)
    finally:
        try:
            Path(handle.name).unlink()
        except OSError:
            pass


def clean_output(text: str) -> str:
    """Motor çıktısından terminal süslerini ve düşünme bloğunu ayıklar."""
    cleaned = ANSI_RE.sub("", text)
    cleaned = THINKING_RE.sub("", cleaned)
    return cleaned.strip()


def _clear_stale_omp_runtime(stderr: str) -> bool:
    match = OMP_CLIENTS_EEXIST_RE.search(stderr)
    if match is None:
        return False
    clients = Path(match.group(1)).resolve()
    runtime_root = (Path.home() / ".omp" / "run" / "daemons").resolve()
    try:
        clients.relative_to(runtime_root)
    except ValueError:
        return False
    if clients.name.lower() != "clients" or clients.parent.parent != runtime_root:
        return False
    stale = runtime_root / f"{clients.parent.name}.stale-{time.time_ns()}"
    for attempt in range(5):
        try:
            os.replace(clients.parent, stale)
            break
        except FileNotFoundError:
            return True
        except PermissionError:
            if attempt == 4:
                return False
            time.sleep(0.2)
    try:
        shutil.rmtree(stale)
    except OSError:
        pass
    return True


def truncate_prompt(prompt: str, limit: int = MAX_PROMPT_CHARS) -> str:
    """Uzun prompt'u keser — sondan değil ortadan, iki uç da bağlam taşır.

    Sonuç `limit`i aşmaz: işaretçi metni de bütçeden düşülür.
    """
    if len(prompt) <= limit:
        return prompt

    marker = f"\n\n[... {len(prompt) - limit} karakter kirpildi ...]\n\n"
    budget = max(limit - len(marker), 0)
    head = budget * 2 // 3
    tail = budget - head
    return prompt[:head] + marker + (prompt[-tail:] if tail else "")


def _merged_env(extra: dict[str, str]) -> dict[str, str] | None:
    if not extra:
        return None
    import os

    merged = dict(os.environ)
    merged.update(extra)
    return merged


def command_text(command: Sequence[str]) -> str:
    """Log için komutu kısaltarak yazar — prompt argümanı satırı doldurmasın."""
    parts = []
    for token in command:
        parts.append(token if len(token) <= 40 else f"{token[:37]}...")
    return " ".join(parts)
