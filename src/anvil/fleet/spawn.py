from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import sys
import uuid as uuidlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from anvil.briefs import generate, issues, protocols, roles, rules, verdict
from anvil.briefs.document import BriefDocument, parse
from anvil.briefs.issues import Issue, IssueRef
from anvil.core import db, io, paths
from anvil.core.config import Config, RepoConfig
from anvil.fleet import accounts, git, jobs, ledger, neighbours, seats
from anvil.github.gh import GhRunner
from anvil.runtime import hooks
from anvil.runtime.base import BootError, Session
from anvil.runtime.deliver import Delivery, Mode
from anvil.runtime.launch import LaunchSpec

PASSED_THROUGH_ENV = (paths.HOME_ENV, paths.CONFIG_ENV)
SPAWN_LOCK = "spawn.lock"


class Starter(Protocol):
    def start(self, spec: LaunchSpec) -> Session: ...

    def deliver(self, uuid: str, text: str, sender: str | None, mode: Mode,
                timeout: float = 300.0) -> Delivery: ...

    def stop(self, uuid: str) -> None: ...


class SpawnError(Exception):
    pass


class SpawnRefused(SpawnError):
    def __init__(self, step: str, reason: str) -> None:
        super().__init__(f"refused at {step}: {reason}")
        self.step = step
        self.reason = reason


@dataclass(frozen=True)
class Request:
    label: str | None = None
    task: str | None = None
    task_file: Path | None = None
    profile: str | None = None
    ticket: str | None = None
    repo: str | None = None
    cwd: Path | None = None
    model: str | None = None
    new_worktree: bool = False
    no_worktree: bool = False
    allow_unlinted: str | None = None
    force: str | None = None
    resume_job: str | None = None
    fork: str | None = None
    pr_authorized: bool = False
    account: str | None = None


@dataclass(frozen=True)
class Spawned:
    seat: seats.Seat
    brief_path: Path
    delivery: Delivery
    findings: tuple[rules.Finding, ...]
    verdict: verdict.BriefVerdict | None
    model_why: str
    account_why: str = ""


@dataclass
class Plan:
    request: Request
    label: str
    ref: IssueRef | None = None
    repo_name: str | None = None
    repo: RepoConfig | None = None
    job: jobs.Job | None = None
    fork_source: seats.Seat | None = None
    issue: Issue | None = None
    brief: str = ""
    document: BriefDocument | None = None
    findings: list[rules.Finding] = field(default_factory=list[rules.Finding])
    brief_verdict: verdict.BriefVerdict | None = None
    override: str | None = None
    model: str = ""
    effort: str = ""
    role: str | None = None
    model_why: str = ""
    workdir: Path | None = None
    worktree: Path | None = None
    branch: str | None = None
    created_worktree: bool = False
    behind: int | None = None
    reading: bool = False
    account: str | None = None
    config_dir: str | None = None
    account_why: str = ""

    @property
    def key(self) -> str | None:
        return self.ref.key if self.ref else None

    @property
    def base(self) -> str | None:
        return self.repo.default_branch if self.repo else None

    @property
    def repo_path(self) -> Path | None:
        return Path(self.repo.path).expanduser() if self.repo else None


@dataclass
class Undo:
    steps: list[Callable[[], None]] = field(default_factory=list[Callable[[], None]])

    def push(self, step: Callable[[], None]) -> None:
        self.steps.append(step)

    def run(self) -> None:
        for step in reversed(self.steps):
            try:
                step()
            except Exception:
                continue
        self.steps.clear()


Linter = Callable[[BriefDocument], list[rules.Finding]]


def _default_lint(document: BriefDocument) -> list[rules.Finding]:
    return rules.lint(document)


@dataclass(frozen=True)
class Deps:
    conn: sqlite3.Connection
    runtime: Starter
    config: Config
    gh: GhRunner
    lint: Linter = _default_lint


def worker_env(home: Path) -> dict[str, str]:
    passed = {name: value for name in PASSED_THROUGH_ENV if (value := os.environ.get(name))}
    bin_dir = str(Path(sys.executable).parent)
    path = os.environ.get("PATH", "")
    return {**passed, paths.HOME_ENV: str(home), "PATH": f"{bin_dir}:{path}" if path else bin_dir}


