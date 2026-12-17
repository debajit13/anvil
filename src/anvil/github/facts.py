from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from importlib import resources
from typing import Any

from anvil.core import jsonish
from anvil.core.jsonish import Obj
from anvil.github.gh import GhRunner

PR_URL = re.compile(r"^https://github\.com/(?P<owner>[\w.-]+)/(?P<name>[\w.-]+)/pull/(?P<n>\d+)/?$")
REVIEW_MARKER = re.compile(r"<!--\s*anvil-review head=(?P<head>[0-9a-f]+) round=(?P<round>\d+)")
GREEN = frozenset({"SUCCESS", "NEUTRAL", "SKIPPED"})
PENDING = frozenset({"PENDING", "EXPECTED", "QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED"})


class FactsError(Exception):
    pass


@dataclass(frozen=True)
class PrRef:
    owner: str
    name: str
    number: int

    @property
    def repo(self) -> str:
        return f"{self.owner}/{self.name}"

    @property
    def url(self) -> str:
        return f"https://github.com/{self.owner}/{self.name}/pull/{self.number}"


@dataclass(frozen=True)
class Review:
    id: str
    state: str
    author: str
    commit: str
    body: str
    submitted_at: str

    @property
    def ours(self) -> bool:
        return REVIEW_MARKER.search(self.body) is not None


@dataclass(frozen=True)
class Comment:
    id: str
    author: str
    body: str
    created_at: str = ""


@dataclass(frozen=True)
class Thread:
    id: str
    resolved: bool
    outdated: bool
    path: str
    line: int | None
    comments: tuple[Comment, ...]


@dataclass(frozen=True)
class Check:
    id: str
    name: str
    kind: str
    state: str
    required: bool
    description: str = ""
    creator: str = ""
    details_url: str = ""
    run_id: int | None = None

    @property
    def green(self) -> bool:
        return self.state in GREEN

    @property
    def pending(self) -> bool:
        return self.state in PENDING


@dataclass(frozen=True)
class Issue:
    number: int
    title: str
    body: str


@dataclass(frozen=True)
class PullFacts:
    url: str
    repo: str
    number: int
    state: str
    draft: bool
    title: str
    body: str
    head_ref: str
    base_ref: str
    head_sha: str
    author: str
    mergeable: str
    merge_state: str
    labels: tuple[str, ...] = ()
    files: tuple[tuple[str, int, int], ...] = ()
    file_count: int = 0
    issues: tuple[Issue, ...] = ()
    reviews: tuple[Review, ...] = ()
    threads: tuple[Thread, ...] = ()
    checks: tuple[Check, ...] = field(default=())

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)

    def check(self, name: str) -> Check | None:
        return next((c for c in self.checks if c.name == name), None)

    def open_threads(self) -> list[Thread]:
        return [t for t in self.threads if not t.resolved]


def parse_url(url: str) -> PrRef:
    found = PR_URL.match(url.strip())
    if found is None:
        raise FactsError(f"not a pull request URL: {url}")
    return PrRef(found["owner"], found["name"], int(found["n"]))


def query_text() -> str:
    return resources.files("anvil.github").joinpath("queries/pr_facts.graphql").read_text()


def read(gh: GhRunner, url: str) -> PullFacts:
    ref = parse_url(url)
    result = gh.run(["api", "graphql", "-F", f"owner={ref.owner}", "-F", f"name={ref.name}",
                     "-F", f"number={ref.number}", "-f", f"query={query_text()}"])
    if not result.ok:
        raise FactsError(f"reading {url}: {result.describe()}")
    data = jsonish.loads_obj(result.stdout)
    if data is None:
        raise FactsError(f"reading {url}: the answer was not JSON")
    return parse(data, ref)


def _login(node: Obj) -> str:
    return jsonish.text(jsonish.obj(node, "author"), "login")


def _nodes(node: Obj, key: str) -> list[Obj]:
    return [jsonish.as_obj(n) for n in jsonish.items(jsonish.obj(node, key), "nodes")]


