from __future__ import annotations

import re
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from string import Template

from anvil.briefs import issues, roles
from anvil.briefs.document import CODE_PROFILES, READING_PROFILES
from anvil.briefs.issues import Issue, IssueRef
from anvil.core import paths
from anvil.core.config import Config, RepoConfig, WipConfig
from anvil.fleet import git
from anvil.github.gh import GhRunner

TEMPLATES = "anvil.briefs.templates"
PROFILES = tuple(sorted((CODE_PROFILES | READING_PROFILES) - {"ui"}))
CONTEXT_CHARS = 6000
COMMENT_CHARS = 300
KEYWORDS = 4
NAMED_PATH = re.compile(r"`(?P<path>[\w.-]+(?:/[\w.-]+)*(?:\.\w{1,6}|/))`")
WORD = re.compile(r"[A-Za-z][A-Za-z0-9_]{3,}")
STOPWORDS = frozenset((
    "about", "above", "after", "again", "also", "because", "before", "being", "below", "between",
    "both", "could", "does", "doing", "down", "during", "each", "from", "further", "have",
    "having", "here", "into", "more", "most", "other", "over", "same", "should", "some", "such",
    "than", "that", "their", "them", "then", "there", "these", "they", "this", "those", "through",
    "under", "until", "very", "what", "when", "where", "which", "while", "will", "with", "would",
    "your", "make", "makes", "need", "needs", "want", "wants", "should", "using", "used", "work",
    "works", "function", "functions", "file", "files", "next", "them",
))
ADR_DIRS = ("docs/adr", "docs/adrs", "adr", "doc/adr")


class GenerateError(Exception):
    pass


@dataclass(frozen=True)
class Target:
    name: str
    config: RepoConfig
    branch: str
    report: Path

    @property
    def path(self) -> Path:
        return Path(self.config.path).expanduser()

    @property
    def base(self) -> str:
        return self.config.default_branch


def template(name: str) -> Template:
    source = resources.files(TEMPLATES).joinpath(name)
    if not source.is_file():
        raise GenerateError(f"no template {name}")
    return Template(source.read_text())


def default_profile(issue: Issue) -> str:
    return "bug" if issue.is_bug else "feature"


def quoted(text: str) -> str:
    body = text.strip() or "(the issue has no description)"
    if len(body) > CONTEXT_CHARS:
        body = body[:CONTEXT_CHARS] + "\n… (cut; read the issue for the rest)"
    return "\n".join(f"> {line}" if line.strip() else ">" for line in body.splitlines())


def comments_block(issue: Issue) -> str:
    if not issue.comments:
        return ""
    lines = ["", "Newest comments:", ""]
    for comment in issue.comments:
        text = " ".join(comment.body.split())
        if len(text) > COMMENT_CHARS:
            text = text[:COMMENT_CHARS] + "…"
        lines.append(f"> **{comment.author}** ({comment.at[:10]}): {text}")
    return "\n".join(lines)


def keywords(issue: Issue) -> list[str]:
    seen: list[str] = []
    for word in WORD.findall(issue.title):
        lowered = word.lower()
        if lowered not in STOPWORDS and lowered not in seen:
            seen.append(lowered)
    return seen[:KEYWORDS]


def named_paths(text: str) -> list[str]:
    found: list[str] = []
    for match in NAMED_PATH.finditer(text):
        path = match["path"].rstrip("/")
        if path not in found and ("/" in match["path"] or "." in path):
            found.append(path)
    return found


def verify_first(issue: Issue, target: Target) -> str:
    ref = f"origin/{target.base}"
    lines: list[str] = []
    for path in named_paths(issue.body):
        if git.path_exists_at(target.path, ref, path):
            lines.append(f"- `{path}` is on `{ref}`: read it before changing anything.")
        else:
            lines.append(f"- `{path}` is not on `{ref}`: the issue may be out of date; find "
                         "where it went before relying on it.")
    lines.append(f"- Run `git log --oneline -5 {ref}` and read the files the Acceptance lines "
                 "name.")
    return "\n".join(lines)