def spawn(deps: Deps, request: Request) -> Spawned:
    try:
        return _spawn(deps, request)
    except SpawnRefused as refused:
        ledger.record(deps.conn, ledger.SPAWN_REFUSED, f"{refused.step}: {refused.reason}",
                      ticket=request.ticket)
        raise
    except SpawnError as failed:
        ledger.record(deps.conn, ledger.SPAWN_REFUSED, f"launch: {failed}",
                      ticket=request.ticket)
        raise


def _spawn(deps: Deps, request: Request) -> Spawned:
    plan = step_plan(deps, request)
    paths.locks_dir().mkdir(parents=True, exist_ok=True)
    with io.file_lock(paths.locks_dir() / SPAWN_LOCK):
        step_hold(deps, plan)
        step_capacity(deps, plan)
        step_account(deps, plan)
        step_brief(deps, plan)
        step_models(deps, plan)
        undo = Undo()
        try:
            step_provision(deps, plan, undo)
            uuid = str(uuidlib.uuid4())
            dispatch_path, sha = step_compose(deps, plan, uuid, undo)
            return step_launch(deps, plan, uuid, dispatch_path=dispatch_path, sha=sha,
                               undo=undo)
        except Exception:
            undo.run()
            raise


def step_plan(deps: Deps, request: Request) -> Plan:
    def refuse(reason: str) -> SpawnRefused:
        return SpawnRefused("plan", reason)

    given = [request.task is not None, request.task_file is not None]
    problem = flag_problem(request)
    if problem:
        raise refuse(problem)
    plan = Plan(request=request, label="")
    _plan_targets(deps, plan)
    if request.resume_job:
        _plan_resume(deps, plan, request.resume_job)
    if request.fork:
        plan.fork_source = seats.find(deps.conn, request.fork)
        if plan.fork_source is None:
            raise refuse(f"no seat {request.fork!r} to fork")
    if not any(given) and plan.job is None and plan.ref is None:
        raise refuse("give a task: --task, --task-file, --profile with --ticket, or --resume")
    plan.label = request.label or _default_label(plan)
    if not plan.label:
        raise refuse("give a label")
    return plan


def flag_problem(request: Request) -> str | None:
    given = [request.task is not None, request.task_file is not None]
    checks = [
        (bool(request.resume_job and request.fork), "--resume and --fork cannot be combined"),
        (all(given), "give the task as --task or --task-file, not both"),
        (bool(request.profile and not request.ticket), "--profile needs --ticket"),
        (bool(request.profile and any(given)),
         "--profile generates the brief; it cannot be combined with --task"),
        (request.new_worktree and request.no_worktree,
         "--new-worktree and --no-worktree cannot be combined"),
        (bool(request.cwd and (request.new_worktree or request.no_worktree)),
         "--cwd cannot be combined with --new-worktree or --no-worktree"),
        (request.new_worktree and not request.repo, "--new-worktree needs --repo"),
        (bool(request.resume_job and (any(given) or request.new_worktree or request.ticket)),
         "--resume takes the job's own brief, ticket and worktree"),
        (bool(request.fork and not any(given)),
         "--fork needs --task or --task-file: what the fork should do"),
    ]
    return next((reason for failed, reason in checks if failed), None)


def _plan_targets(deps: Deps, plan: Plan) -> None:
    request = plan.request
    if request.repo:
        repo = deps.config.repos.get(request.repo)
        if repo is None:
            known = ", ".join(sorted(deps.config.repos)) or "none"
            raise SpawnRefused("plan", f"repo {request.repo!r} is not configured "
                                       f"(configured: {known})")
        plan.repo_name, plan.repo = request.repo, repo
    if request.ticket:
        try:
            plan.ref = issues.parse_key(request.ticket, deps.config.issues.prefixes)
        except issues.IssueError as bad:
            raise SpawnRefused("plan", str(bad)) from bad


def _plan_resume(deps: Deps, plan: Plan, name: str) -> None:
    job = jobs.find_job(deps.conn, name)
    if job is None or job.status != "active":
        raise SpawnRefused("plan", f"no active job {name!r}")
    plan.job = job
    if job.ticket:
        plan.ref = issues.parse_key(job.ticket, deps.config.issues.prefixes)
    legs = jobs.legs_of(deps.conn, job.id)
    if legs and legs[0].repo and plan.repo is None:
        plan.repo_name = legs[0].repo
        plan.repo = deps.config.repos.get(legs[0].repo)