def parse(data: Obj, ref: PrRef) -> PullFacts:
    pr = jsonish.obj(jsonish.obj(jsonish.obj(data, "data"), "repository"), "pullRequest")
    if not pr:
        raise FactsError(f"{ref.url}: no such pull request")
    files_node = jsonish.obj(pr, "files")
    commits = _nodes(pr, "commits")
    head_commit = jsonish.obj(commits[0], "commit") if commits else {}
    rollup = jsonish.obj(head_commit, "statusCheckRollup")
    return PullFacts(
        url=ref.url, repo=ref.repo, number=ref.number,
        state=jsonish.text(pr, "state"), draft=bool(pr.get("isDraft")),
        title=jsonish.text(pr, "title"), body=jsonish.text(pr, "body"),
        head_ref=jsonish.text(pr, "headRefName"), base_ref=jsonish.text(pr, "baseRefName"),
        head_sha=jsonish.text(pr, "headRefOid"), author=_login(pr),
        mergeable=jsonish.text(pr, "mergeable"), merge_state=jsonish.text(pr, "mergeStateStatus"),
        labels=tuple(jsonish.text(n, "name") for n in _nodes(pr, "labels")),
        files=tuple((jsonish.text(n, "path"), jsonish.integer(n, "additions") or 0,
                     jsonish.integer(n, "deletions") or 0) for n in _nodes(pr, "files")),
        file_count=jsonish.integer(files_node, "totalCount") or 0,
        issues=tuple(Issue(jsonish.integer(n, "number") or 0, jsonish.text(n, "title"),
                           jsonish.text(n, "body"))
                     for n in _nodes(pr, "closingIssuesReferences")),
        reviews=tuple(Review(jsonish.text(n, "id"), jsonish.text(n, "state"), _login(n),
                             jsonish.text(jsonish.obj(n, "commit"), "oid"),
                             jsonish.text(n, "body"), jsonish.text(n, "submittedAt"))
                      for n in _nodes(pr, "reviews")),
        threads=tuple(_thread(n) for n in _nodes(pr, "reviewThreads")),
        checks=tuple(_check(n) for n in _nodes(rollup, "contexts")),
    )


def _thread(node: Obj) -> Thread:
    return Thread(
        id=jsonish.text(node, "id"), resolved=bool(node.get("isResolved")),
        outdated=bool(node.get("isOutdated")), path=jsonish.text(node, "path"),
        line=jsonish.integer(node, "line"),
        comments=tuple(Comment(jsonish.text(c, "id"), _login(c), jsonish.text(c, "body"),
                               jsonish.text(c, "createdAt"))
                       for c in _nodes(node, "comments")))


def _check(node: Obj) -> Check:
    required = bool(node.get("isRequired"))
    if jsonish.text(node, "__typename") == "StatusContext":
        return Check(id=jsonish.text(node, "id"), name=jsonish.text(node, "context"),
                     kind="status", state=jsonish.text(node, "state"), required=required,
                     description=jsonish.text(node, "description"),
                     creator=jsonish.text(jsonish.obj(node, "creator"), "login"))
    status = jsonish.text(node, "status")
    state = jsonish.text(node, "conclusion") if status == "COMPLETED" else status
    run = jsonish.obj(jsonish.obj(node, "checkSuite"), "workflowRun")
    return Check(id=jsonish.text(node, "id"), name=jsonish.text(node, "name"), kind="check",
                 state=state or "PENDING", required=required,
                 details_url=jsonish.text(node, "detailsUrl"),
                 run_id=jsonish.integer(run, "databaseId"))


def from_json(raw: str) -> PullFacts | None:
    try:
        data: Any = json.loads(raw)
        return PullFacts(
            url=data["url"], repo=data["repo"], number=data["number"], state=data["state"],
            draft=data["draft"], title=data["title"], body=data["body"],
            head_ref=data["head_ref"], base_ref=data["base_ref"], head_sha=data["head_sha"],
            author=data["author"], mergeable=data["mergeable"], merge_state=data["merge_state"],
            labels=tuple(data["labels"]),
            files=tuple((f[0], f[1], f[2]) for f in data["files"]),
            file_count=data["file_count"],
            issues=tuple(Issue(**i) for i in data["issues"]),
            reviews=tuple(Review(**r) for r in data["reviews"]),
            threads=tuple(Thread(id=t["id"], resolved=t["resolved"], outdated=t["outdated"],
                                 path=t["path"], line=t["line"],
                                 comments=tuple(Comment(**c) for c in t["comments"]))
                          for t in data["threads"]),
            checks=tuple(Check(**c) for c in data["checks"]))
    except (ValueError, KeyError, TypeError, IndexError):
        return None


@dataclass(frozen=True)
class Probe:
    changed: bool
    etag: str
    error: str = ""


def probe(gh: GhRunner, url: str, etag: str | None) -> Probe:
    ref = parse_url(url)
    args = ["api", "-i", f"repos/{ref.repo}/pulls/{ref.number}"]
    if etag:
        args += ["-H", f"If-None-Match: {etag}"]
    result = gh.run(args)
    head = result.stdout.split("\r\n\r\n", 1)[0].split("\n\n", 1)[0]
    status = head.splitlines()[0] if head else ""
    found = re.search(r"(?im)^etag:\s*(\S+)", head)
    new_etag = found.group(1) if found else (etag or "")
    if " 304" in status:
        return Probe(False, new_etag)
    if not result.ok and " 304" not in result.stderr:
        return Probe(True, etag or "", result.describe())
    return Probe(bool(etag) and new_etag != etag, new_etag)
