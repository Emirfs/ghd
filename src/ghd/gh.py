"""`gh` CLI sarmalayıcısı.

Tüm GitHub erişimi buradan geçer — kimlik doğrulama `gh auth` üzerinde,
daemon token tutmaz. Yazan çağrılar `dry_run` ile kapatılabilir.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from base64 import urlsafe_b64encode
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from .config import GithubConfig

DEFAULT_TIMEOUT = 60
API_ROOT = "https://api.github.com"


@dataclass
class _AppAuth:
    app_id: int
    private_key: Path
    owner: str
    token: str = ""
    expires_at: float = 0.0


_app_auth: _AppAuth | None = None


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


def configure(config: GithubConfig) -> None:
    """Configure optional GitHub App auth without changing `gh auth` state."""
    global _app_auth
    if config.app_id is None or config.app_private_key is None:
        _app_auth = None
        return
    _app_auth = _AppAuth(config.app_id, config.app_private_key, config.owner)


def run(args: list[str], *, timeout: int = DEFAULT_TIMEOUT, check: bool = True) -> str:
    """`gh <args>` çalıştırır, stdout döner."""
    if not available():
        raise GhNotFound("gh CLI bulunamadi — https://cli.github.com")

    env = None
    if _app_auth is not None and args[:2] != ["repo", "clone"]:
        env = dict(os.environ)
        env["GH_TOKEN"] = _installation_token(_app_auth)
    result = subprocess.run(
        ["gh", *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout,
        env=env,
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


def _installation_token(auth: _AppAuth) -> str:
    if auth.token and time.time() < auth.expires_at - 300:
        return auth.token

    jwt = _app_jwt(auth)
    installations = _app_request("GET", "/app/installations", jwt)
    installation = next(
        (item for item in installations
         if (item.get("account") or {}).get("login", "").lower() == auth.owner.lower()),
        None,
    )
    if installation is None:
        raise RuntimeError(f"GitHub App {auth.owner} hesabina kurulu degil")
    payload = _app_request(
        "POST", f"/app/installations/{installation['id']}/access_tokens", jwt,
    )
    auth.token = payload["token"]
    auth.expires_at = time.time() + 3600
    return auth.token


def _app_jwt(auth: _AppAuth) -> str:
    now = int(time.time())
    header = _b64_json({"alg": "RS256", "typ": "JWT"})
    claims = _b64_json({"iat": now - 60, "exp": now + 540, "iss": str(auth.app_id)})
    message = f"{header}.{claims}".encode("ascii")
    try:
        key = serialization.load_pem_private_key(auth.private_key.read_bytes(), password=None)
    except (OSError, ValueError, TypeError) as exc:
        raise RuntimeError(f"GitHub App private key okunamadi: {auth.private_key}") from exc
    signature = key.sign(message, padding.PKCS1v15(), hashes.SHA256())
    return f"{header}.{claims}.{_b64(signature)}"


def _app_request(method: str, path: str, jwt: str) -> Any:
    request = urllib.request.Request(
        f"{API_ROOT}{path}", method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {jwt}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "ghd",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=DEFAULT_TIMEOUT) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"GitHub App API {method} {path} basarisiz ({exc.code}): {detail}") from exc


def _b64_json(value: dict[str, Any]) -> str:
    return _b64(json.dumps(value, separators=(",", ":")).encode("utf-8"))


def _b64(value: bytes) -> str:
    return urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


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