def _default_label(plan: Plan) -> str:
    if plan.job:
        return plan.job.label
    if plan.ref:
        return plan.ref.branch_stem.lower()
    return ""


def step_hold(deps: Deps, plan: Plan) -> None:
    if plan.request.force:
        ledger.record(deps.conn, "spawn.forced", plan.request.force, ticket=plan.key)
        return
    if plan.ref is None:
        return
    key = plan.ref.key
    active = jobs.active_job_for_ticket(deps.conn, key)
    if active and (plan.job is None or active.id != plan.job.id):
        raise SpawnRefused("hold", f"{key} already has an active job ({active.label})")
    live = [s for s in seats.all_seats(deps.conn, include_gone=False) if s.ticket == key]
    if live:
        raise SpawnRefused("hold", f"{key} already has a live seat ({live[0].label})")
    if plan.job is None:
        try:
            open_prs = issues.open_prs_naming(deps.gh, plan.ref)
        except issues.IssueError as failure:
            raise SpawnRefused("hold", f"could not check open PRs: {failure}") from failure
        if open_prs:
            raise SpawnRefused("hold", f"an open PR names {key}: {open_prs[0]}")


def step_capacity(deps: Deps, plan: Plan) -> None:
    open_prs = jobs.open_pr_count(deps.conn)
    if open_prs >= deps.config.wip.open_prs:
        raise SpawnRefused("capacity", f"{open_prs} open PRs, the WIP limit is "
                                       f"{deps.config.wip.open_prs}")
    live = len(seats.all_seats(deps.conn, include_gone=False))
    if live >= deps.config.workers.max_live:
        raise SpawnRefused("capacity", f"{live} live seats, the limit is "
                                       f"{deps.config.workers.max_live}")
    held = accounts.gate(deps.conn, named=plan.request.account is not None,
                         resuming=plan.request.resume_job is not None)
    if held:
        raise SpawnRefused("capacity", f"{held}; name an --account to start one anyway")


def step_account(deps: Deps, plan: Plan) -> None:
    source = plan.fork_source
    if source is not None:
        plan.account, plan.config_dir = source.account, source.config_dir
        plan.account_why = f"{source.account or accounts.DEFAULT}: the fork's source profile"
        return
    config = deps.config.accounts
    if plan.request.account:
        try:
            chosen = accounts.profile_named(config, plan.request.account)
        except accounts.AccountError as unknown:
            raise SpawnRefused("account", str(unknown)) from unknown
        plan.account_why = f"{chosen.name}: named with --account"
    else:
        picked = accounts.pick(accounts.standings(deps.conn, config), "worker", config)
        if picked.profile is None:
            raise SpawnRefused("account", picked.why)
        chosen, plan.account_why = picked.profile, picked.why
    plan.account, plan.config_dir = chosen.name, chosen.config_dir


def _raw_brief(deps: Deps, plan: Plan) -> str:
    request = plan.request
    if request.task is not None:
        return request.task
    if request.task_file is not None:
        try:
            return request.task_file.read_text()
        except OSError as missing:
            raise SpawnRefused("brief", f"cannot read {request.task_file}: {missing}") from missing
    if plan.job is not None:
        if not plan.job.brief_path or not Path(plan.job.brief_path).exists():
            raise SpawnRefused("brief", f"job {plan.job.label} has no brief on disk")
        return Path(plan.job.brief_path).read_text()
    return _generated_brief(deps, plan)


def _generated_brief(deps: Deps, plan: Plan) -> str:
    assert plan.ref is not None
    if plan.repo_name is None:
        raise SpawnRefused("brief", "a generated brief needs --repo")
    try:
        made = generate.ticket_brief(deps.gh, deps.config, plan.ref,
                                     profile=plan.request.profile, repo_name=plan.repo_name,
                                     label=plan.label)
    except (generate.GenerateError, git.GitError, issues.IssueError) as failure:
        raise SpawnRefused("brief", f"could not generate the brief: {failure}") from failure
    plan.issue = made.issue
    return made.text


def _issue(deps: Deps, plan: Plan) -> Issue:
    assert plan.ref is not None
    if plan.issue is None:
        try:
            plan.issue = issues.view(deps.gh, plan.ref)
        except issues.IssueError as failure:
            raise SpawnRefused("brief", str(failure)) from failure
    return plan.issue


