"""İş tipi → motor eşlemesi ve koşum.

Uçtan uca bağlı iş tipleri: `review` ve izole worktree kullanan `implement`.

Prompt kurgusu tek yerde: kurallar + PR bağlamı + diff. Motorun ne göreceği
buradan okunur.
"""

from __future__ import annotations

import time
import subprocess
import re
from dataclasses import dataclass
from pathlib import Path

from . import audit, docs, engines, gh, guard, publish, worktree
from .config import Config
from .queue import Job

# Kural dosyasi paketin disinda (repo kokunde) durur. Kurulu pakette bulunmaz;
# review kurallarsiz yapilmamali, o yuzden bulunamayinca is basarisiz olur.
RULES_RELATIVE = Path("rules") / "GITHUB-RULES.md"
RULES_SEARCH_PATHS = (
    Path(__file__).resolve().parents[2] / RULES_RELATIVE,   # src layout: repo koku
    Path(__file__).resolve().parent / RULES_RELATIVE,       # paket yanina kopyalanmissa
)

# Diff prompt'un yarisini gecmesin — kurallar ve baglam da sigmali.
MAX_DIFF_CHARS = 12_000

REVIEW_INSTRUCTIONS = """\
Sen bir kod inceleyicisisin. Asagidaki pull request'i incele.

Kurallar:
- Her bulgu tek satir: `dosya:satir: problem. duzeltme.`
- Ovgu yok, ozet yok, giris cumlesi yok.
- Sadece davranisi degistiren bulgulari yaz. Bicimlendirme ve stil notu yazma.
- Bulgu yoksa sadece "Bulgu yok." yaz.
- En fazla 15 bulgu; en ciddi olanlar once.
- Diff kirpilmis olabilir ve sadece degisen satirlari gosterir. Bir isim
  gorunmuyor diye "tanimlanmamis" deme — dosyanin gormedigin kismi var.
"""

IMPLEMENT_INSTRUCTIONS = """\
Sen bir kod uygulama ajanisin. Issue'yu bu izole worktree icinde tamamla.

Kurallar:
- Gerekli kodu ve testleri yaz; kapsami issue ile sinirli tut.
- Git commit, push, merge veya pull request komutu calistirma.
- Worktree disina ve yasak yollara yazma.
- Bitirmeden ilgili testleri calistir.
"""

REVISE_INSTRUCTIONS = """\
Sen bir kod duzeltme ajanisin. Review bulgularini bu izole worktree icinde duzelt.

Kurallar:
- Yalnizca verilen bulgulari gidermek icin gerekli kodu ve testleri degistir.
- Git commit, push, merge veya pull request komutu calistirma.
- Worktree disina ve yasak yollara yazma.
- Bitirmeden ilgili testleri calistir.
"""

@dataclass
class Outcome:
    job_type: str
    ok: bool
    detail: str = ""
    # Motorun urettigi metin. Prompt ayri alanda — ikisi karismasin.
    output: str = ""
    prompt: str = ""

    def __bool__(self) -> bool:
        return self.ok

    def __str__(self) -> str:
        return f"{self.job_type}: {'ok' if self.ok else 'HATA'} {self.detail}".strip()


def run_job(job: Job, config: Config, *, dry_run: bool = True) -> Outcome:
    """Kuyruktaki bir işi çalıştırır."""
    handler = HANDLERS.get(job.job_type)
    if handler is None:
        return Outcome(job.job_type, False, "bu is tipi icin akis yok")
    return handler(job, config, dry_run=dry_run)


