"""Proje iskeleti standardının makine tarafı.

Kaynak metin: rules/LAYOUT.md — buradaki tablolar onunla aynı kalmalı.
"""

from __future__ import annotations

# Her repoda bulunması gereken kök dosyaları.
REQUIRED_ROOT_FILES = ("README.md", "AGENTS.md", "CONTEXT.md", "CLAUDE.md", ".gitignore")

# Ortak dizinler. Sadece içi doluysa oluşturulur.
COMMON_DIRS = ("docs", "tools", "assets", "reference", "archive")

# Proje tipi tespiti: (tip, işaret glob'ları). Sıra önemli, ilk eşleşen kazanır.
TYPE_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("stm32", ("*.ioc", ".cproject")),
    ("flutter", ("pubspec.yaml",)),
    ("android", ("build.gradle.kts", "build.gradle")),
    ("python", ("pyproject.toml", "setup.py")),
    ("node", ("package.json",)),
    ("kicad", ("*.kicad_pro",)),
    ("firebase", ("firebase.json", ".firebaserc")),
    ("arduino", ("*.ino",)),
)

# Tip başına dokunulmayan üst düzey yollar. Dil/araç bunları dayatıyor.
PROTECTED: dict[str, tuple[str, ...]] = {
    "stm32": (
        "Core", "Drivers", "Debug", "Release", "Middlewares", "EWARM", "MDK-ARM",
        "STM32CubeIDE", "TouchGFX", "Loading", "cmake", "gcc", "EmbeddedLib",
    ),
    "flutter": ("lib", "test", "android", "ios", "web", "build", "windows", "linux", "macos"),
    "android": ("app", "gradle", "buildSrc", "build"),
    "python": ("src", "tests", "dist"),
    "node": ("src", "dist", "bin", "public"),
    "kicad": (),
    "firebase": ("functions", "storage", "dataconnect", "public", "hosting"),
    "arduino": (),
    "docs": (),
}

# Tipten bağımsız her zaman dokunulmayanlar.
ALWAYS_PROTECTED = (
    ".git", ".github", ".vscode", ".idea", ".settings", ".venv", "node_modules",
    "__pycache__", ".pytest_cache", ".gradle", ".kotlin", ".dart_tool", ".history",
    ".claude", ".codex", ".agents", ".omp", ".pi", ".zed", ".mnemo", ".specs",
    "vendor", "third_party",
) + COMMON_DIRS

# Dokunulmayan kök dosyaları: derleme/paketleme yapılandırması ve proje meta verisi.
PROTECTED_FILE_SUFFIXES = (
    ".ioc", ".cproject", ".project", ".mxproject", ".ld", ".launch", ".extSettings",
    ".kicad_pro", ".kicad_sch", ".kicad_pcb", ".kicad_prl", ".ino",
    ".toml", ".lock", ".gradle", ".kts", ".yaml", ".yml", ".json", ".jsonc",
    ".cfg", ".ini", ".nix", ".rules", ".properties", ".bat.lnk",
)
PROTECTED_FILE_NAMES = (
    "LICENSE", "LICENSE.md", "CHANGELOG.md", "CONTRIBUTING.md", "CODE_OF_CONDUCT.md",
    "SECURITY.md", "justfile", "Makefile", "CMakeLists.txt", "Dockerfile",
    "gradlew", "gradlew.bat", "build.rs", ".gitignore", ".gitattributes",
    ".firebaserc", ".flutter-plugins-dependencies", ".metadata", ".editorconfig",
) + REQUIRED_ROOT_FILES

# Uzantı -> hedef dizin.
EXT_TARGETS: dict[str, str] = {}
for _ext in (".md", ".txt", ".rst"):
    EXT_TARGETS[_ext] = "docs"
for _ext in (".py", ".js", ".mjs", ".ts", ".ps1", ".bat", ".sh", ".cmd"):
    EXT_TARGETS[_ext] = "tools"
for _ext in (".png", ".jpg", ".jpeg", ".svg", ".gif", ".webp", ".mp3", ".mp4", ".ico"):
    EXT_TARGETS[_ext] = "assets"
for _ext in (".pdf", ".xlsx", ".csv", ".rpt"):
    EXT_TARGETS[_ext] = "reference"
for _ext in (".o", ".obj", ".bak", ".old", ".tmp"):
    EXT_TARGETS[_ext] = "archive"

# Projenin kendi kaynak dili. Bu uzantılar kökte kalır, tools/ altına sürüklenmez.
SOURCE_EXTENSIONS: dict[str, tuple[str, ...]] = {
    "node": (".js", ".mjs", ".ts", ".tsx", ".jsx"),
    "python": (".py",),
    "flutter": (".dart",),
    "firebase": (".js", ".ts"),
    "arduino": (".ino", ".cpp", ".h"),
    "stm32": (".c", ".h", ".cpp"),
}

# Adı bu olan üst düzey dizinler doğrudan taşınır.
DIR_TARGETS: dict[str, str] = {
    "old": "archive",
    "eski": "archive",
    "backup": "archive",
    "deneme": "archive",
    "lessons": "archive",
    "plans": "docs",
    "datasheet": "reference",
    "datasheets": "reference",
    "diagrams": "reference",
    "doc": "docs",
    "documentation": "docs",
    "scripts": "tools",
    "img": "assets",
    "images": "assets",
    "media": "assets",
}

# Bu dosyaların içinde adı geçen hiçbir şey taşınmaz — yol kırılır.
BUILD_CONFIG_FILES = (
    ".cproject", ".project", ".mxproject", "CMakeLists.txt", "Makefile", "justfile",
    "package.json", "pyproject.toml", "pubspec.yaml", "build.gradle", "build.gradle.kts",
    "firebase.json", "Cargo.toml", "setup.py", "build.rs",
)


def detect_type(names: set[str]) -> str:
    """Kök dizindeki isimlerden proje tipini çıkarır."""
    for type_name, markers in TYPE_MARKERS:
        for marker in markers:
            if marker.startswith("*"):
                suffix = marker[1:]
                if any(n.endswith(suffix) for n in names):
                    return type_name
            elif marker in names:
                return type_name
    return "docs"
