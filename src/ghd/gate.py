"""Pull request'ler için deterministik safe-to-merge kapısı."""

from __future__ import annotations

import base64
import fnmatch
import re
from dataclasses import dataclass

from . import audit, gh
from .config import Config
# Modul adiyla degil: bu dosyada `publish` adinda bir fonksiyon var.
from .publish import set_labels, upsert_sticky

STICKY_MARKER = "<!-- ghd:merge-safety -->"
GATE_LABELS = ("safe-to-merge", "needs-work", "risky")

TITLE_RE = re.compile(r"^[a-z][a-z0-9-]*(?:\([^)]+\))?!?: \S.+$")
ISSUE_RE = re.compile(r"\b(?:Closes|Refs)\s+#\d+\b", re.IGNORECASE)
SECRET_RE = re.compile(
    r"(?im)(?:-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|"
    r"\bgh[pousr]_[A-Za-z0-9]{20,}|"
    r"\b(?:api[_-]?key|access[_-]?token|secret|password)\s*[:=]\s*"
    r"[\"']?[A-Za-z0-9_./+=-]{8,})"
)


@dataclass(frozen=True)
class CheckFact:
    name: str
    state: str
    required: bool = True


@dataclass(frozen=True)
class ReviewFact:
    author: str
    state: str
    submitted_at: str = ""
    commit_id: str = ""


@dataclass(frozen=True)
class CommitFact:
    sha: str
    message: str
    committed_at: str = ""


@dataclass(frozen=True)
class ChangedFile:
    path: str
    additions: int = 0
    deletions: int = 0


@dataclass(frozen=True)
class PullRequestFacts:
    title: str = ""
    body: str = ""
    mergeable_state: str = ""
    checks: tuple[CheckFact, ...] = ()
    reviews: tuple[ReviewFact, ...] = ()
    commits: tuple[CommitFact, ...] = ()
    changed_files: tuple[ChangedFile, ...] = ()
    diff: str = ""
    author: str = ""
    head_sha: str = ""
    codeowners: str = ""
    repo: str = ""
    number: int = 0


@dataclass(frozen=True)
class CheckResult:
    number: int
    name: str
    passed: bool
    warning: bool = False
    detail: str = ""


@dataclass(frozen=True)
class GateReport:
    checks: tuple[CheckResult, ...]
    state: str
    label: str
    head_sha: str = ""
    status_context: str = "ghd/safe-to-merge"


def evaluate(facts: PullRequestFacts, config: Config) -> GateReport:
    """Düz PR verisini ağ erişimi olmadan değerlendirir."""
    approvals = _effective_approvals(facts.reviews)
    required_checks = [check for check in facts.checks if check.required]
    failed_checks = [check.name for check in required_checks if check.state.lower() != "success"]
    stale = _approval_is_stale(approvals, facts.commits, facts.head_sha)
    self_approved = any(review.author.lower() == facts.author.lower() for review in approvals)
    codeowner_missing = _missing_codeowner_approvals(
        facts.codeowners, facts.changed_files, approvals
    )
    forbidden = [item.path for item in facts.changed_files if _is_forbidden_path(item.path)]
    dirty_commits = [
        commit.sha[:7]
        for commit in facts.commits
        if re.match(r"^(?:WIP\b|fixup!|squash!)", commit.message.strip(), re.IGNORECASE)
    ]
    changed_lines = sum(item.additions + item.deletions for item in facts.changed_files)
    too_large = (
        len(facts.changed_files) > config.gate.max_changed_files
        or changed_lines > config.gate.max_changed_lines
    )
    description_ok = bool(facts.body.strip()) and (
        not config.gate.require_linked_issue or bool(ISSUE_RE.search(facts.body))
    )

    title_ok = bool(TITLE_RE.match(facts.title))
    mergeable = facts.mergeable_state.lower() != "dirty"
    approval_ok = bool(approvals) or not config.gate.require_approval
    secret_free = SECRET_RE.search(facts.diff) is None

    results = (
        CheckResult(1, "Title", title_ok,
                    detail=_detail(title_ok, "conventional title required", "title ok")),
        CheckResult(2, "Description", description_ok,
                    detail=_detail(description_ok, "description or linked issue missing",
                                   "description ok")),
        CheckResult(3, "Mergeable", mergeable,
                    detail=_detail(mergeable, "merge conflict", "no conflict")),
        CheckResult(4, "CI", not failed_checks, detail=_list_detail(failed_checks, "required checks green")),
        CheckResult(
            5,
            "Approval",
            approval_ok,
            detail=_detail(approval_ok, "approval required",
                           f"{len(approvals)} approval(s)"),
        ),
        CheckResult(6, "Stale approval", not stale,
                    detail=_detail(not stale, "commit added after last approval",
                                   "approval current")),
        CheckResult(7, "Self approval", not self_approved,
                    detail=_detail(not self_approved, "PR author approved own change",
                                   "no self approval")),
        CheckResult(
            8,
            "CODEOWNERS",
            not codeowner_missing,
            detail=(
                "CODEOWNERS not present; skipped"
                if not facts.codeowners.strip()
                else _list_detail(codeowner_missing, "owners approved")
            ),
        ),
        CheckResult(9, "Secret", secret_free,
                    detail=_detail(secret_free, "possible secret in diff", "no secret found")),
        CheckResult(10, "Forbidden path", not forbidden, detail=_list_detail(forbidden, "paths allowed")),
        CheckResult(11, "Commit hygiene", not dirty_commits, detail=_list_detail(dirty_commits, "commits clean")),
        CheckResult(
            12,
            "Size",
            True,
            warning=too_large,
            detail=f"{len(facts.changed_files)} files, {changed_lines} lines",
        ),
    )
    state = "failure" if any(not result.passed for result in results) else "success"
    label = "needs-work" if state == "failure" else ("risky" if too_large else "safe-to-merge")
    return GateReport(results, state, label, facts.head_sha, config.gate.status_context)