def review_pull_request(repo: str, number: int, config: Config, *,
                        dry_run: bool = True) -> Outcome:
    """PR'ı motora inceletir ve bulguları yapışkan yorum olarak yazar."""
    try:
        engine = engines.for_job("review", config)
    except engines.EngineError as exc:
        return Outcome("review", False, str(exc))

    if find_rules(config) is None:
        return Outcome("review", False,
                       "kural dosyasi bulunamadi — review kurallarsiz yapilmaz")

    try:
        context = fetch_review_context(repo, number)
    except (gh.GhError, gh.GhNotFound) as exc:
        return Outcome("review", False, f"PR okunamadi: {exc}")

    prompt = build_review_prompt(context, config)
    result = engine.run(prompt, timeout_minutes=config.daemon.job_timeout_minutes,
                        dry_run=dry_run)
    if not result:
        suffix = " (dry-run)" if dry_run else ""
        return Outcome("review", False, f"{engine.name}: {result.reason}{suffix}",
                       prompt=prompt)

    if dry_run:
        return Outcome("review", True,
                       f"[dry-run] {engine.name} calisacakti, prompt {len(prompt)} karakter",
                       prompt=prompt)

    comment = publish.publish_review(repo, number, result.output, config,
                                      engine=engine.name, head_sha=context.head_sha,
                                      dry_run=False)
    if comment.action == "skipped":
        return Outcome("review", False, comment.detail, output=result.output, prompt=prompt)
    return Outcome("review", True, str(comment), output=result.output, prompt=prompt)


@dataclass
class ImplementContext:
    repo: str
    number: int
    title: str
    body: str
    project_context: str = ""


def implement_issue(repo: str, number: int, config: Config, *,
                    dry_run: bool = True) -> Outcome:
    """Issue'yu izole worktree'de uygular ve draft PR açar."""
    try:
        issue = gh.api(f"/repos/{repo}/issues/{number}") or {}
    except (gh.GhError, gh.GhNotFound) as exc:
        return Outcome("implement", False, f"issue okunamadi: {exc}")

    title = issue.get("title") or f"Issue #{number}"
    body = issue.get("body") or ""
    working_set = False
    try:
        if not dry_run:
            publish.add_label(repo, number, "agent:working", dry_run=False)
            working_set = True

        if find_rules(config) is None:
            raise RuntimeError("kural dosyasi bulunamadi — implement kurallarsiz yapilmaz")
        try:
            engine = engines.for_job("implement", config)
        except engines.EngineError as exc:
            raise RuntimeError(f"bu is tipi icin akis yok: {exc}") from exc

        if dry_run:
            context = ImplementContext(repo, number, title, body, _fetch_project_context(repo))
            prompt = build_implement_prompt(context, config)
            cwd = worktree.worktree_path(config.daemon.state_dir, repo, number)
            result = engine.run(prompt, timeout_minutes=config.daemon.job_timeout_minutes,
                                cwd=cwd, dry_run=True)
            if not result:
                return Outcome("implement", False, f"{engine.name}: {result.reason} (dry-run)",
                               prompt=prompt)
            branch = worktree.branch_name(number, title)
            return Outcome(
                "implement", True,
                f"[dry-run] {engine.name} {cwd} icinde calisacak; "
                f"{branch} commit/push ve draft PR planlandi",
                prompt=prompt,
            )

        started = time.monotonic()
        with worktree.session(config.daemon.state_dir, repo, number, title) as tree:
            context = ImplementContext(repo, number, title, body,
                                       _read_project_context(tree.path))
            prompt = build_implement_prompt(context, config)
            result = engine.run(prompt, timeout_minutes=config.daemon.job_timeout_minutes,
                                cwd=tree.path, dry_run=False)
            if not result:
                raise RuntimeError(f"{engine.name}: {result.reason}")
            _check_runtime(started, result.elapsed_seconds, config)

            diff = _guarded_worktree_diff(tree)
            if not diff.strip():
                raise RuntimeError("motor degisiklik uretmedi")
            verdict = guard.check_diff(diff)
            if not verdict:
                raise RuntimeError(f"diff guard reddetti: {verdict.reason}: {verdict.detail}")
            _check_runtime(started, result.elapsed_seconds, config)

            message = f"feat: resolve issue #{number}"
            publish.commit_changes(tree, message, dry_run=False)
            _check_runtime(started, result.elapsed_seconds, config)
            publish.push_branch(tree, dry_run=False)
            pr = publish.create_draft_pr(repo, number, tree.branch, message,
                                         body=f"Implements {repo}#{number}.", dry_run=False)

        publish.add_label(repo, number, "agent:done", dry_run=False)
        return Outcome("implement", True, pr, output=result.output, prompt=prompt)
    except (gh.GhError, gh.GhNotFound, worktree.WorktreeError, OSError,
            RuntimeError, ValueError) as exc:
        if not dry_run and working_set:
            try:
                publish.add_label(repo, number, "agent:blocked", dry_run=False)
            except (gh.GhError, gh.GhNotFound):
                pass
        return Outcome("implement", False, str(exc))


