"""Proje iskeleti standardını uygular.

Eksik kök dosyalarını üretir, dağınık dosyaları ortak dizinlere `git mv` ile taşır.
Kaynak: rules/LAYOUT.md
"""

from __future__ import annotations

import subprocess
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import layout


EXEMPTIONS_FILE = ".ghd-layout.toml"


@dataclass
class Plan:
    root: Path
    project_type: str
    creates: list[tuple[str, str]] = field(default_factory=list)   # (yol, içerik)
    moves: list[tuple[str, str]] = field(default_factory=list)     # (kaynak, hedef)
    skips: list[tuple[str, str]] = field(default_factory=list)     # (yol, sebep)

    @property
    def empty(self) -> bool:
        return not self.creates and not self.moves

    @property
    def compliant(self) -> bool:
        """Taşıma önerileri çalışma riski taşıyabildiğinden zorunlu değildir."""
        return not self.creates


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} basarisiz: {result.stderr.strip()}")
    return result.stdout


def _build_config_text(root: Path) -> str:
    """Derleme yapılandırmalarının birleşik metni — içinde adı geçen dosya taşınmaz."""
    chunks = []
    for name in layout.BUILD_CONFIG_FILES:
        path = root / name
        if path.is_file():
            try:
                chunks.append(path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                pass
    return "\n".join(chunks)


def _is_protected(name: str, project_type: str) -> bool:
    if name in layout.ALWAYS_PROTECTED:
        return True
    if name in layout.PROTECTED.get(project_type, ()):
        return True
    if name in layout.PROTECTED_FILE_NAMES:
        return True
    return any(name.endswith(suffix) for suffix in layout.PROTECTED_FILE_SUFFIXES)


def _target_dir(entry: Path, project_type: str) -> str | None:
    if entry.is_dir():
        return layout.DIR_TARGETS.get(entry.name.lower())
    suffix = entry.suffix.lower()
    # Projenin kendi dili kökte durabilir — script değil, kaynak koddur.
    if suffix in layout.SOURCE_EXTENSIONS.get(project_type, ()):
        return None
    return layout.EXT_TARGETS.get(suffix)


def _load_exemptions(root: Path) -> dict[str, str]:
    path = root / EXEMPTIONS_FILE
    if not path.is_file():
        return {}
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"{EXEMPTIONS_FILE} okunamadi: {exc}") from exc
    exemptions = data.get("exemptions", {})
    if not isinstance(exemptions, dict) or not all(
        isinstance(name, str) and isinstance(reason, str) and reason.strip()
        for name, reason in exemptions.items()
    ):
        raise ValueError(
            f"{EXEMPTIONS_FILE} [exemptions] tablosunda yol = gerekce biciminde olmali"
        )
    return exemptions


def build_plan(root: Path) -> Plan:
    """Repo için iskelet planını çıkarır. Hiçbir dosyaya dokunmaz."""
    root = root.resolve()
    entries = sorted(root.iterdir(), key=lambda p: p.name.lower())
    names = {e.name for e in entries}
    project_type = layout.detect_type(names)
    plan = Plan(root=root, project_type=project_type)

    config_text = _build_config_text(root)
    exemptions = _load_exemptions(root)

    for name in layout.REQUIRED_ROOT_FILES:
        if name not in names:
            plan.creates.append((name, _template(name, root, project_type)))

    for entry in entries:
        name = entry.name
        if name.startswith("."):
            continue
        if _is_protected(name, project_type):
            continue
        if name in exemptions:
            plan.skips.append((name, f"muaf: {exemptions[name]}"))
            continue

        target = _target_dir(entry, project_type)
        if target is None:
            plan.skips.append((name, "kural yok"))
            continue
        if name in config_text:
            plan.skips.append((name, "derleme yapilandirmasinda geciyor"))
            continue

        plan.moves.append((name, f"{target}/{name}"))

    return plan