def fetch_facts(repo: str, number: int, config: Config | None = None) -> PullRequestFacts:
    """Bir PR için gereken düz veriyi GitHub'dan toplar."""
    full_name = (config or Config()).github.full_name(repo)
    pr = gh.api(f"/repos/{full_name}/pulls/{number}") or {}
    head_sha = pr.get("head", {}).get("sha", "")
    base_ref = pr.get("base", {}).get("ref", "")
    reviews_raw = gh.api(f"/repos/{full_name}/pulls/{number}/reviews", paginate=True) or []
    commits_raw = gh.api(f"/repos/{full_name}/pulls/{number}/commits", paginate=True) or []
    files_raw = gh.api(f"/repos/{full_name}/pulls/{number}/files", paginate=True) or []
    required_contexts = _fetch_required_contexts(full_name, base_ref)
    checks = _fetch_checks(full_name, head_sha, required_contexts)
    codeowners = _fetch_codeowners(full_name, pr.get("base", {}).get("sha", ""))

    reviews = tuple(
        ReviewFact(
            author=(item.get("user") or {}).get("login", ""),
            state=item.get("state", ""),
            submitted_at=item.get("submitted_at") or "",
            commit_id=item.get("commit_id") or "",
        )
        for item in reviews_raw
    )
    commits = tuple(
        CommitFact(
            sha=item.get("sha", ""),
            message=(item.get("commit") or {}).get("message", ""),
            committed_at=((item.get("commit") or {}).get("committer") or {}).get("date", ""),
        )
        for item in commits_raw
    )
    changed_files = tuple(
        ChangedFile(
            path=item.get("filename", ""),
            additions=int(item.get("additions", 0)),
            deletions=int(item.get("deletions", 0)),
        )
        for item in files_raw
    )
    diff = "\n".join(item.get("patch") or "" for item in files_raw)
    return PullRequestFacts(
        repo=full_name,
        number=number,
        title=pr.get("title", ""),
        body=pr.get("body") or "",
        mergeable_state=pr.get("mergeable_state", ""),
        checks=checks,
        reviews=reviews,
        commits=commits,
        changed_files=changed_files,
        diff=diff,
        author=(pr.get("user") or {}).get("login", ""),
        head_sha=head_sha,
        codeowners=codeowners,
    )


def render_comment(report: GateReport) -> str:
    """Raporu yapışkan yorum için Markdown'a çevirir."""
    lines = [
        STICKY_MARKER,
        "## Merge safety",
        "",
        f"State: **{report.state}** | Label: `{report.label}`",
        "",
        "| # | Check | Result | Detail |",
        "|---:|---|---|---|",
    ]
    for result in report.checks:
        status = "WARN" if result.warning else ("PASS" if result.passed else "FAIL")
        detail = result.detail.replace("|", "\\|")
        lines.append(f"| {result.number} | {result.name} | {status} | {detail} |")
    return "\n".join(lines)


def find_sticky_comment(repo: str, number: int, config: Config | None = None) -> int | None:
    """Mevcut yapışkan yorumun kimliğini bulur."""
    from .publish import find_sticky

    full_name = (config or Config()).github.full_name(repo)
    return find_sticky(full_name, number, STICKY_MARKER)


def publish(repo: str, number: int, report: GateReport, *, config: Config | None = None,
            dry_run: bool = True) -> str:
    """Yorum, commit status ve etiketi yayımlar; varsayılan yalnız plan döner."""
    full_name = (config or Config()).github.full_name(repo)
    if dry_run:
        return (
            f"[dry-run] {full_name}#{number}: comment, status={report.state} "
            f"context={report.status_context}, label={report.label}"
        )

    comment = upsert_sticky(full_name, number, STICKY_MARKER, render_comment(report),
                            dry_run=False)

    gh.run([
        "api", "-X", "POST", f"/repos/{full_name}/statuses/{report.head_sha}",
        "-f", f"state={report.state}", "-f", f"context={report.status_context}",
        "-f", f"description={_status_description(report)}",
    ])
    audit.append("status_write", full_name, number, {
        "sha": report.head_sha, "state": report.state, "context": report.status_context,
    })
    issue = gh.api(f"/repos/{full_name}/issues/{number}") or {}
    labels = [
        item.get("name", "") for item in issue.get("labels", [])
        if item.get("name", "") not in GATE_LABELS
    ]
    labels.append(report.label)
    set_labels(full_name, number, labels, dry_run=False)
    return (f"{full_name}#{number}: comment {comment.action}, "
            f"status {report.state}, label {report.label}")