def _will_open_pr(plan: Plan, document: BriefDocument) -> bool:
    return not document.is_reading and (plan.request.new_worktree or document.is_code)


def step_brief(deps: Deps, plan: Plan) -> None:
    text = _raw_brief(deps, plan)
    if not text.strip():
        raise SpawnRefused("brief", "the brief is empty")
    if plan.fork_source is not None:
        plan.brief = text
        plan.override = f"fork of {plan.fork_source.label}"
        return
    findings = _lint(deps, text)
    if not _has(findings, "merge-contradiction"):
        text = protocols.ensure_no_merge_line(text, not _has(findings, "no-merge"))
    if _will_open_pr(plan, parse(text)):
        wip = deps.config.wip
        text = protocols.ensure_wip_line(text, not _has(findings, "wip-limits"), wip.pr_files,
                                         wip.pr_lines)
    plan.document = parse(text)
    plan.reading = plan.document.is_reading
    plan.findings = _lint(deps, text)
    plan.brief = text
    plan.brief_verdict = verdict.decide(plan.document, plan.findings)
    errors = rules.errors(plan.findings)
    if not errors:
        return
    summary = "; ".join(f"{f.rule}: {f.message}" for f in errors)
    if plan.request.allow_unlinted is None:
        ledger.record(deps.conn, ledger.BRIEF_REJECTED, summary, ticket=plan.key)
        raise SpawnRefused("brief", f"the brief has lint errors: {summary}")
    plan.override = plan.request.allow_unlinted
    ledger.record(deps.conn, ledger.BRIEF_OVERRIDDEN, f"{plan.override} (over: {summary})",
                  ticket=plan.key)


def _lint(deps: Deps, text: str) -> list[rules.Finding]:
    try:
        return deps.lint(parse(text))
    except Exception as crash:
        return [rules.Finding("linter", "error", f"the linter crashed: {crash!r}")]


def _has(findings: list[rules.Finding], rule: str) -> bool:
    return any(f.rule == rule for f in findings)


def step_models(deps: Deps, plan: Plan) -> None:
    document = plan.document
    profile = document.profile if document else None
    try:
        role = roles.role_for(profile, document.front.get("role") if document else None)
    except roles.RoleError as bad:
        raise SpawnRefused("models", str(bad)) from bad
    points = plan.issue.points if plan.issue else None
    spawnable = plan.brief_verdict is not None and plan.brief_verdict.verdict == "SPAWNABLE"
    choice = roles.choose(deps.config.models, requested=plan.request.model,
                          brief_model=document.front.get("model") if document else None,
                          role=role, profile=profile, spawnable=spawnable, points=points)
    plan.model, plan.effort, plan.role, plan.model_why = (choice.model, choice.effort,
                                                          choice.role, choice.why)


def _worktree_path(plan: Plan) -> Path:
    stem = plan.ref.branch_stem if plan.ref else plan.label
    return paths.worktrees_dir() / f"{plan.repo_name}-{stem}"


def _branch_name(deps: Deps, plan: Plan) -> str:
    if plan.ref is None:
        return plan.label
    title = plan.issue.title if plan.issue else _issue(deps, plan).title
    return plan.ref.branch(title)


def step_provision(deps: Deps, plan: Plan, undo: Undo) -> None:
    request = plan.request
    if plan.fork_source is not None:
        plan.workdir = Path(plan.fork_source.workdir or Path.cwd())
        plan.worktree = Path(plan.fork_source.worktree) if plan.fork_source.worktree else None
        plan.branch = plan.fork_source.branch
        return
    if plan.job is not None:
        _provision_resume(deps, plan)
        return
    if request.new_worktree:
        _provision_worktree(deps, plan, undo)
        return
    if request.no_worktree or plan.reading:
        artifacts = paths.artifacts_dir() / plan.label
        if not artifacts.exists():
            undo.push(lambda: shutil.rmtree(artifacts, ignore_errors=True))
        artifacts.mkdir(parents=True, exist_ok=True)
        plan.workdir = artifacts
        return
    workdir = (request.cwd or Path.cwd()).expanduser().resolve()
    if not workdir.is_dir():
        raise SpawnRefused("provision", f"{workdir} is not a directory")
    plan.workdir = workdir


