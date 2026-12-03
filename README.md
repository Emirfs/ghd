<p align="center">
  <img src="assets/gheimdall.png" alt="GHeimdall — the ghd guardian logo" width="180">
</p>

<h1 align="center">ghd</h1>

<p align="center">
  <b>An autonomous GitHub agent daemon that turns local AI coding CLIs into a supervised teammate.</b><br>
  Issues in, draft PRs out — with every write passing through deterministic guards, and the merge button left to a human.
</p>

<p align="center">
  <img alt="Status: not actively maintained" src="https://img.shields.io/badge/status-reference%20design-lightgrey">
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white">
  <img alt="Tests: 443 passing" src="https://img.shields.io/badge/tests-443%20passing-2ea44f">
  <img alt="License: Apache-2.0" src="https://img.shields.io/badge/license-Apache--2.0-blue">
</p>

> [!NOTE]
> **Not actively maintained — shared as a reference design.**
> `ghd` ran my personal repository fleet for a while. I have since moved on, so the code is published as-is for anyone
> interested in how to wire AI coding agents into GitHub *safely*. Issues and PRs are welcome but may not get a response.

---

## What it does

`ghd` is a long-running daemon that watches a fleet of GitHub repositories and dispatches work to AI CLIs that are
already installed and logged in on your machine (Codex, Claude Code, OpenCode, OMP/Gemini, Ollama). It never reads an
API key: each engine runs under its own CLI subscription.

| You do this on GitHub | ghd does this |
|---|---|
| Add the `agent:go` label to an issue (or comment `/agent go`) | Implements it in an isolated worktree, commits, pushes a branch and opens a **draft PR** |
| Push a new commit to a PR | Runs a read-only **code review** and posts findings as `file:line: problem. fix.` |
| Leave its review findings unresolved | **Revises** the same PR branch with a new commit (never force-push) |
| Comment `/agent docs` | Detects stale `README` / `CONTEXT` docs and opens a doc-sync draft PR |
| Let a PR go into merge conflict | Posts a SHA-pinned **conflict proposal**; resolves it only after the owner reacts 🚀 |
| Run `ghd gate <repo> <pr> --apply` | Posts a deterministic **merge-safety report** and a `ghd/safe-to-merge` commit status |

What it will **not** do: commit to the default branch, merge, force-push, or retry a failed job in a silent loop.

`triage`, `label` and `fix_ci` events are detected but have no handler; they land in the queue as `blocked`.
`scaffold`, `audit` and `new` are manual CLI tools for keeping a repo fleet consistent.

## Architecture

```mermaid
flowchart LR
    subgraph Inputs
        P[PROJECTS.json<br/>repo catalogue]
        C[config.toml<br/>job → engine map]
    end

    subgraph daemon["ghd daemon"]
        POLL[poll.py<br/>one GitHub search per cycle]
        Q[(state.sqlite<br/>jobs + seen_events)]
        D[dispatch.py<br/>job type → engine]
        WT[worktree.py<br/>~/.ghd/wt/ isolated]
        G{guard.py<br/>commands · paths · diff · secrets}
        PUB[publish.py<br/>commit · push · draft PR · comment]
    end

    subgraph engines["Local AI CLIs (own subscriptions)"]
        E1[codex]
        E2[claude]
        E3[omp / gemini]
        E4[ollama]
    end

    GH[(GitHub)]

    P --> POLL
    C --> D
    GH -- issues, PRs, comments, CI --> POLL
    POLL -- dedupe by repo·number·updated_at·type --> Q
    Q --> D
    D --> WT
    WT --> E1 & E2 & E3 & E4
    E1 & E2 & E3 & E4 --> G
    G -- allowed --> PUB
    G -- denied --> B[job → blocked<br/>agent:blocked label]
    PUB --> GH
```

Each module has a single responsibility (`gh.py` is the only place that talks to GitHub, `engines/` is the only place
that spawns processes), which keeps the guard surface small and testable.

## How the loop works

1. **Poll.** Every `poll_interval_seconds`, `ghd` collects all open issues and PRs across the fleet with a single GitHub
   search query, then reads comments, head SHAs, CI status and mergeability.
2. **Derive jobs.** Events become typed jobs (`implement`, `review`, `revise`, `docs_sync`, `conflict_proposal`,
   `resolve_conflict`). Each event is hashed as `(repo, number, updated_at, job_type)` and written to `seen_events`, so the
   same event can never produce work twice — this is the loop breaker.
3. **Dispatch.** Up to `max_concurrent_jobs` jobs are taken FIFO. The job type is mapped to an engine via `config.toml`;
   the engine runs inside a fresh git worktree under `~/.ghd/wt/`, never in your working copy.
4. **Guard.** The engine's diff and output are checked for forbidden commands, writes outside the worktree, protected
   paths and secret-looking content before anything is published.
