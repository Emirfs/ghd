"""ghd komut satırı."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import (
    __version__, config as config_mod, dispatch, docs, doctor, fleet, gate, gh,
    poll as poll_mod, projects, queue, repo_new, scaffold,
)
from . import daemon as daemon_mod

PROJECTS_ROOT = Path.home() / "Projects"


def _resolve_repo(name: str) -> Path:
    candidate = Path(name)
    if candidate.is_dir():
        return candidate.resolve()
    candidate = PROJECTS_ROOT / name
    if candidate.is_dir():
        return candidate.resolve()
    raise SystemExit(f"repo bulunamadi: {name}")


def _project_repos(root: Path = PROJECTS_ROOT) -> list[Path]:
    if not root.is_dir():
        raise SystemExit(f"Projects dizini bulunamadi: {root}")
    repos = []
    try:
        entries = projects.load(root / "PROJECTS.json").projects
    except ValueError as exc:
        raise SystemExit(str(exc))
    for project in entries:
        entry = root / project.path
        if not entry.is_dir() or not (entry / ".git").is_dir():
            continue
        try:
            remote = scaffold._git(entry, "remote", "get-url", "origin").strip().lower()
        except RuntimeError:
            continue
        if "github.com/emirfs/" in remote or "github.com:emirfs/" in remote:
            repos.append(entry)
    return sorted(repos, key=lambda path: path.name.lower())


def _catalog_path() -> Path:
    return PROJECTS_ROOT / "PROJECTS.json"


def _load_config(args: argparse.Namespace) -> config_mod.Config:
    path = Path(args.config).expanduser() if getattr(args, "config", None) else None
    if path is not None and not path.is_file():
        raise SystemExit(f"config bulunamadi: {path}")
    config = config_mod.load(path)
    gh.configure(config.github)
    return config


def cmd_scaffold(args: argparse.Namespace) -> int:
    if args.all:
        if args.apply:
            raise SystemExit("--all ile --apply kullanilamaz; degisiklikleri repo basina uygula")
        repos = _project_repos()
        noncompliant = 0
        for index, root in enumerate(repos):
            if index:
                print()
            plan = scaffold.build_plan(root)
            print(scaffold.format_plan(plan))
            noncompliant += not plan.compliant
        print(f"\n{len(repos)} repo denetlendi; {noncompliant} repo uyumsuz.")
        return 1 if noncompliant else 0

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


def cmd_new(args: argparse.Namespace) -> int:
    try:
        plan = repo_new.build_plan(
            args.name, projects_root=PROJECTS_ROOT, catalog_path=_catalog_path(),
            visibility=args.visibility, project_type=args.type,
        )
    except ValueError as exc:
        raise SystemExit(str(exc))
    print(repo_new.format_plan(plan))
    if not args.apply:
        print("\n(dry-run — olusturmak ve GitHub'a push etmek icin --apply)")
        return 0
    repo_new.apply(plan, description=args.description)
    print(f"\nOlusturuldu: https://github.com/Emirfs/{args.name}")
    return 0


def cmd_fleet_audit(args: argparse.Namespace) -> int:
    checks = fleet.audit_all(_catalog_path(), PROJECTS_ROOT)
    print(fleet.render(checks))
    return 0 if fleet.healthy(checks) else 1


def cmd_poll(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    if not cfg.github.repos:
        raise SystemExit("config'te izlenen repo yok — config.example.toml'a bak")
    if not gh.available():
        raise SystemExit("gh CLI bulunamadi — https://cli.github.com")

    jobs = poll_mod.poll(cfg, limit=args.limit)
    if not jobs:
        print("yeni is yok")
        return 0

    if args.dry_run:
        print(f"{len(jobs)} is uretilecek (dry-run — kuyruga yazilmadi):")
        for job in jobs:
            print(f"  {job}")
        return 0

    with queue.session(cfg.daemon.db_path) as conn:
        added = queue.enqueue_all(conn, jobs)

    print(f"{len(added)}/{len(jobs)} is kuyruga yazildi ({len(jobs) - len(added)} tekrar):")
    for job in added:
        print(f"  {job}")
    return 0


def cmd_daemon(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    return daemon_mod.run(cfg, once=args.once, dry_run=args.dry_run)


def cmd_status(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    source = cfg.source or "(varsayilanlar — config.toml yok)"
    print(f"config     : {source}")
    print(f"state      : {cfg.daemon.state_dir}")
    print(f"repolar    : {len(cfg.github.repos)}")
    print(f"gh CLI     : {'var' if gh.available() else 'YOK'}")
    print(f"STOP       : {'VAR — daemon is almaz' if cfg.daemon.stop_path.exists() else 'yok'}")

    if cfg.engines:
        print("\nmotorlar:")
        for job_type, engine in sorted(cfg.engines.items()):
            print(f"  {job_type:<16} {engine}")

    if not cfg.daemon.db_path.exists():
        print("\nkuyruk     : bos (state.sqlite yok)")
        return 0

    with queue.session(cfg.daemon.db_path) as conn:
        stats = queue.counts(conn)
        pending = queue.pending(conn, limit=args.limit)

    print("\nkuyruk:")
    if not stats:
        print("  bos")
    for status, count in sorted(stats.items()):
        print(f"  {status:<10} {count}")

    if pending:
        print("\nsiradaki isler:")
        for job in pending:
            print(f"  #{job.id} {job}")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    checks = doctor.run(_load_config(args))
    print(doctor.render(checks))
    return 0 if doctor.healthy(checks) else 1


def cmd_review(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    repo = cfg.github.full_name(args.repo)
    outcome = dispatch.review_pull_request(repo, args.pr, cfg, dry_run=not args.apply)

    print(outcome)
    if args.show_prompt and outcome.prompt:
        print("\n--- prompt ---")
        print(outcome.prompt)
    if outcome.output and args.apply:
        print("\n--- motor ciktisi ---")
        print(outcome.output)
    if not args.apply:
        print("\n(dry-run — motoru calistirmak ve yorum yazmak icin --apply)")
    return 0 if outcome.ok else 1


def cmd_run(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    repo = cfg.github.full_name(args.repo)
    outcome = dispatch.implement_issue(repo, args.issue, cfg, dry_run=args.dry_run)
    print(outcome)
    if args.dry_run:
        print("\n(dry-run — uygulamak, push etmek ve draft PR acmak icin --apply)")
    return 0 if outcome.ok else 1


def cmd_docs(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    repo = cfg.github.full_name(args.repo)
    outcome = docs.sync(repo, cfg, dry_run=not args.apply)
    print(outcome)
    if not args.apply:
        print("\n(dry-run — taramak, motoru calistirmak ve draft PR acmak icin --apply)")
    return 0 if outcome.ok else 1


def cmd_gate(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    repo = cfg.github.full_name(args.repo)
    try:
        facts = gate.fetch_facts(repo, args.pr)
    except (gh.GhError, gh.GhNotFound) as exc:
        raise SystemExit(f"PR okunamadi: {exc}")

    report = gate.evaluate(facts, cfg)
    print(gate.render_comment(report))
    print()
    print(gate.publish(repo, args.pr, report, config=cfg, dry_run=not args.apply))
    if not args.apply:
        print("\n(dry-run — yorum ve status yazmak icin --apply)")
    return 0 if report.state == "success" else 1


def cmd_labels(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    repos = [args.repo] if args.repo else list(cfg.github.repos)
    if not repos:
        raise SystemExit("repo verilmedi ve config'te repo listesi bos")

    for repo in repos:
        full = cfg.github.full_name(repo)
        print(full)
        for name, description in config_mod.AGENT_LABELS.items():
            print(f"  {gh.ensure_label(full, name, description, dry_run=args.dry_run)}")
    if args.dry_run:
        print("\n(dry-run — uygulamak icin --apply)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ghd", description="Otonom GitHub ajan daemon'i")
    parser.add_argument("--version", action="version", version=f"ghd {__version__}")
    parser.add_argument("--config", help="config.toml yolu (varsayilan: cwd, sonra ~/.ghd)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_scaffold = sub.add_parser("scaffold", help="proje iskeleti standardini uygula")
    scaffold_target = p_scaffold.add_mutually_exclusive_group(required=True)
    scaffold_target.add_argument("repo", nargs="?", help="repo adi veya yolu")
    scaffold_target.add_argument("--all", action="store_true",
                                 help="Projects altindaki tum ana Git repolarini denetle")
    p_scaffold.add_argument("--apply", action="store_true", help="gercekten uygula (varsayilan dry-run)")
    p_scaffold.set_defaults(func=cmd_scaffold)

    p_new = sub.add_parser("new", help="yeni ghd uyumlu repo olustur (varsayilan dry-run)")
    p_new.add_argument("name", help="kebab-case repo adi")
    p_new.add_argument("--type", default="docs",
                       choices=("docs", "python", "node", "flutter", "android", "stm32",
                                "kicad", "firebase", "arduino"), help="proje tipi")
    p_new.add_argument("--visibility", choices=("private", "public"), default="private")
    p_new.add_argument("--description", default="", help="repo aciklamasi")
    p_new.add_argument("--apply", action="store_true", help="yerel repo ve GitHub reposu olustur")
    p_new.set_defaults(func=cmd_new)

    p_audit = sub.add_parser("audit", help="repo filosunu salt-okunur denetle")
    p_audit.add_argument("--all", action="store_true", required=True,
                         help="PROJECTS.json katalogundaki tum projeleri denetle")
    p_audit.set_defaults(func=cmd_fleet_audit)

    p_poll = sub.add_parser("poll", help="GitHub'i tara, is uret")
    p_poll.add_argument("--dry-run", action="store_true", help="kuyruga yazma, sadece listele")
    p_poll.add_argument("--limit", type=int, default=100, help="taranacak azami olay sayisi")
    p_poll.set_defaults(func=cmd_poll)

    p_daemon = sub.add_parser("daemon", help="GitHub'i tara ve kuyruktaki isleri calistir")
    p_daemon.add_argument("--once", action="store_true", help="tek tur donup cik")
    p_daemon.add_argument("--dry-run", action="store_true",
                          help="motoru ve GitHub yazmalarini calistirma")
    p_daemon.set_defaults(func=cmd_daemon)

    p_status = sub.add_parser("status", help="daemon durumu, motorlar, kuyruk")
    p_status.add_argument("--limit", type=int, default=20, help="listelenecek is sayisi")
    p_status.set_defaults(func=cmd_status)

    p_doctor = sub.add_parser("doctor", help="daemon sagligini salt-okunur denetle")
    p_doctor.set_defaults(func=cmd_doctor)

    p_review = sub.add_parser("review", help="PR'i motora inceletir, yapiskan yorum yazar")
    p_review.add_argument("repo", help="repo adi")
    p_review.add_argument("pr", type=int, help="PR numarasi")
    p_review.add_argument("--apply", action="store_true",
                          help="motoru calistir ve yorumu yaz (varsayilan dry-run)")
    p_review.add_argument("--show-prompt", action="store_true",
                          help="dry-run'da motora gidecek prompt'u yazdir")
    p_review.set_defaults(func=cmd_review)

    p_run = sub.add_parser("run", help="issue'yu worktree'de uygula, draft PR ac")
    p_run.add_argument("repo", help="repo adi")
    p_run.add_argument("issue", type=int, help="issue numarasi")
    run_mode = p_run.add_mutually_exclusive_group()
    run_mode.add_argument("--dry-run", dest="dry_run", action="store_true",
                          help="hicbir sey yazma (varsayilan)")
    run_mode.add_argument("--apply", dest="dry_run", action="store_false",
                          help="motoru calistir, commit/push et ve draft PR ac")
    p_run.set_defaults(func=cmd_run, dry_run=True)

    p_docs = sub.add_parser("docs", help="dokumantasyon bayatligini tara ve duzelt")
    p_docs.add_argument("repo", help="repo adi")
    p_docs.add_argument("--apply", action="store_true",
                        help="tara, motoru calistir ve draft PR ac (varsayilan dry-run)")
    p_docs.set_defaults(func=cmd_docs)

    p_gate = sub.add_parser("gate", help="safe-to-merge kapisini calistir")
    p_gate.add_argument("repo", help="repo adi")
    p_gate.add_argument("pr", type=int, help="PR numarasi")
    p_gate.add_argument("--apply", action="store_true",
                        help="yorum, status ve etiketi yaz (varsayilan dry-run)")
    p_gate.set_defaults(func=cmd_gate)

    p_labels = sub.add_parser("labels", help="agent:* etiketlerini olustur")
    p_labels.add_argument("repo", nargs="?", help="repo adi (bos: config'teki tum repolar)")
    p_labels.add_argument("--apply", dest="dry_run", action="store_false", default=True,
                          help="gercekten olustur (varsayilan dry-run)")
    p_labels.set_defaults(func=cmd_labels)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