def _provision_worktree(deps: Deps, plan: Plan, undo: Undo) -> None:
    assert plan.repo_path is not None
    assert plan.base is not None
    repo, base = plan.repo_path, plan.base
    tree, branch = _worktree_path(plan), _branch_name(deps, plan)
    try:
        git.fetch(repo, base)
        git.worktree_add(repo, tree, branch, f"origin/{base}")
    except git.GitError as failure:
        raise SpawnRefused("provision", str(failure)) from failure
    undo.push(lambda: git.branch_delete(repo, branch))
    undo.push(lambda: git.worktree_remove(repo, tree))
    plan.workdir, plan.worktree, plan.branch = tree, tree, branch
    plan.created_worktree = True
    plan.behind = git.commits_behind(tree, base)


def _provision_resume(deps: Deps, plan: Plan) -> None:
    assert plan.job is not None
    legs = jobs.legs_of(deps.conn, plan.job.id)
    leg = legs[0] if legs else None
    if leg and leg.worktree:
        tree = Path(leg.worktree)
        if not tree.is_dir():
            raise SpawnRefused("provision", f"the job's worktree {tree} is gone")
        plan.workdir, plan.worktree, plan.branch = tree, tree, leg.branch
        if leg.base:
            plan.behind = git.commits_behind(tree, leg.base)
        return
    plan.workdir = paths.artifacts_dir() / plan.label
    plan.workdir.mkdir(parents=True, exist_ok=True)


def step_compose(deps: Deps, plan: Plan, uuid: str, undo: Undo) -> tuple[Path, str]:
    assert plan.workdir is not None
    if plan.fork_source is not None:
        text = fork_preamble(plan.fork_source, plan.label, uuid) + "\n\n" + plan.brief.strip()
        text += "\n"
    else:
        text = protocols.compose_dispatch(_dispatch(deps, plan, uuid))
    dispatch_path, sha = write_brief(uuid, text)
    undo.push(lambda: dispatch_path.unlink(missing_ok=True))
    raw = raw_brief_path(uuid)
    io.atomic_write(raw, plan.brief, mode=0o444)
    undo.push(lambda: raw.unlink(missing_ok=True))
    return dispatch_path, sha


def raw_brief_path(uuid: str) -> Path:
    return paths.briefs_dir() / f"{uuid}.brief.md"


def _dispatch(deps: Deps, plan: Plan, uuid: str) -> protocols.Dispatch:
    assert plan.workdir is not None
    nearby: list[str] = []
    if plan.repo_name and not plan.reading:
        focus = generate.named_paths(plan.brief)
        nearby = neighbours.lines(neighbours.find(deps.conn, plan.repo_name, exclude=uuid,
                                                  focus=focus))
    repo = plan.repo
    return protocols.Dispatch(
        brief=plan.brief, workdir=plan.workdir, reading=plan.reading, key=plan.key,
        issue_number=plan.ref.number if plan.ref else None, branch=plan.branch,
        base=plan.base if plan.worktree else None, behind=plan.behind, neighbours=nearby,
        conventions=repo.conventions if repo else (), notes=repo.notes if repo else "",
        pr_authorized=plan.request.pr_authorized,
        pr_body_path=paths.artifacts_dir() / plan.label / "PR.md",
        ui_paths=repo.ui_paths if repo else ())


def fork_preamble(source: seats.Seat, label: str, uuid: str) -> str:
    return (f"You are a fork of the worker `{source.label}`: you carry its conversation, but you "
            f"are a new worker now. Your label is `{label}` and your seat is `{uuid}`. "
            f"`{source.label}` keeps its own row, branch and pull requests; do not act for it. "
            "Run `anvil set self state=working` and do only the task below.")


def write_brief(uuid: str, dispatch: str) -> tuple[Path, str]:
    target = paths.briefs_dir() / f"{uuid}.md"
    io.atomic_write(target, dispatch, mode=0o444)
    return target, hashlib.sha256(dispatch.encode()).hexdigest()


def _placement(plan: Plan) -> dict[str, object]:
    document = plan.document
    return {
        "ticket": plan.key, "repo": plan.repo_name, "base": plan.base,
        "branch": plan.branch, "worktree": str(plan.worktree) if plan.worktree else None,
        "profile": document.profile if document else None, "role": plan.role,
        "brief_verdict": plan.brief_verdict.summary if plan.brief_verdict else None,
        "brief_override": plan.override, "pr_authorized": int(plan.request.pr_authorized),
    }