5. **Publish.** `ghd` itself — not the model — commits, pushes and opens the draft PR or comment. The engine never runs
   `git commit`, `git push` or `gh pr`.
6. **Settle.** Success → `done` / `agent:done`. Failure or unsupported → `blocked` / `agent:blocked`. One attempt per job,
   no silent retries.
7. **Sleep** — unless `~/.ghd/STOP` exists, which acts as a kill switch.

Comments written by the agent start with an invisible `bot_marker` (`<!-- gheimdall -->`), so the daemon never reacts to
its own output.

## Safety gates

Autonomy is only useful if it is boring and predictable. `ghd` layers several independent controls:

| Layer | What it enforces |
|---|---|
| **Isolation** | Code-changing jobs run in per-job worktrees under `~/.ghd/wt/`; clones live in `~/.ghd/repos/`. |
| **Command guard** | Denylist applied to every link of a shell chain (`&&`, `;`, pipes, substitutions, `env`/`sudo` wrappers): no force-push, rebase, `git merge`, `gh pr merge`, `gh repo delete` or branch-protection API calls. |
| **Path guard** | Rejects writes outside the worktree and changes to `.github/workflows/**`, `.env*`, `*.pem`. |
| **Secret scan** | Diffs *and* model output are scanned (GitHub/OpenAI/Anthropic/Google/AWS/Slack tokens, private-key blocks, credentialed connection strings) before anything is written to GitHub — a model cannot echo back a secret it saw in its prompt. |
| **Freshness checks** | `revise` and `resolve_conflict` re-verify head/base SHAs; stale reviews and fork PRs are refused. |
| **Explicit consent** | Conflict resolution requires an owner 🚀 reaction or the `agent:resolve-conflict` label, then must pass the project's tests before pushing. |
| **Budgets** | Prompts are capped (diff 12k chars, total 24k), engines are killed after `job_timeout_minutes`. |
| **Human merge** | No commits to the default branch, no auto-merge, no force-push. Ever. |

### Merge-safety gate

`ghd gate` is deliberately **AI-free**: it evaluates a PR from GitHub data alone and posts a sticky comment plus a
`ghd/safe-to-merge` commit status and one of the labels `safe-to-merge`, `needs-work` or `risky`.

<p align="center">
  <img src="docs/images/ghd-gate-report.svg" alt="Merge-safety report: 12 checks, commit hygiene failing on a WIP commit, label needs-work" width="760">
</p>

<sub>Rendered from the real `gate.evaluate()` → `render_comment()` output for a sample PR that contains a `WIP` commit.</sub>

Checks: conventional title · description with `Closes #N` · no merge conflict · required CI contexts green · approval
(optional) · no stale approval · no self-approval · CODEOWNERS · no secrets in diff · no forbidden paths · no
`WIP`/`fixup!`/`squash!` commits · size thresholds (exceeding them yields `risky`, not a failure).

## Quick start

Requirements: Python 3.12+, Git, the GitHub CLI (`gh`) with an active login, and at least one AI CLI with an active
session. The only runtime dependency is `cryptography` (used for optional GitHub App auth).

```bash
git clone https://github.com/Emirfs/ghd.git
cd ghd
python -m venv .venv
source .venv/bin/activate          # Windows: .\.venv\Scripts\Activate.ps1
pip install -e . pytest

gh auth status                     # ghd reuses this session and stores no token
mkdir -p ~/.ghd && cp config.example.toml ~/.ghd/config.toml
```

Then dry-run everything before letting it write:

```bash
ghd doctor                         # config, GitHub API, engines, state dir, queue
ghd status                         # engines, STOP switch, queue summary
ghd labels --apply                 # create agent:* labels in watched repos
ghd poll --dry-run                 # which jobs would be created?
ghd daemon --once --dry-run        # one cycle without engines or GitHub writes
ghd daemon                         # go
```

<p align="center">
  <img src="docs/images/ghd-status.svg" alt="Terminal output of ghd status showing config path, gh CLI availability, job-to-engine mapping and an empty queue" width="700">
</p>

<sub>Real `ghd status` output with the example config. The CLI's own messages are in Turkish.</sub>

## Configuration

Config is looked up in this order: `--config <path>` → `./config.toml` → `~/.ghd/config.toml`. The repositories to
watch come from the `githubRepos` list in a workspace catalogue (`~/Projects/PROJECTS.json` by default).