def _effective_approvals(reviews: tuple[ReviewFact, ...]) -> tuple[ReviewFact, ...]:
    latest: dict[str, ReviewFact] = {}
    for review in reviews:
        key = review.author.lower()
        previous = latest.get(key)
        if previous is None or review.submitted_at >= previous.submitted_at:
            latest[key] = review
    return tuple(review for review in latest.values() if review.state.upper() == "APPROVED")


def _approval_is_stale(
    approvals: tuple[ReviewFact, ...], commits: tuple[CommitFact, ...], head_sha: str
) -> bool:
    if not approvals:
        return False
    last_approval = max(approvals, key=lambda item: item.submitted_at)
    if last_approval.submitted_at and any(
        commit.committed_at > last_approval.submitted_at for commit in commits if commit.committed_at
    ):
        return True
    return bool(last_approval.commit_id and head_sha and last_approval.commit_id != head_sha)


def _missing_codeowner_approvals(
    source: str, files: tuple[ChangedFile, ...], approvals: tuple[ReviewFact, ...]
) -> list[str]:
    if not source.strip():
        return []
    rules = _parse_codeowners(source)
    approved = {f"@{review.author.lower()}" for review in approvals}
    missing: list[str] = []
    for changed in files:
        owners: tuple[str, ...] = ()
        for pattern, candidates in rules:
            if _codeowner_match(changed.path, pattern):
                owners = candidates
        if owners and not approved.intersection(owner.lower() for owner in owners):
            missing.append(changed.path)
    return missing


def _parse_codeowners(source: str) -> list[tuple[str, tuple[str, ...]]]:
    rules: list[tuple[str, tuple[str, ...]]] = []
    for raw_line in source.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        owners = tuple(part for part in parts[1:] if part.startswith("@"))
        if owners:
            rules.append((parts[0], owners))
    return rules


def _codeowner_match(path: str, pattern: str) -> bool:
    clean = pattern.lstrip("/")
    if clean.endswith("/"):
        return path.startswith(clean)
    if "/" not in clean:
        return fnmatch.fnmatch(path.rsplit("/", 1)[-1], clean)
    return fnmatch.fnmatch(path, clean) or fnmatch.fnmatch(path, f"{clean}/**")


def _is_forbidden_path(path: str) -> bool:
    normalized = path.replace("\\", "/")
    name = normalized.rsplit("/", 1)[-1]
    return (
        normalized.startswith(".github/workflows/")
        or name.lower().endswith(".pem")
        or name == ".env"
        or name.startswith(".env.")
    )


def _fetch_required_contexts(repo: str, branch: str) -> set[str]:
    if not branch:
        return set()
    try:
        data = gh.api(f"/repos/{repo}/branches/{branch}/protection/required_status_checks") or {}
    except (gh.GhError, gh.GhNotFound):
        return set()
    contexts = set(data.get("contexts", []))
    contexts.update(item.get("context", "") for item in data.get("checks", []))
    contexts.discard("")
    return contexts


def _fetch_checks(repo: str, sha: str, required: set[str]) -> tuple[CheckFact, ...]:
    if not sha or not required:
        return ()
    states: dict[str, str] = {}
    check_data = gh.api(f"/repos/{repo}/commits/{sha}/check-runs") or {}
    for item in check_data.get("check_runs", []):
        states[item.get("name", "")] = item.get("conclusion") or item.get("status") or "pending"
    statuses = gh.api(f"/repos/{repo}/commits/{sha}/statuses") or []
    for item in statuses:
        states.setdefault(item.get("context", ""), item.get("state", "pending"))
    return tuple(CheckFact(name, states.get(name, "missing")) for name in sorted(required))


def _fetch_codeowners(repo: str, ref: str) -> str:
    for path in (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS"):
        try:
            data = gh.api(f"/repos/{repo}/contents/{path}", params={"ref": ref}) or {}
        except (gh.GhError, gh.GhNotFound):
            continue
        content = data.get("content", "").replace("\n", "")
        if content:
            return base64.b64decode(content).decode("utf-8", errors="replace")
    return ""


def _detail(passed: bool, when_failed: str, when_passed: str = "") -> str:
    """Geçen kontrol fail sebebini yazmasın — tablo yanıltıcı olmasın."""
    return when_passed if passed else when_failed


def _list_detail(items: list[str], empty: str) -> str:
    return ", ".join(items) if items else empty


def _status_description(report: GateReport) -> str:
    failed = sum(not item.passed for item in report.checks)
    warnings = sum(item.warning for item in report.checks)
    return f"ghd gate: {failed} failed, {warnings} warnings"
