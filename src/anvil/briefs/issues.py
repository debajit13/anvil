from __future__ import annotations

import json
import re
from dataclasses import dataclass

from anvil.core import jsonish
from anvil.core.jsonish import Obj
from anvil.github.gh import GhRunner

RECENT_COMMENTS = 5
SLUG_WORDS = 6
SLUG_CHARS = 40
FULL_KEY = re.compile(r"^(?P<repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#(?P<number>\d+)$")
SHORT_KEY = re.compile(r"^(?P<prefix>[A-Za-z][A-Za-z0-9]*)-(?P<number>\d+)$")
CHECKBOX = re.compile(r"^\s*[-*]\s+\[[ xX]\]\s+(?P<text>.+?)\s*$")
LIST_ITEM = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+(?P<text>.+?)\s*$")
HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(?P<title>.+?)\s*#*\s*$")
POINTS_LABEL = re.compile(r"^points?[:=\s]\s*(?P<n>\d+(?:\.\d+)?)$", re.IGNORECASE)
ACCEPTANCE_HEADINGS = ("acceptance", "acceptance criteria", "deliverables", "done when")
VIEW_FIELDS = "title,body,labels,comments,assignees,state,url"
WORKING_LABEL = "anvil:working"
IN_REVIEW_LABEL = "anvil:in-review"
ANVIL_LABELS = {WORKING_LABEL: ("1D76DB", "An Anvil worker is on it"),
                IN_REVIEW_LABEL: ("5319E7", "An Anvil pull request is in review")}


class IssueError(Exception):
    pass


@dataclass(frozen=True)
class IssueRef:
    repo: str
    number: int
    prefix: str | None = None

    @property
    def key(self) -> str:
        return f"{self.prefix}-{self.number}" if self.prefix else f"{self.repo}#{self.number}"

    @property
    def branch_stem(self) -> str:
        return f"{self.prefix}-{self.number}" if self.prefix else f"issue-{self.number}"

    def branch(self, title: str) -> str:
        slug = slugify(title)
        return f"{self.branch_stem}-{slug}" if slug else self.branch_stem


@dataclass(frozen=True)
class Comment:
    author: str
    body: str
    at: str


@dataclass(frozen=True)
class Issue:
    ref: IssueRef
    title: str
    body: str
    labels: tuple[str, ...]
    comments: tuple[Comment, ...]
    state: str
    url: str
    assignees: tuple[str, ...]

    @property
    def is_bug(self) -> bool:
        return any(label.lower() in ("bug", "type:bug", "kind/bug") for label in self.labels)

    @property
    def points(self) -> float | None:
        for label in self.labels:
            found = POINTS_LABEL.match(label.strip())
            if found:
                return float(found["n"])
        return None

    @property
    def acceptance(self) -> list[str]:
        return acceptance_items(self.body)


def parse_key(text: str, prefixes: dict[str, str]) -> IssueRef:
    key = text.strip()
    full = FULL_KEY.match(key)
    if full:
        repo = full["repo"]
        alias = next((p for p, r in prefixes.items() if r.lower() == repo.lower()), None)
        return IssueRef(repo, int(full["number"]), alias)
    short = SHORT_KEY.match(key)
    if short:
        prefix = short["prefix"]
        matches = {p: r for p, r in prefixes.items() if p.upper() == prefix.upper()}
        if not matches:
            known = ", ".join(sorted(prefixes)) or "none"
            raise IssueError(f"{key}: no repository for prefix {prefix} (configured: {known}; "
                             "add it under [issues.prefixes] or use owner/repo#N)")
        alias, repo = next(iter(matches.items()))
        return IssueRef(repo, int(short["number"]), alias)
    raise IssueError(f"{key}: expected owner/repo#N or PREFIX-N")


def slugify(title: str) -> str:
    words = re.findall(r"[a-z0-9]+", title.lower())[:SLUG_WORDS]
    slug = "-".join(words)
    return slug[:SLUG_CHARS].rstrip("-")


def acceptance_items(body: str) -> list[str]:
    checks = [m["text"] for line in body.splitlines() if (m := CHECKBOX.match(line))]
    if checks:
        return checks
    items: list[str] = []
    inside = False
    for line in body.splitlines():
        heading = HEADING.match(line)
        if heading:
            inside = heading["title"].strip().lower().rstrip(":") in ACCEPTANCE_HEADINGS
            continue
        item = LIST_ITEM.match(line) if inside else None
        if item:
            items.append(item["text"])
    return items