```toml
# ~/.ghd/config.toml
[daemon]
poll_interval_seconds = 300
max_concurrent_jobs = 2
job_timeout_minutes = 20
state_dir = "~/.ghd"

[github]
owner = "your-github-user"
bot_marker = "<!-- gheimdall -->"          # agent comments start with this
projects_file = "~/Projects/PROJECTS.json"
# Optional GitHub App identity instead of your gh session:
# app_id = 123456
# app_private_key = "~/.ghd/app.pem"
# bot_login = "your-app[bot]"

[engines]                                  # job type -> engine name
implement = "codex"
review    = "codex_review"
docs_sync = "omp"
triage    = "ollama"

[engines.codex]
bin = "codex"
extra_args = ["exec"]

[engines.codex_review]                     # read-only, ephemeral reviewer
bin = "codex"
extra_args = ["exec", "--skip-git-repo-check", "--sandbox", "read-only", "--ephemeral"]

[engines.claude]
bin = "claude"
extra_args = ["-p"]

[engines.ollama]
bin = "ollama"
extra_args = ["run"]
model = "qwen3:4b"
model_flag = ""                            # positional model argument
prompt_via_stdin = true

[gate]
status_context = "ghd/safe-to-merge"
require_linked_issue = true
require_approval = false
max_changed_files = 40
max_changed_lines = 1500
```

**Adding an engine is configuration, not code.** An engine table supports `bin`, `model`, `extra_args`, `model_flag`,
`prompt_via_stdin`, `prompt_file_prefix` (pass long prompts as `@file`) and `env`. See
[`config.example.toml`](config.example.toml) for the full example.

## CLI reference

Every write command defaults to a dry run; pass `--apply` to make it real.

| Command | Purpose |
|---|---|
| `ghd status` / `ghd doctor` | Read-only health and queue overview |
| `ghd poll [--dry-run]` | Derive jobs from GitHub events into the local queue |
| `ghd daemon [--once] [--dry-run]` | Run the poll → dispatch loop |
| `ghd run <repo> <issue> [--apply]` | Implement one issue end-to-end (draft PR) |
| `ghd review <repo> <pr> [--show-prompt] [--apply]` | Review one PR |
| `ghd docs <repo> [--apply]` | Doc-sync plan / draft PR |
| `ghd gate <repo> <pr> [--apply]` | Merge-safety report, status and label |
| `ghd labels [repo] [--apply]` | Create the `agent:*` labels |
| `ghd scaffold <repo> [--apply]` / `ghd audit --all` | Check repos against the layout standard in `rules/LAYOUT.md` |
| `ghd new <name> --type python [--apply]` | Plan/create a new private repo with the standard skeleton |

Shared agent rules live in a single source, [`rules/GITHUB-RULES.md`](rules/GITHUB-RULES.md);
`scripts/sync-rules.ps1` distributes them idempotently to Claude Code, Codex, OpenCode, OMP and Gemini CLI configs.

## Running as a background service (Windows)

```powershell
.\tools\install-service.ps1 -ConfigPath .\config.toml -WhatIf
.\tools\install-service.ps1 -ConfigPath .\config.toml
```

This registers a hidden, limited-privilege Scheduled Task that starts at logon, restarts on failure, refuses a second
instance and logs to `~/.ghd/daemon.log`. Stop it gracefully by creating `~/.ghd/STOP`. Details:
[`docs/servis.md`](docs/servis.md) (Turkish). On Linux/macOS, run `ghd daemon` under systemd, launchd or tmux.

## Repository layout

```text
src/ghd/            daemon + CLI, one responsibility per module
  poll.py           GitHub → jobs          queue.py     SQLite queue + dedupe
  dispatch.py       job → engine run       worktree.py  isolated worktrees
  guard.py          command/path/secret    gate.py      merge-safety checks
  publish.py        comments, reviews      engines/     CLI wrappers (only place that spawns processes)
rules/              shared agent rules, layout and new-repo standards
scripts/            rule distribution to AI CLIs
tools/              Windows service install/uninstall
tests/              pytest suite (443 tests, guard and gate first)

~/.ghd/             machine state, never versioned
  state.sqlite  audit.jsonl  repos/  wt/  daemon.log  STOP
```

## Design notes

A few lessons that shaped the design and may be useful if you build something similar:

- **Let the model edit, never publish.** Keeping `commit`/`push`/`gh` out of the engine's hands makes every external side
  effect pass through one auditable code path.
- **Dedupe on events, not on jobs.** Hashing `(repo, number, updated_at, type)` is what prevents agent ↔ agent feedback
  loops when the daemon reviews its own PRs.
- **One attempt, then a human.** A `blocked` label is cheaper than an agent burning tokens on a retry spiral.
- **Use subscriptions, not keys.** Driving installed CLIs keeps credentials out of the daemon entirely and makes swapping
  models a one-line config change.
- **Keep the merge gate deterministic.** AI can review, but the go/no-go signal is plain rules over GitHub data.

## Development

```bash
pytest                              # 443 passed, 2 skipped
python -m ghd.cli --version
```

A Turkish version of this README is available in [`README.tr.md`](README.tr.md).

## License

[Apache License 2.0](LICENSE) © 2026 Emir Furkan Sarı