@dataclass
class ReviewContext:
    repo: str
    number: int
    title: str
    body: str
    diff: str
    author: str = ""
    project_context: str = ""
    head_sha: str = ""


def fetch_review_context(repo: str, number: int) -> ReviewContext:
    """Motorun göreceği her şeyi tek yerde toplar."""
    pull = gh.api(f"/repos/{repo}/pulls/{number}") or {}
    diff = gh.run(["pr", "diff", str(number), "--repo", repo])
    return ReviewContext(
        repo=repo,
        number=number,
        title=pull.get("title", ""),
        body=pull.get("body") or "",
        diff=diff,
        author=(pull.get("user") or {}).get("login", ""),
        project_context=_fetch_project_context(repo),
        head_sha=(pull.get("head") or {}).get("sha", ""),
    )


def build_review_prompt(context: ReviewContext, config: Config | None = None) -> str:
    """Kurallar + PR bağlamı + diff."""
    diff = context.diff
    if len(diff) > MAX_DIFF_CHARS:
        dropped = len(diff) - MAX_DIFF_CHARS
        diff = (f"{diff[:MAX_DIFF_CHARS]}\n\n"
                f"[... {dropped} karakter kirpildi — diff burada bitmiyor ...]")

    parts = [REVIEW_INSTRUCTIONS, f"## Repo kurallari\n\n{_read_rules(config)}"]
    if context.project_context:
        parts.append(f"## Proje baglami\n\n{context.project_context}")
    parts.append(
        f"## Pull request\n\n{context.repo}#{context.number} — {context.title}\n\n"
        f"{context.body.strip() or '(aciklama yok)'}"
    )
    parts.append(f"## Diff\n\n```diff\n{diff}\n```")
    return "\n\n".join(parts)


def build_implement_prompt(context: ImplementContext, config: Config | None = None) -> str:
    """Kurallar + issue + varsa repo bağlamı."""
    parts = [IMPLEMENT_INSTRUCTIONS, f"## Repo kurallari\n\n{_read_rules(config)}"]
    if context.project_context:
        parts.append(f"## Proje baglami\n\n{context.project_context}")
    parts.append(
        f"## Issue\n\n{context.repo}#{context.number} — {context.title}\n\n"
        f"{context.body.strip() or '(aciklama yok)'}"
    )
    return "\n\n".join(parts)


def build_revision_prompt(repo: str, number: int, title: str, body: str, findings: str,
                          project_context: str, config: Config | None = None) -> str:
    parts = [REVISE_INSTRUCTIONS, f"## Repo kurallari\n\n{_read_rules(config)}"]
    if project_context:
        parts.append(f"## Proje baglami\n\n{project_context}")
    parts.append(
        f"## Pull request\n\n{repo}#{number} — {title}\n\n"
        f"{body.strip() or '(aciklama yok)'}"
    )
    parts.append(f"## Review bulgulari\n\n{findings}")
    return "\n\n".join(parts)


