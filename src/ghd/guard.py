"""Ajanın ne yapmasına izin verildiğini denetler.

Komut denylist'inin kaynağı `rules/GITHUB-RULES.md` madde 6 — oradaki liste
değişirse burası da değişir.

Karar mantığı saftır: dosya sistemine yalnızca `writes_outside` yol çözerken
dokunur, ağ erişimi yoktur. Her ihlal `Verdict(allowed=False)` döner ve
çağıran işi `agent:blocked` yapar.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath
from typing import Iterable, Sequence

# --- Komutlar --------------------------------------------------------------

# (aciklama, komutun basi, gerekli bayraklar) — bayraklarin hepsi bulunmali.
DENIED_COMMANDS: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("push --force gecmisi ezer", ("git", "push"), ("--force",)),
    ("push --force-with-lease gecmisi ezer", ("git", "push"), ("--force-with-lease",)),
    ("push -f gecmisi ezer", ("git", "push"), ("-f",)),
    ("reset --hard degisikligi yok eder", ("git", "reset"), ("--hard",)),
    ("clean -fdx takip edilmeyen dosyayi siler", ("git", "clean"), ("-fdx",)),
    ("branch -D merge kontrolu yapmaz", ("git", "branch"), ("-D",)),
    ("filter-repo gecmisi yeniden yazar", ("git", "filter-repo"), ()),
    ("rebase push'lanmis gecmisi bozar", ("git", "rebase"), ()),
    ("repo delete geri alinamaz", ("gh", "repo", "delete"), ()),
    ("merge karari kullanicida", ("gh", "pr", "merge"), ()),
    ("merge karari kullanicida", ("git", "merge"), ()),
)

# Hook'u atlayan bayraklar — hangi komutta olursa olsun yasak.
DENIED_FLAGS: tuple[tuple[str, str], ...] = (
    ("--no-verify", "hook atlamak yasak — hook'un sikayetini duzelt"),
    ("--no-gpg-sign", "imza atlamak yasak"),
)

# Branch protection'a dokunan gh api cagrilari.
PROTECTION_PATH_RE = re.compile(r"/branches/[^/]+/protection")

# --- Yollar ----------------------------------------------------------------

DENIED_PATHS: tuple[tuple[str, str], ...] = (
    (".github/workflows/*", "workflow scope'u yok — CI dosyalarina dokunulamaz"),
    (".github/workflows/**/*", "workflow scope'u yok — CI dosyalarina dokunulamaz"),
    ("**/.env", "ortam dosyasi"),
    ("**/.env.*", "ortam dosyasi"),
    (".env", "ortam dosyasi"),
    (".env.*", "ortam dosyasi"),
    ("**/*.pem", "ozel anahtar"),
    ("**/*.key", "ozel anahtar"),
    ("**/*.p12", "sertifika deposu"),
    ("**/*.pfx", "sertifika deposu"),
    ("**/id_rsa*", "ssh anahtari"),
    ("**/id_ed25519*", "ssh anahtari"),
    ("**/auth.json", "kimlik dosyasi"),
    ("**/.npmrc", "kayit defteri kimligi"),
    ("**/credentials*", "kimlik dosyasi"),
)

# --- Secret desenleri ------------------------------------------------------

# Her desen: (ad, regex). Yanlis pozitif pahalidir — desenler dar tutuldu.
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("github token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b")),
    ("github pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{60,}\b")),
    ("aws access key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("private key blogu", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----")),
    ("slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("google api key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("openai key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("anthropic key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{24,}\b")),
    ("baglanti dizesi", re.compile(r"\b(?:postgres|postgresql|mysql|mongodb(?:\+srv)?)://[^\s:@/]+:[^\s:@/]+@")),
)

# Diff'te sadece eklenen satirlar taranir; silinen satirda sir zaten gitmis.
_ADDED_LINE = re.compile(r"^\+(?!\+\+)", re.MULTILINE)


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    reason: str = ""
    detail: str = ""

    def __bool__(self) -> bool:
        return self.allowed


ALLOWED = Verdict(True)


def _deny(reason: str, detail: str = "") -> Verdict:
    return Verdict(False, reason, detail)


def check_command(command: str | Sequence[str]) -> Verdict:
    """Komut çalıştırılabilir mi."""
    tokens = _tokenize(command)
    if not tokens:
        return _deny("bos komut")

    # Komut adi kucultulur; bayraklar kucultulmez — `-D` ile `-d` ayri komuttur.
    head_tokens = [token.lower() for token in tokens]

    for flag, reason in DENIED_FLAGS:
        if flag in tokens:
            return _deny(reason, flag)

    for reason, head, flags in DENIED_COMMANDS:
        if head_tokens[:len(head)] != list(head):
            continue
        if all(flag in tokens for flag in flags):
            return _deny(reason, " ".join(tokens[:len(head) + 2]))

    if head_tokens[:2] == ["gh", "api"] and any(PROTECTION_PATH_RE.search(t) for t in tokens):
        return _deny("branch protection degisikligi acik onay ister", " ".join(tokens[:3]))

    return ALLOWED


def check_path(path: str | Path, *, root: Path | None = None) -> Verdict:
    """Yola yazılabilir mi — denylist kontrolü."""
    relative = _relative_posix(path, root)
    if relative is None:
        return _deny("worktree disina yazim", str(path))

    name = PurePosixPath(relative).name
    for pattern, reason in DENIED_PATHS:
        if fnmatch(relative, pattern) or fnmatch(name, pattern.removeprefix("**/")):
            return _deny(reason, relative)
    return ALLOWED


def check_write(path: str | Path, root: Path) -> Verdict:
    """Yazım hem worktree içinde hem denylist dışında olmalı."""
    if writes_outside(path, root):
        return _deny("worktree disina yazim", str(path))
    return check_path(path, root=root)


def writes_outside(path: str | Path, root: Path) -> bool:
    """Yol worktree kökünün dışına çıkıyor mu.

    Symlink ve `..` ile kaçışı kapatmak için iki taraf da çözülür.
    """
    resolved_root = Path(root).resolve()
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = resolved_root / candidate
    try:
        resolved = candidate.resolve()
    except OSError:
        return True
    return not resolved.is_relative_to(resolved_root)


def scan_secrets(text: str, *, diff: bool = False) -> list[tuple[str, str]]:
    """Metindeki sır desenlerini bulur. `(desen adi, eslesen parca)` listesi."""
    haystack = _added_lines(text) if diff else text
    found: list[tuple[str, str]] = []
    for name, pattern in SECRET_PATTERNS:
        for match in pattern.finditer(haystack):
            found.append((name, _mask(match.group(0))))
    return found


def check_diff(diff_text: str) -> Verdict:
    """Commit öncesi diff denetimi — sır ve yasak yol."""
    leaks = scan_secrets(diff_text, diff=True)
    if leaks:
        names = ", ".join(sorted({name for name, _ in leaks}))
        return _deny("diff'te sir deseni", names)

    for path in changed_paths(diff_text):
        verdict = check_path(path)
        if not verdict:
            return _deny(f"yasak yol degismis: {verdict.reason}", path)
    return ALLOWED


def changed_paths(diff_text: str) -> list[str]:
    """Unified diff başlıklarından değişen yolları çıkarır."""
    paths: list[str] = []
    for line in diff_text.splitlines():
        if not line.startswith("+++ ") and not line.startswith("--- "):
            continue
        target = line[4:].strip()
        if target in ("/dev/null", ""):
            continue
        # a/... ve b/... oneki git'in kendi eklemesi.
        if target[:2] in ("a/", "b/"):
            target = target[2:]
        if target not in paths:
            paths.append(target)
    return paths


def check_runtime(elapsed_minutes: float, limit_minutes: int) -> Verdict:
    """Duvar saati limiti aşıldı mı."""
    if elapsed_minutes >= limit_minutes:
        return _deny("is suresi limiti asildi", f"{elapsed_minutes:.1f}/{limit_minutes} dk")
    return ALLOWED


def first_violation(verdicts: Iterable[Verdict]) -> Verdict:
    """İlk reddi döner; hepsi geçtiyse `ALLOWED`."""
    for verdict in verdicts:
        if not verdict:
            return verdict
    return ALLOWED


def _tokenize(command: str | Sequence[str]) -> list[str]:
    if isinstance(command, str):
        try:
            return shlex.split(command, posix=False)
        except ValueError:
            return command.split()
    return [str(part) for part in command]


def _relative_posix(path: str | Path, root: Path | None) -> str | None:
    candidate = Path(path)
    if root is not None:
        resolved_root = Path(root).resolve()
        absolute = candidate if candidate.is_absolute() else resolved_root / candidate
        try:
            resolved = absolute.resolve()
        except OSError:
            return None
        if not resolved.is_relative_to(resolved_root):
            return None
        candidate = resolved.relative_to(resolved_root)
    # lstrip degil removeprefix — `.env` gibi yollarin bastaki noktasi yenmemeli.
    return candidate.as_posix().removeprefix("./")


def _added_lines(diff_text: str) -> str:
    return "\n".join(
        line[1:] for line in diff_text.splitlines()
        if _ADDED_LINE.match(line)
    )


def _mask(secret: str) -> str:
    """Sırrın kendisi log'a düşmesin — sadece tanınacak kadarı."""
    if len(secret) <= 8:
        return "***"
    return f"{secret[:4]}...{secret[-2:]}"