def _record_launch(deps: Deps, plan: Plan, uuid: str, *, dispatch_path: Path, sha: str,
                   undo: Undo) -> None:
    conn = deps.conn
    with db.transaction(conn):
        job = plan.job
        if job is None:
            try:
                job = jobs.create_job(conn, label=plan.label, ticket=plan.key, brief_sha=sha,
                                      brief_path=str(raw_brief_path(uuid)))
            except jobs.JobError as clash:
                raise SpawnRefused("launch", str(clash)) from clash
            jobs.add_leg(conn, job.id, repo=plan.repo_name,
                         repo_path=str(plan.repo_path) if plan.repo_path else None,
                         branch=plan.branch, base=plan.base,
                         worktree=str(plan.worktree) if plan.worktree else None,
                         created_worktree=plan.created_worktree)
        else:
            _supersede_running(conn, job)
        attempt = jobs.start_attempt(conn, job.id, uuid)
        placement = {**_placement(plan), "job_id": job.id}
        try:
            seats.create(conn, uuid=uuid, label=plan.label, workdir=str(plan.workdir),
                         model=plan.model, effort=plan.effort, brief_path=str(dispatch_path),
                         brief_sha=sha, placement=placement, account=plan.account,
                         config_dir=plan.config_dir)
        except seats.SeatError as clash:
            raise SpawnRefused("launch", str(clash)) from clash
    fresh_job = plan.job is None
    job_id = job.id

    def forget_rows() -> None:
        seats.forget(conn, uuid)
        if fresh_job:
            jobs.delete_job(conn, job_id)
        else:
            jobs.end_attempt(conn, job_id, attempt.seq, "lost")

    undo.push(forget_rows)


def _supersede_running(conn: sqlite3.Connection, job: jobs.Job) -> None:
    running = jobs.running_attempt(conn, job.id)
    if running is None:
        return
    seat = seats.find(conn, running.seat_uuid)
    if seat is not None and not seat.is_gone:
        raise SpawnRefused("launch", f"job {job.label} still has a live seat ({seat.label})")
    jobs.end_attempt(conn, job.id, running.seq, "superseded")


def step_launch(deps: Deps, plan: Plan, uuid: str, *, dispatch_path: Path, sha: str,
                undo: Undo) -> Spawned:
    _record_launch(deps, plan, uuid, dispatch_path=dispatch_path, sha=sha, undo=undo)
    runtime_config = deps.config.runtime
    spec = LaunchSpec(
        uuid=uuid, model=plan.model, effort=plan.effort, launch_dir=paths.launch_dir(),
        settings_path=hooks.write_settings(), claude_bin=runtime_config.claude_bin,
        compact_window=runtime_config.compact_window, env=worker_env(paths.anvil_home()),
        fork_from=plan.fork_source.uuid if plan.fork_source else None,
        config_dir=plan.config_dir,
        boot_timeout=float(runtime_config.fork_boot_timeout) if plan.fork_source else None)
    undo.push(lambda: deps.runtime.stop(uuid))
    try:
        deps.runtime.start(spec)
        sent = deps.runtime.deliver(uuid, protocols.dispatch_pointer(dispatch_path), None,
                                    "force")
    except BootError as failure:
        detail = f"\n{failure.pane_tail}" if failure.pane_tail else ""
        raise SpawnError(f"{plan.label}: {failure.reason}{detail}") from failure
    if sent.outcome != "delivered":
        raise SpawnError(f"{plan.label}: the dispatch was not delivered: {sent.detail}")
    undo.steps.clear()
    _mark_ticket(deps, plan, uuid)
    return Spawned(seats.get(deps.conn, uuid), dispatch_path, sent, tuple(plan.findings),
                   plan.brief_verdict, plan.model_why, plan.account_why)


def _mark_ticket(deps: Deps, plan: Plan, uuid: str) -> None:
    if plan.ref is None or plan.fork_source is not None or plan.job is not None:
        return
    try:
        issues.mark_working(deps.gh, plan.ref)
    except issues.IssueError as failure:
        ledger.record(deps.conn, "issue.write_failed", str(failure), seat=uuid, ticket=plan.key)