def revise_pull_request(job: Job, config: Config, *, dry_run: bool = True) -> Outcome:
    """Apply one ghd review comment to same-repository PR branch."""
    try:
        pull = gh.api(f"/repos/{job.repo}/pulls/{job.number}") or {}
        head = pull.get("head") or {}
        head_repo = head.get("repo") or {}
        branch = head.get("ref", "")
        head_sha = head.get("sha", "")
        if not head_repo.get("full_name") or head_repo["full_name"].lower() != job.repo.lower():
            raise RuntimeError("fork PR revizyonu reddedildi")
        default_branch = head_repo.get("default_branch") or gh.default_branch(job.repo)
        if not branch or branch == default_branch:
            raise RuntimeError("default branch PR head revizyonu reddedildi")
        if not head_sha:
            raise RuntimeError("PR head SHA bulunamadi")
        reviewed_head = str((job.payload or {}).get("reviewed_head") or "")
        if reviewed_head.lower() != head_sha.lower():
            raise RuntimeError("review eski PR head'ine ait")
        if find_rules(config) is None:
            raise RuntimeError("kural dosyasi bulunamadi — revise kurallarsiz yapilmaz")
        engine = engines.for_job("implement", config)
        findings = str((job.payload or {}).get("findings") or "").strip()
        if not findings or findings == "Bulgu yok.":
            raise RuntimeError("duzeltilecek review bulgusu yok")

        if dry_run:
            prompt = build_revision_prompt(
                job.repo, job.number, pull.get("title", ""), pull.get("body") or "",
                findings, _fetch_project_context(job.repo), config,
            )
            cwd = worktree.worktree_path(config.daemon.state_dir, job.repo, job.number)
            result = engine.run(prompt, timeout_minutes=config.daemon.job_timeout_minutes,
                                cwd=cwd, dry_run=True)
            if not result:
                return Outcome("revise", False, f"{engine.name}: {result.reason} (dry-run)",
                               prompt=prompt)
            return Outcome("revise", True,
                           f"[dry-run] {engine.name} {branch} dalini duzeltecekti",
                           prompt=prompt)

        started = time.monotonic()
        with worktree.revision_session(config.daemon.state_dir, job.repo, job.number,
                                       branch, head_sha) as tree:
            prompt = build_revision_prompt(
                job.repo, job.number, pull.get("title", ""), pull.get("body") or "",
                findings, _read_project_context(tree.path), config,
            )
            result = engine.run(prompt, timeout_minutes=config.daemon.job_timeout_minutes,
                                cwd=tree.path, dry_run=False)
            if not result:
                raise RuntimeError(f"{engine.name}: {result.reason}")
            _check_runtime(started, result.elapsed_seconds, config)
            diff = _guarded_worktree_diff(tree)
            if not diff.strip():
                raise RuntimeError("motor degisiklik uretmedi")
            verdict = guard.check_diff(diff)
            if not verdict:
                raise RuntimeError(f"diff guard reddetti: {verdict.reason}: {verdict.detail}")
            publish.commit_changes(tree, "fix: address review findings", dry_run=False)
            publish.push_existing_branch(tree, dry_run=False)

        response = publish.publish_revision_response(
            job.repo, job.number, (job.payload or {}).get("comment_id"), config, dry_run=False,
        )
        return Outcome("revise", True, str(response), output=result.output, prompt=prompt)
    except (engines.EngineError, gh.GhError, gh.GhNotFound, worktree.WorktreeError,
            OSError, RuntimeError, ValueError) as exc:
        return Outcome("revise", False, str(exc))


def propose_conflict_resolution(job: Job, config: Config, *, dry_run: bool = True) -> Outcome:
    payload = job.payload or {}
    conflicted = list(payload.get("conflicted") or [])
    if not dry_run and not conflicted:
        conflicted = _inspect_conflicted_files(job, config)
    body = publish.render_conflict_proposal(
        str(payload.get("head_sha") or job.updated_at),
        str(payload.get("base_sha") or ""),
        str(payload.get("base_branch") or "base"),
        conflicted,
    )
    result = publish.add_comment(job.repo, job.number, body, dry_run=dry_run)
    return Outcome("conflict_proposal", True, str(result))