def _must(gh: GhRunner, args: list[str]) -> str:
    result = gh.run(args)
    if not result.ok:
        raise IssueError(f"gh {' '.join(args[:3])}: {result.describe()}")
    return result.stdout


def _comment(raw: object) -> Comment:
    data = jsonish.as_obj(raw)
    return Comment(author=jsonish.text(jsonish.obj(data, "author"), "login"),
                   body=jsonish.text(data, "body"), at=jsonish.text(data, "createdAt"))


def parse_view(ref: IssueRef, data: Obj) -> Issue:
    labels = tuple(jsonish.text(jsonish.as_obj(x), "name") for x in jsonish.items(data, "labels"))
    comments = tuple(_comment(x) for x in jsonish.items(data, "comments"))
    assignees = tuple(jsonish.text(jsonish.as_obj(x), "login")
                      for x in jsonish.items(data, "assignees"))
    return Issue(ref=ref, title=jsonish.text(data, "title"), body=jsonish.text(data, "body"),
                 labels=labels, comments=comments[-RECENT_COMMENTS:],
                 state=jsonish.text(data, "state"), url=jsonish.text(data, "url"),
                 assignees=assignees)


def view(gh: GhRunner, ref: IssueRef) -> Issue:
    raw = _must(gh, ["issue", "view", str(ref.number), "--repo", ref.repo, "--json", VIEW_FIELDS])
    data = jsonish.loads_obj(raw)
    if data is None:
        raise IssueError(f"{ref.key}: gh returned no issue")
    return parse_view(ref, data)


def open_prs_naming(gh: GhRunner, ref: IssueRef) -> list[str]:
    raw = _must(gh, ["pr", "list", "--repo", ref.repo, "--state", "open", "--search", ref.key,
                     "--json", "url,title,headRefName,body"])
    closes = re.compile(rf"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#{ref.number}\b",
                        re.IGNORECASE)
    names_key = re.compile(rf"(?<![\w-]){re.escape(ref.key)}(?!\d)", re.IGNORECASE)
    names_branch = re.compile(rf"{re.escape(ref.branch_stem)}(?:-|$)", re.IGNORECASE)
    found: list[str] = []
    for raw_pr in jsonish.as_list(json.loads(raw or "[]")):
        pr = jsonish.as_obj(raw_pr)
        title, branch = jsonish.text(pr, "title"), jsonish.text(pr, "headRefName")
        if (names_key.search(title) or names_branch.match(branch)
                or closes.search(jsonish.text(pr, "body"))):
            found.append(jsonish.text(pr, "url"))
    return found


def search_open_issues(gh: GhRunner, repo: str, words: list[str],
                       exclude: int | None = None, limit: int = 5) -> list[tuple[int, str]]:
    if not words:
        return []
    raw = _must(gh, ["issue", "list", "--repo", repo, "--state", "open", "--search",
                     " ".join(words), "--limit", str(limit + 1), "--json", "number,title"])
    found: list[tuple[int, str]] = []
    for raw_issue in jsonish.as_list(json.loads(raw or "[]")):
        issue = jsonish.as_obj(raw_issue)
        number = jsonish.integer(issue, "number")
        if number is not None and number != exclude:
            found.append((number, jsonish.text(issue, "title")))
    return found[:limit]


def ensure_label(gh: GhRunner, repo: str, label: str) -> None:
    color, description = ANVIL_LABELS[label]
    _must(gh, ["label", "create", label, "--repo", repo, "--color", color, "--description",
               description, "--force"])


def mark_working(gh: GhRunner, ref: IssueRef) -> None:
    ensure_label(gh, ref.repo, WORKING_LABEL)
    _must(gh, ["issue", "edit", str(ref.number), "--repo", ref.repo, "--add-assignee", "@me",
               "--add-label", WORKING_LABEL])


def unmark_working(gh: GhRunner, ref: IssueRef) -> None:
    _must(gh, ["issue", "edit", str(ref.number), "--repo", ref.repo, "--remove-label",
               WORKING_LABEL])


def comment_pr_link(gh: GhRunner, ref: IssueRef, pr_url: str) -> None:
    _must(gh, ["issue", "comment", str(ref.number), "--repo", ref.repo, "--body",
               f"Anvil opened {pr_url} for this issue."])
