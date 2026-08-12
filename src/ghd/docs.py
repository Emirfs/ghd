"""Deterministic documentation staleness checks."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from . import engines, gh, guard, publish, worktree
from .config import Config

CORE_START = "<!-- ghd:core:start -->"
CORE_END = "<!-- ghd:core:end -->"
PATH_RE = re.compile(r"`([^`\n]+)`")
MODULE_RE = re.compile(r"`([^`\n]+\.(?:py|md|toml|json|ya?ml|ps1|sh))`")
RULES_RELATIVE = Path("rules") / "GITHUB-RULES.md"
INSTRUCTIONS = """\
Sen bir dokumantasyon duzeltme ajanisin. Verilen deterministik bayatlik sinyallerini duzelt.

Kurallar:
- Yalnizca README.md ve CONTEXT.md icindeki ilgili bolumlere dokun.
- Dosyalari bastan yazma; kucuk, hedefli degisiklik yap.
- Git commit, push, merge veya pull request komutu calistirma.
- AGENTS.md core bloguna dokunma.
"""


@dataclass(frozen=True)
class Signal:
    kind: str
    detail: str
    warning_only: bool = False


@dataclass
class SyncResult:
    ok: bool
    detail: str
    output: str = ""
    prompt: str = ""

    def __bool__(self) -> bool:
        return self.ok

    def __str__(self) -> str:
        return f"docs_sync: {'ok' if self.ok else 'HATA'} {self.detail}"


def sync(repo: str, config: Config, *, dry_run: bool = True) -> SyncResult:
    """Scan docs in an isolated checkout and update one stable docs-sync PR."""
    try:
        rules = _read_rules(config)
        if not rules:
            raise RuntimeError("kural dosyasi bulunamadi — docs-sync kurallarsiz yapilmaz")
        engine = engines.for_job("docs_sync", config)
        if dry_run:
            cwd = worktree.worktree_path(config.daemon.state_dir, repo, 0)
            return SyncResult(True,
                              f"[dry-run] {cwd} icinde tarama; sinyal varsa "
                              f"{engine.name} ve draft PR")

        branch = worktree.branch_name(0, "docs-sync")
        existing = _find_docs_pr(repo, branch)
        tree_session = (
            worktree.revision_session(config.daemon.state_dir, repo, 0, branch,
                                      existing["head_sha"])
            if existing else
            worktree.session(config.daemon.state_dir, repo, 0, "docs-sync")
        )
        with tree_session as tree:
            signals = detect(tree.path, rules)
            if not signals:
                return SyncResult(True, "bayatlik sinyali yok; PR acilmadi")
            actionable = [signal for signal in signals if not signal.warning_only]
            warnings = [signal for signal in signals if signal.warning_only]
            if not actionable:
                return SyncResult(True, render(warnings))

            prompt = _build_prompt(repo, actionable, _read(tree.path / "CONTEXT.md"), rules)
            result = engine.run(prompt, timeout_minutes=config.daemon.job_timeout_minutes,
                                cwd=tree.path, dry_run=False)
            if not result:
                raise RuntimeError(f"{engine.name}: {result.reason}")
            diff = _worktree_diff(tree)
            if not diff.strip():
                raise RuntimeError("motor degisiklik uretmedi")
            verdict = guard.check_diff(diff)
            if not verdict:
                raise RuntimeError(f"diff guard reddetti: {verdict.reason}: {verdict.detail}")
            publish.commit_changes(tree, "docs: refresh stale documentation", dry_run=False)
            if existing:
                publish.push_existing_branch(tree, dry_run=False)
                detail = f"mevcut docs-sync PR guncellendi: {existing['url']}"
            else:
                publish.push_branch(tree, dry_run=False)
                detail = _create_docs_pr(repo, tree.branch)
            if warnings:
                detail = f"{detail}\n{render(warnings)}"
            return SyncResult(True, detail, output=result.output, prompt=prompt)
    except (engines.EngineError, gh.GhError, gh.GhNotFound, worktree.WorktreeError,
            OSError, RuntimeError, ValueError) as exc:
        return SyncResult(False, str(exc))


def detect(root: Path, rules_text: str = "") -> list[Signal]:
    """Return deterministic stale-documentation signals for one checkout."""
    root = Path(root)
    readme = _read(root / "README.md")
    context = _read(root / "CONTEXT.md")
    signals: list[Signal] = []

    referenced = _document_paths(readme)
    for path in sorted(referenced):
        if not (root / path).exists():
            signals.append(Signal("missing_path", f"README.md: `{path}` yok"))

    commands = _document_commands(readme)
    declared = _declared_commands(root)
    for command in sorted(commands - declared):
        signals.append(Signal("missing_command", f"README.md: `{command}` tanimli degil"))

    agents = _read(root / "AGENTS.md")
    if agents and rules_text and _core_body(agents) != rules_text.strip():
        signals.append(Signal(
            "core_mismatch", "AGENTS.md core blogu kurallarla uyumsuz; sync-rules.ps1 calistir",
            warning_only=True,
        ))

    actual_modules = _actual_modules(root)
    context_modules, missing_modules = _context_modules(context, actual_modules)
    for path in sorted(missing_modules):
        signals.append(Signal("context_missing_module", f"CONTEXT.md: `{path}` yok"))
    for path in sorted(actual_modules - context_modules):
        signals.append(Signal("context_unlisted_module", f"CONTEXT.md: `{path}` listelenmemis"))
    return _unique(signals)


def render(signals: list[Signal]) -> str:
    return "\n".join(f"- {signal.kind}: {signal.detail}" for signal in signals)


def _build_prompt(repo: str, signals: list[Signal], context: str, rules: str) -> str:
    parts = [INSTRUCTIONS, f"## Repo kurallari\n\n{rules}"]
    if context:
        parts.append(f"## Proje baglami\n\n{context.strip()[:4_000]}")
    parts.extend((f"## Repo\n\n{repo}", f"## Bayatlik sinyalleri\n\n{render(signals)}"))
    return "\n\n".join(parts)


def _read_rules(config: Config) -> str:
    candidates = []
    if config.rules_path is not None:
        candidates.append(config.rules_path)
    if config.source is not None:
        candidates.append(config.source.parent / RULES_RELATIVE)
    candidates.extend((
        Path(__file__).resolve().parents[2] / RULES_RELATIVE,
        Path(__file__).resolve().parent / RULES_RELATIVE,
    ))
    for path in candidates:
        content = _read(path)
        if content:
            return content
    return ""


def _worktree_diff(tree: worktree.Worktree) -> str:
    untracked = tree.git("ls-files", "--others", "--exclude-standard", "-z")
    for path in (item for item in untracked.split("\0") if item):
        verdict = guard.check_write(path, tree.path)
        if not verdict:
            raise RuntimeError(f"diff guard reddetti: {verdict.reason}: {verdict.detail}")
        tree.git("add", "-N", "--", path)
    return tree.git("diff", "--binary", "HEAD")


def _find_docs_pr(repo: str, branch: str) -> dict[str, str] | None:
    pulls = gh.api(f"/repos/{repo}/pulls", params={"state": "open"}) or []
    for pull in pulls:
        if (pull.get("head") or {}).get("ref") == branch:
            return {
                "url": pull.get("html_url") or f"#{pull.get('number')}",
                "head_sha": (pull.get("head") or {}).get("sha", ""),
            }
    return None


def _create_docs_pr(repo: str, branch: str) -> str:
    command = [
        "gh", "pr", "create", "--draft", "--repo", repo, "--head", branch,
        "--title", "docs: refresh stale documentation",
        "--body", "Refreshes documentation detected as stale by ghd.",
    ]
    verdict = guard.check_command(command)
    if not verdict:
        raise RuntimeError(f"PR reddedildi: {verdict.reason}")
    return gh.run(command[1:]).strip() or f"draft PR acildi: {repo} <- {branch}"


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8") if path.is_file() else ""
    except OSError:
        return ""


def _document_paths(text: str) -> set[str]:
    paths = set()
    for raw in PATH_RE.findall(text):
        value = raw.strip().replace("\\", "/").rstrip("/.,:;")
        if _looks_like_path(value):
            paths.add(value)
    return paths


def _looks_like_path(value: str) -> bool:
    if (not value or value.startswith(("~", "/", "$", "%"))
            or re.match(r"^[A-Za-z]:", value)
            or any(char in value for char in " <>|*\n")):
        return False
    return "/" in value or bool(re.search(r"(^|/)[\w.-]+\.[A-Za-z0-9]+$", value))


def _document_commands(text: str) -> set[str]:
    commands = set()
    for raw in PATH_RE.findall(text):
        parts = raw.strip().split()
        if len(parts) >= 2 and parts[0] in {"npm", "pnpm", "yarn"} and parts[1] == "run":
            if len(parts) >= 3:
                commands.add(parts[2])
        elif len(parts) >= 2 and parts[0] in {"pytest", "ruff", "mypy", "tox", "nox"}:
            commands.add(parts[0])
    return commands


def _declared_commands(root: Path) -> set[str]:
    commands: set[str] = set()
    package = root / "package.json"
    if package.is_file():
        try:
            import json

            commands.update((json.loads(_read(package)).get("scripts") or {}).keys())
        except (OSError, ValueError):
            pass
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        try:
            data = tomllib.loads(_read(pyproject))
            commands.update((data.get("project", {}).get("scripts") or {}).keys())
            commands.update((data.get("tool", {}).get("poetry", {}).get("scripts") or {}).keys())
            commands.update(name for name in ("pytest", "ruff", "mypy", "tox", "nox")
                            if name in (data.get("tool") or {}))
        except (tomllib.TOMLDecodeError, OSError):
            pass
    return commands


def _core_body(text: str) -> str:
    if CORE_START not in text or CORE_END not in text:
        return ""
    body = text.split(CORE_START, 1)[1].split(CORE_END, 1)[0].strip()
    lines = [line for line in body.splitlines()
             if not (line.lstrip().startswith("<!--") and line.rstrip().endswith("-->"))]
    return "\n".join(lines).strip()


def _context_modules(text: str, actual: set[str]) -> tuple[set[str], set[str]]:
    documented: set[str] = set()
    missing: set[str] = set()
    for raw in MODULE_RE.findall(text):
        path = raw.replace("\\", "/")
        if not path.endswith(".py"):
            continue
        if path in actual:
            documented.add(path)
            continue
        matches = {candidate for candidate in actual if Path(candidate).name == Path(path).name}
        if len(matches) == 1:
            documented.update(matches)
        else:
            missing.add(path)
    return documented, missing


def _actual_modules(root: Path) -> set[str]:
    modules = set()
    for source in ("src", "lib", "app"):
        base = root / source
        if base.is_dir():
            modules.update(path.relative_to(root).as_posix() for path in base.rglob("*.py")
                           if "__pycache__" not in path.parts)
    return modules


def _unique(signals: list[Signal]) -> list[Signal]:
    return list(dict.fromkeys(signals))