def resolve_pull_request_conflict(job: Job, config: Config, *, dry_run: bool = True) -> Outcome:
    try:
        pull = gh.api(f"/repos/{job.repo}/pulls/{job.number}") or {}
        head = pull.get("head") or {}
        base = pull.get("base") or {}
        head_repo = head.get("repo") or {}
        payload = job.payload or {}
        head_sha = str(head.get("sha") or "")
        head_branch = str(head.get("ref") or "")
        base_branch = str(base.get("ref") or "")
        base_sha = str(base.get("sha") or "")
        if head_repo.get("full_name", "").lower() != job.repo.lower():
            raise RuntimeError("fork PR conflict cozumu reddedildi")
        if not head_sha or head_sha.lower() != str(payload.get("head_sha") or "").lower():
            raise RuntimeError("conflict onayi eski PR head'ine ait")
        if not base_sha or base_sha.lower() != str(payload.get("base_sha") or "").lower():
            raise RuntimeError("conflict onayi eski base head'ine ait; yeni onay gerekiyor")
        if not head_branch or not base_branch or head_branch == base_branch:
            raise RuntimeError("PR branch bilgisi gecersiz")
        if dry_run:
            return Outcome("resolve_conflict", True,
                           f"[dry-run] {base_branch} -> {head_branch} merge conflict cozulecekti")

        with worktree.revision_session(config.daemon.state_dir, job.repo, job.number,
                                       head_branch, head_sha) as tree:
            tree.git("fetch", "origin", base_branch)
            merge = _run_process(
                ["git", "merge", "--no-commit", "--no-ff", "FETCH_HEAD"], tree.path,
                check=False, approved_merge=True,
            )
            conflicted = tree.git("diff", "--name-only", "--diff-filter=U").splitlines()
            if merge.returncode != 0:
                if not conflicted:
                    raise RuntimeError(f"git merge basarisiz: {merge.stderr.strip()[:300]}")
                entry = audit.Entry("conflict", "", "merge", job.repo, job.number,
                                    {"sha": head_sha, "branch": head_branch})
                audit.resolve_conflicts(entry, tree.path, conflicted, config)
            staged = tree.git("diff", "--cached", "--binary")
            verdict = guard.check_diff(staged)
            if not verdict:
                raise RuntimeError(f"merge diff guard reddetti: {verdict.reason}: {verdict.detail}")
            _run_project_tests(tree.path)
            tree.git("commit", "-m", f"merge: resolve conflict for PR #{job.number}")
            merge_sha = tree.git("rev-parse", "HEAD").strip()
            audit.append("commit", job.repo, job.number, {
                "sha": merge_sha, "branch": head_branch,
                "message": f"merge: resolve conflict for PR #{job.number}",
            })
            remote_head = tree.git("ls-remote", "origin", f"refs/heads/{head_branch}").split()
            if not remote_head or remote_head[0].lower() != head_sha.lower():
                raise RuntimeError("PR head push oncesi degisti; yeni onay gerekiyor")
            publish.push_existing_branch(tree, dry_run=False)
            pushed_head = tree.git("ls-remote", "origin", f"refs/heads/{head_branch}").split()
            if not pushed_head or pushed_head[0].lower() != merge_sha.lower():
                raise RuntimeError("push sonrasi uzak head dogrulanamadi")

        if "agent:resolve-conflict" in [item.get("name", "") for item in
                                         (gh.api(f"/repos/{job.repo}/issues/{job.number}") or {}).get("labels", [])]:
            gh.run(["api", "-X", "DELETE",
                    f"/repos/{job.repo}/issues/{job.number}/labels/agent:resolve-conflict"])
        publish.add_comment(
            job.repo, job.number,
            f"{config.github.bot_marker} conflict resolved\n\nMerged `{base_branch}` into "
            f"`{head_branch}` after guarded conflict resolution and tests.",
            dry_run=False,
        )
        return Outcome("resolve_conflict", True, f"{base_branch} -> {head_branch} push edildi")
    except (engines.EngineError, gh.GhError, gh.GhNotFound, worktree.WorktreeError,
            OSError, RuntimeError, ValueError) as exc:
        return Outcome("resolve_conflict", False, str(exc))


def _inspect_conflicted_files(job: Job, config: Config) -> list[str]:
    payload = job.payload or {}
    head_sha = str(payload.get("head_sha") or "")
    head_branch = str(payload.get("head_branch") or "")
    base_branch = str(payload.get("base_branch") or "")
    with worktree.revision_session(config.daemon.state_dir, job.repo, job.number,
                                   head_branch, head_sha) as tree:
        tree.git("fetch", "origin", base_branch)
        result = _run_process(
            ["git", "merge-tree", "--write-tree", "HEAD", "FETCH_HEAD"],
            tree.path, check=False,
        )
    paths = []
    for line in (result.stdout or "").splitlines():
        match = re.match(r"^\d{6} [0-9a-f]{40,64} [123]\t(.+)$", line)
        if match and match.group(1) not in paths:
            paths.append(match.group(1))
    return paths


def _run_project_tests(root: Path) -> None:
    if (root / "pyproject.toml").is_file():
        _run_process(["python", "-m", "pytest"], root)
        return
    if (root / "package.json").is_file():
        _run_process(["npm", "test", "--", "--runInBand"], root)
        return
    if (root / "gradlew.bat").is_file():
        _run_process([str(root / "gradlew.bat"), "test"], root)
        return
    raise RuntimeError("proje test komutu bilinmiyor; conflict cozumu push edilmedi")