def builds_on(issue: Issue, target: Target, words: list[str]) -> str:
    ref = f"origin/{target.base}"
    files = git.grep_files(target.path, ref, words, limit=8)
    adrs = [f for f in files if f.startswith(ADR_DIRS)]
    code = [f for f in files if f not in adrs]
    lines = [f"- `{f}` (ADR)" for f in adrs] + [f"- `{f}`" for f in code]
    lines += [f"- `{p}` (named in the issue)" for p in named_paths(issue.body)
              if f"- `{p}`" not in lines and git.path_exists_at(target.path, ref, p)]
    if not lines:
        shown = ", ".join(words) or "the title's words"
        return (f"- Nothing found to build on: this looks new because no file on `{ref}` "
                f"mentions {shown}.")
    return "\n".join(lines)


def searched(issue: Issue, target: Target, words: list[str], gh: GhRunner) -> str:
    ref = f"origin/{target.base}"
    pattern = " ".join(f"-e {w}" for w in words)
    hits = len(git.grep_files(target.path, ref, words, limit=100))
    lines = [f"- `git grep -l -i {pattern} {ref}`: {hits} file(s)."]
    repo = target.config.github or issue.ref.repo
    others = issues.search_open_issues(gh, repo, words, exclude=issue.ref.number)
    if others:
        lines += [f"- Open issue #{n}: {title}" for n, title in others]
    else:
        lines.append(f"- Open issues in {repo} matching `{' '.join(words)}`: none besides this.")
    return "\n".join(lines)


def acceptance(issue: Issue) -> str:
    return "\n".join(f"- [ ] {item}" for item in issue.acceptance)


def generate(issue: Issue, *, profile: str, target: Target, wip: WipConfig,
             gh: GhRunner) -> str:
    if profile not in PROFILES:
        raise GenerateError(f"profile {profile!r} is not one of {', '.join(PROFILES)}")
    words = keywords(issue)
    reading = profile in READING_PROFILES
    values = {
        "profile": profile, "role": roles.PROFILE_ROLES.get(profile, ""),
        "key": issue.ref.key, "repo": target.name, "title": issue.title, "url": issue.url,
        "context": quoted(issue.body), "comments": comments_block(issue), "base": target.base,
        "branch": target.branch, "pr_files": str(wip.pr_files),
        "pr_lines": f"{wip.pr_lines:,}", "report": str(target.report),
        "acceptance": acceptance(issue), "verify_first": verify_first(issue, target),
        "builds_on": "" if reading else builds_on(issue, target, words),
        "searched": "" if reading else searched(issue, target, words, gh),
    }
    values["profile_sections"] = template(f"profiles/{profile}.md").substitute(values).strip()
    values["common"] = template("common.md").substitute(values).strip()
    delivery = "delivery-report.md" if reading else "delivery-pr.md"
    values["delivery"] = template(delivery).substitute(values).strip()
    text = template("brief.md").substitute(values)
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


@dataclass(frozen=True)
class TicketBrief:
    issue: Issue
    profile: str
    text: str


def ticket_brief(gh: GhRunner, config: Config, ref: IssueRef, *, profile: str | None,
                 repo_name: str, label: str) -> TicketBrief:
    repo = config.repos.get(repo_name)
    if repo is None:
        raise GenerateError(f"repo {repo_name!r} is not configured")
    issue = issues.view(gh, ref)
    chosen = profile or default_profile(issue)
    target = Target(name=repo_name, config=repo, branch=ref.branch(issue.title),
                    report=paths.artifacts_dir() / label / "report.md")
    git.fetch(target.path, target.base)
    return TicketBrief(issue, chosen, generate(issue, profile=chosen, target=target,
                                              wip=config.wip, gh=gh))
