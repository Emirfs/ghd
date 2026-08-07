"""ghd komut satırı."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, scaffold

PROJECTS_ROOT = Path.home() / "Projects"


def _resolve_repo(name: str) -> Path:
    candidate = Path(name)
    if candidate.is_dir():
        return candidate.resolve()
    candidate = PROJECTS_ROOT / name
    if candidate.is_dir():
        return candidate.resolve()
    raise SystemExit(f"repo bulunamadi: {name}")


def cmd_scaffold(args: argparse.Namespace) -> int:
    root = _resolve_repo(args.repo)
    if not (root / ".git").exists():
        raise SystemExit(f"{root} bir git reposu degil")

    plan = scaffold.build_plan(root)
    print(scaffold.format_plan(plan))

    if plan.empty:
        return 0
    if not args.apply:
        print("\n(dry-run — uygulamak icin --apply)")
        return 0

    print()
    for line in scaffold.apply_plan(plan):
        print(f"  {line}")
    print("\nDegisiklikler staged. Gozden gecir, sonra commit et.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ghd", description="Otonom GitHub ajan daemon'i")
    parser.add_argument("--version", action="version", version=f"ghd {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_scaffold = sub.add_parser("scaffold", help="proje iskeleti standardini uygula")
    p_scaffold.add_argument("repo", help="repo adi veya yolu")
    p_scaffold.add_argument("--apply", action="store_true", help="gercekten uygula (varsayilan dry-run)")
    p_scaffold.set_defaults(func=cmd_scaffold)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