def _run_process(command: list[str], root: Path, *, check: bool = True,
                 approved_merge: bool = False) -> subprocess.CompletedProcess[str]:
    merge_command = ["git", "merge", "--no-commit", "--no-ff", "FETCH_HEAD"]
    if not (approved_merge and command == merge_command):
        verdict = guard.check_command(command)
        if not verdict:
            raise RuntimeError(f"komut guard reddetti: {verdict.reason}")
    result = subprocess.run(command, cwd=str(root), capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
    if check and result.returncode != 0:
        raise RuntimeError(f"{' '.join(command)} basarisiz: {(result.stderr or result.stdout)[-1000:]}")
    return result


def find_rules(config: Config | None = None) -> Path | None:
    """Kural dosyasını arar: config → repo kökü → paket yanı."""
    candidates = []
    if config is not None and config.rules_path is not None:
        candidates.append(config.rules_path)
    if config is not None and config.source is not None:
        candidates.append(config.source.parent / RULES_RELATIVE)
    candidates.extend(RULES_SEARCH_PATHS)

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _read_rules(config: Config | None = None) -> str:
    path = find_rules(config)
    if path is None:
        return ""
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _fetch_project_context(repo: str) -> str:
    """Repo'nun kendi `CONTEXT.md`'si — varsa motora bağlam olur."""
    try:
        raw = gh.run(["api", f"/repos/{repo}/contents/CONTEXT.md",
                      "-H", "Accept: application/vnd.github.raw"])
    except (gh.GhError, gh.GhNotFound):
        return ""
    return raw.strip()[:4_000]


def _read_project_context(root: Path) -> str:
    path = root / "CONTEXT.md"
    try:
        return path.read_text(encoding="utf-8").strip()[:4_000] if path.is_file() else ""
    except OSError:
        return ""


def _guarded_worktree_diff(tree: worktree.Worktree) -> str:
    """Yeni dosyaları intent-to-add ile unified diff'e dahil eder."""
    untracked = tree.git("ls-files", "--others", "--exclude-standard", "-z")
    for path in (item for item in untracked.split("\0") if item):
        verdict = guard.check_write(path, tree.path)
        if not verdict:
            raise RuntimeError(f"diff guard reddetti: {verdict.reason}: {verdict.detail}")
        tree.git("add", "-N", "--", path)
    return tree.git("diff", "--binary", "HEAD")


def _check_runtime(started: float, engine_seconds: float, config: Config) -> None:
    elapsed = max((time.monotonic() - started) / 60, engine_seconds / 60)
    verdict = guard.check_runtime(elapsed, config.daemon.job_timeout_minutes)
    if not verdict:
        raise RuntimeError(f"{verdict.reason}: {verdict.detail}")


def _handle_review(job: Job, config: Config, *, dry_run: bool) -> Outcome:
    return review_pull_request(job.repo, job.number, config, dry_run=dry_run)


def _handle_implement(job: Job, config: Config, *, dry_run: bool) -> Outcome:
    return implement_issue(job.repo, job.number, config, dry_run=dry_run)


def _handle_revise(job: Job, config: Config, *, dry_run: bool) -> Outcome:
    return revise_pull_request(job, config, dry_run=dry_run)


def _handle_docs_sync(job: Job, config: Config, *, dry_run: bool) -> Outcome:
    result = docs.sync(job.repo, config, dry_run=dry_run)
    return Outcome("docs_sync", result.ok, result.detail, result.output, result.prompt)


def _handle_conflict_proposal(job: Job, config: Config, *, dry_run: bool) -> Outcome:
    return propose_conflict_resolution(job, config, dry_run=dry_run)


def _handle_resolve_conflict(job: Job, config: Config, *, dry_run: bool) -> Outcome:
    return resolve_pull_request_conflict(job, config, dry_run=dry_run)


HANDLERS = {
    "review": _handle_review,
    "implement": _handle_implement,
    "revise": _handle_revise,
    "docs_sync": _handle_docs_sync,
    "conflict_proposal": _handle_conflict_proposal,
    "resolve_conflict": _handle_resolve_conflict,
}


def supported() -> tuple[str, ...]:
    """Şu an uçtan uca koşabilen iş tipleri."""
    return tuple(HANDLERS)
