from __future__ import annotations

import re
import shlex
from collections.abc import Callable
from dataclasses import dataclass

SEGMENT_BREAK = re.compile(r"&&|\|\||[;\n|&]|\$\(|`|\)")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
PREFIX_WORDS = frozenset({"sudo", "command", "env", "exec", "nohup", "time", "builtin"})
SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh"})
MAX_SHELL_DEPTH = 3
GIT_VALUE_OPTIONS = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace"})
FORCE_FLAGS = frozenset({"-f", "--force", "--force-with-lease", "--force-if-includes"})
EVERYTHING_FLAGS = frozenset({"--all", "--mirror", "--tags"})
PUSH_VALUE_OPTIONS = frozenset({"-o", "--push-option", "--repo", "--receive-pack", "--exec"})
STATUS_PATH = re.compile(r"(?:^|/)statuses/|/dismissals\b")
WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
FIELD_FLAGS = frozenset({"-f", "-F", "--field", "--raw-field", "--input"})
DEFAULT_BRANCHES = ("main", "master")
MIGHT_MATTER = re.compile(r"\b(?:git|gh|anvil)\b")
MERGE_PATH = re.compile(r"(?:^|/)pulls/\d+/merge\b")
MERGE_MUTATION = re.compile(r"\b(?:mergePullRequest|enablePullRequestAutoMerge)\b")
ANVIL_READ_ONLY_MERGE = frozenset({"--check", "--dry-run", "status"})

NEVER_MERGE = ("Workers never merge. Push your branch and end with TASK_COMPLETE; Anvil merges "
               "when its policy is met.")


@dataclass(frozen=True)
class Facts:
    own_branch: str | None
    base: str | None
    current_branch: Callable[[str | None], str | None]
    own_pr: str | None = None
    open_prs: Callable[[], tuple[int, int]] | None = None

    def defaults(self) -> tuple[str, ...]:
        return (self.base,) if self.base else DEFAULT_BRANCHES


@dataclass(frozen=True)
class Decision:
    allow: bool
    reason: str = ""


ALLOW = Decision(True)


REDIRECT_ALONE = re.compile(r"^\d*(?:>>?|<|&>)$")
REDIRECT_JOINED = re.compile(r"^\d*(?:>>?|<|&>)\S+$")


def _without_redirects(words: list[str]) -> list[str]:
    kept: list[str] = []
    target_next = False
    for word in words:
        if target_next:
            target_next = False
        elif REDIRECT_ALONE.match(word):
            target_next = True
        elif not REDIRECT_JOINED.match(word):
            kept.append(word)
    return kept


def _words(piece: str) -> list[str]:
    try:
        words = shlex.split(piece, comments=True)
    except ValueError:
        words = [word.strip("'\"") for word in piece.split()]
    while words and (ASSIGNMENT.match(words[0]) or words[0] in PREFIX_WORDS):
        words = words[1:]
    return _without_redirects([word for word in words if word])


def _inner_script(words: list[str]) -> str | None:
    program = words[0].rsplit("/", 1)[-1]
    if program == "eval":
        return " ".join(words[1:])
    if program not in SHELLS:
        return None
    for index, word in enumerate(words[1:], start=1):
        if word.startswith("-") and not word.startswith("--") and "c" in word[1:]:
            return " ".join(words[index + 1:])
    return None


def segments(command: str, depth: int = 0) -> list[list[str]]:
    found: list[list[str]] = []
    for piece in SEGMENT_BREAK.split(command):
        words = _words(piece)
        if not words:
            continue
        script = _inner_script(words) if depth < MAX_SHELL_DEPTH else None
        if script is None:
            found.append(words)
        else:
            found.extend(segments(script, depth + 1))
    return found


def _git_subcommand(words: list[str]) -> tuple[str | None, str | None, list[str]]:
    directory: str | None = None
    rest = words[1:]
    while rest and rest[0].startswith("-"):
        option = rest.pop(0)
        if option in GIT_VALUE_OPTIONS and rest:
            value = rest.pop(0)
            if option == "-C":
                directory = value
    if not rest:
        return None, directory, []
    return rest[0], directory, rest[1:]


def _push_targets(args: list[str]) -> tuple[set[str], list[str]]:
    flags: set[str] = set()
    positional: list[str] = []
    skip = False
    for arg in args:
        if skip:
            skip = False
            continue
        if arg in PUSH_VALUE_OPTIONS:
            skip = True
        elif arg.startswith("--force-with-lease") or arg.startswith("--force-if-includes"):
            flags.add("--force")
        elif arg.startswith("--"):
            flags.add(arg.split("=", 1)[0])
        elif arg.startswith("-") and len(arg) > 1:
            flags.update(f"-{letter}" for letter in arg[1:])
        else:
            positional.append(arg)
    return flags, positional[1:]


def _destination(refspec: str, current: str | None) -> tuple[str | None, bool]:
    forced = refspec.startswith("+")
    spec = refspec.lstrip("+")
    source, colon, target = spec.partition(":")
    name = target if colon else source
    if name in ("HEAD", "@"):
        name = current or name
    return name.removeprefix("refs/heads/") or None, forced


