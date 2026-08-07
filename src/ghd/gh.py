"""`gh` CLI sarmalayıcısı.

Tüm GitHub erişimi buradan geçer — kimlik doğrulama `gh auth` üzerinde,
daemon token tutmaz. Yazan çağrılar `dry_run` ile kapatılabilir.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from typing import Any

DEFAULT_TIMEOUT = 60


class GhError(RuntimeError):
    """`gh` sıfırdan farklı çıktı."""

    def __init__(self, args: list[str], returncode: int, stderr: str) -> None:
        self.args_used = args
        self.returncode = returncode
        self.stderr = stderr.strip()
        super().__init__(f"gh {' '.join(args)} basarisiz ({returncode}): {self.stderr}")


class GhNotFound(RuntimeError):
    """`gh` PATH'te yok."""


def available() -> bool:
    return shutil.which("gh") is not None


def run(args: list[str], *, timeout: int = DEFAULT_TIMEOUT, check: bool = True) -> str:
    """`gh <args>` çalıştırır, stdout döner."""
    if not available():
        raise GhNotFound("gh CLI bulunamadi — https://cli.github.com")

    result = subprocess.run(
        ["gh", *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout,
    )
    if check and result.returncode != 0:
        raise GhError(args, result.returncode, result.stderr)
    return result.stdout


def api(path: str, *, params: dict[str, str] | None = None, paginate: bool = False,
        timeout: int = DEFAULT_TIMEOUT) -> Any:
    """`gh api` çağrısı, JSON döner."""
    args = ["api", path, "-H", "Accept: application/vnd.github+json"]
    if params:
        # -f verilince gh metodu POST'a cevirir; okuma cagrisinda GET zorlanmali.
        args = ["api", "-X", "GET", path, "-H", "Accept: application/vnd.github+json"]
        for key, value in params.items():
            args += ["-f", f"{key}={value}"]
    if paginate:
        args.append("--paginate")

    out = run(args, timeout=timeout)
    if paginate:
        # --paginate ile art arda JSON dokumanlari gelir; her birini ayri coz.
        return [item for chunk in _iter_json(out) for item in _as_list(chunk)]
    return json.loads(out) if out.strip() else None


def search_issues(query: str, *, limit: int = 100, timeout: int = DEFAULT_TIMEOUT) -> list[dict[str, Any]]:
    """`/search/issues` — issue ve PR'lar tek sorguda gelir."""
    args = [
        "api", "-X", "GET", "/search/issues",
        "-f", f"q={query}",
        "-f", f"per_page={min(limit, 100)}",
        "-f", "sort=updated",
        "-f", "order=desc",
    ]
    payload = json.loads(run(args, timeout=timeout) or "{}")
    return payload.get("items", [])


def default_branch(repo: str) -> str:
    out = run(["repo", "view", repo, "--json", "defaultBranchRef", "-q", ".defaultBranchRef.name"])
    return out.strip() or "main"


def ensure_label(repo: str, name: str, description: str, *, color: str = "5319e7",
                 dry_run: bool = False) -> str:
    """Etiketi oluşturur; varsa açıklamasını günceller. Idempotent."""
    if dry_run:
        return f"[dry-run] label {name} -> {repo}"
    try:
        run(["label", "create", name, "--repo", repo,
             "--description", description, "--color", color, "--force"])
    except GhError as exc:
        return f"label {name} basarisiz: {exc.stderr}"
    return f"label {name} hazir"


def _iter_json(text: str):
    decoder = json.JSONDecoder()
    index = 0
    length = len(text)
    while index < length:
        while index < length and text[index].isspace():
            index += 1
        if index >= length:
            break
        obj, index = decoder.raw_decode(text, index)
        yield obj


def _as_list(chunk: Any) -> list[Any]:
    if isinstance(chunk, list):
        return chunk
    if isinstance(chunk, dict) and "items" in chunk:
        return chunk["items"]
    return [chunk]