def _template(name: str, root: Path, project_type: str) -> str:
    title = root.name
    if name == "CLAUDE.md":
        return "AGENTS.md\n"
    if name == "README.md":
        return (
            f"# {title}\n\n"
            "TODO: bu proje ne yapar, tek paragraf.\n\n"
            "## Kurulum\n\nTODO\n\n"
            "## Kullanim\n\nTODO\n"
        )
    if name == "CONTEXT.md":
        return (
            "# CONTEXT\n\n"
            f"`{title}` — bir dosyayi acmadan once bu haritaya bak.\n\n"
            f"**Tip:** {project_type}\n\n"
            "## Harita\n\n"
            "| Yol | Ne var |\n|---|---|\n| TODO | TODO |\n"
        )
    if name == "AGENTS.md":
        return (
            "# AGENTS.md\n\n"
            "<!-- ghd:core:start -->\n"
            "<!-- Emirfs/ghd tarafindan uretildi. Elle duzenleme. -->\n"
            "<!-- ghd:core:end -->\n\n"
            "## Bu repo\n\n"
            "<!-- ghd:repo:start -->\n"
            f"- **Tip:** {project_type}\n"
            "- **Derle:** TODO\n"
            "- **Test:** TODO\n"
            "- **Calistir:** TODO\n\n"
            "Dizin haritasi `CONTEXT.md`'de.\n"
            "<!-- ghd:repo:end -->\n"
        )
    if name == ".gitignore":
        return _gitignore_template(project_type)
    return ""


def _gitignore_template(project_type: str) -> str:
    common = "*.bak\n*.tmp\n.DS_Store\nThumbs.db\n"
    per_type = {
        "python": ".venv/\n__pycache__/\n*.py[cod]\n.pytest_cache/\ndist/\n*.egg-info/\n",
        "node": "node_modules/\ndist/\n*.log\n",
        "flutter": ".dart_tool/\nbuild/\n.flutter-plugins-dependencies\n",
        "android": ".gradle/\nbuild/\nlocal.properties\n.kotlin/\n",
        "stm32": "Debug/\nRelease/\n*.o\n*.d\n*.su\n",
        "kicad": "*-backups/\n*.kicad_prl\nfp-info-cache\n",
        "firebase": "node_modules/\n.firebase/\n",
        "arduino": "build/\n",
        "docs": "",
    }
    return common + per_type.get(project_type, "")


def apply_plan(plan: Plan) -> list[str]:
    """Planı uygular. `git mv` kullanır — dosya geçmişi korunur."""
    done: list[str] = []

    for rel, content in plan.creates:
        path = plan.root / rel
        path.write_text(content, encoding="utf-8")
        _git(plan.root, "add", "--", rel)
        done.append(f"olusturuldu {rel}")

    for src, dst in plan.moves:
        (plan.root / dst).parent.mkdir(parents=True, exist_ok=True)
        try:
            _git(plan.root, "mv", "--", src, dst)
        except RuntimeError:
            # Takip edilmeyen dosyada `git mv` calismaz; dosya sistemiyle tasi.
            (plan.root / src).rename(plan.root / dst)
            _git(plan.root, "add", "--", dst)
        done.append(f"tasindi    {src} -> {dst}")

    return done


def format_plan(plan: Plan) -> str:
    lines = [f"{plan.root.name}  (tip: {plan.project_type})"]

    if plan.creates:
        lines.append("  olusturulacak:")
        lines.extend(f"    + {rel}" for rel, _ in plan.creates)
    if plan.moves:
        lines.append("  istege bagli tasima onerileri:")
        lines.extend(f"    {src} -> {dst}" for src, dst in plan.moves)
    if plan.skips:
        lines.append("  dokunulmayacak:")
        lines.extend(f"    {name}  ({reason})" for name, reason in plan.skips)
    if plan.compliant:
        lines.append("  iskelet zaten standarda uygun.")

    return "\n".join(lines)