def check_push(args: list[str], directory: str | None, facts: Facts) -> Decision:
    flags, refspecs = _push_targets(args)
    current = facts.current_branch(directory)
    if flags & EVERYTHING_FLAGS:
        return Decision(False, f"`git push {' '.join(sorted(flags & EVERYTHING_FLAGS))}` pushes "
                               "more than your branch; push only your own branch.")
    destinations = [_destination(spec, current) for spec in refspecs] or [(current, False)]
    forced_any = bool(flags & FORCE_FLAGS) or any(forced for _, forced in destinations)
    for name, _ in destinations:
        if name in facts.defaults():
            return Decision(False, f"Pushing to the default branch `{name}` is refused: push "
                                   f"your own branch ({facts.own_branch or 'the one Anvil made'}"
                                   ") and let Anvil merge it.")
        if forced_any and name != facts.own_branch:
            return Decision(False, f"Force-pushing `{name or 'this branch'}` is refused: only "
                                   f"the branch Anvil created for you "
                                   f"(`{facts.own_branch or 'none'}`) may be force-pushed.")
    return ALLOW


def _api_call(args: list[str]) -> tuple[str, bool, str]:
    method, writes, path = "GET", False, ""
    queue = list(args)
    while queue:
        arg = queue.pop(0)
        if arg in ("-X", "--method") and queue:
            method = queue.pop(0).upper()
        elif arg.startswith("--method="):
            method = arg.split("=", 1)[1].upper()
        elif arg in FIELD_FLAGS:
            writes = True
            if queue:
                queue.pop(0)
        elif arg in ("-H", "--header", "-q", "--jq", "-t", "--template", "--hostname"):
            if queue:
                queue.pop(0)
        elif not arg.startswith("-") and not path:
            path = arg
    return method, writes, path


def check_pr_create(facts: Facts) -> Decision:
    if facts.own_pr:
        return Decision(False, f"One open pull request per worker: you already opened "
                               f"{facts.own_pr}. Push more commits to it instead.")
    if facts.open_prs is not None:
        count, limit = facts.open_prs()
        if limit and count >= limit:
            return Decision(False, f"The fleet already has {count} open pull requests (the "
                                   f"limit is {limit}). Stop at `pushed` and tell the "
                                   "coordinator.")
    return ALLOW


def check_gh(words: list[str], facts: Facts | None = None) -> Decision:
    rest = words[1:]
    if rest[:2] == ["pr", "merge"]:
        return Decision(False, NEVER_MERGE)
    if rest[:2] == ["pr", "create"] and facts is not None:
        return check_pr_create(facts)
    if rest[:1] != ["api"]:
        return ALLOW
    return check_api(rest[1:])


def check_api(args: list[str]) -> Decision:
    if any(MERGE_MUTATION.search(part) for part in args):
        return Decision(False, NEVER_MERGE)
    method, writes, path = _api_call(args)
    writing = method in WRITE_METHODS or (writes and method == "GET")
    if writing and MERGE_PATH.search(path):
        return Decision(False, NEVER_MERGE)
    if writing and STATUS_PATH.search(path):
        return Decision(False, "Setting commit statuses or dismissing reviews is Anvil's job, "
                               "not a worker's: the review status must come from Anvil itself.")
    return ALLOW


def check_anvil(words: list[str]) -> Decision:
    rest = words[1:]
    if rest[:1] == ["merge"]:
        if ANVIL_READ_ONLY_MERGE & set(rest[1:]):
            return ALLOW
        return Decision(False, NEVER_MERGE)
    if rest[:2] in (["pr", "unhold"], ["review", "run"], ["review", "queue"]):
        return Decision(False, "That is the owner's or anvild's job, not a worker's.")
    return ALLOW


def wrapped(words: list[str]) -> list[str] | None:
    if words[1:3] != ["heavy", "run"]:
        return None
    rest = words[3:]
    if "--" in rest:
        return rest[rest.index("--") + 1:]
    options_with_values = {"--wait", "--timeout"}
    index = 0
    while index < len(rest) and rest[index].startswith("-"):
        index += 2 if rest[index] in options_with_values else 1
    return rest[index:]


def check_words(words: list[str], facts: Facts) -> Decision:
    if not words:
        return ALLOW
    program = words[0].rsplit("/", 1)[-1]
    if program == "gh":
        return check_gh(words, facts)
    if program == "anvil":
        inner = wrapped(words)
        return check_words(inner, facts) if inner is not None else check_anvil(words)
    if program == "git":
        sub, directory, args = _git_subcommand(words)
        return check_push(args, directory, facts) if sub == "push" else ALLOW
    return ALLOW


def decide(command: str, facts: Facts) -> Decision:
    if not MIGHT_MATTER.search(command):
        return ALLOW
    for words in segments(command):
        found = check_words(words, facts)
        if not found.allow:
            return found
    return ALLOW
