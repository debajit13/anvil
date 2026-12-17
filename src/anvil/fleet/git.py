from __future__ import annotations

from pathlib import Path

from anvil.core import proc

GIT = "git"
FAST = 30.0
NETWORK = 120.0


class GitError(Exception):
    pass


def _git(cwd: Path, *args: str, timeout: float = FAST) -> proc.Result:
    return proc.run([GIT, "-C", str(cwd), *args], timeout=timeout)


def _must(cwd: Path, *args: str, timeout: float = FAST) -> str:
    result = _git(cwd, *args, timeout=timeout)
    if not result.ok:
        raise GitError(f"git {' '.join(args)} in {cwd}: {result.describe()}")
    return result.stdout


def fetch(repo: Path, base: str) -> None:
    _must(repo, "fetch", "--quiet", "origin", base, timeout=NETWORK)


def ref_exists(repo: Path, ref: str) -> bool:
    return _git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").ok


def branch_exists(repo: Path, branch: str) -> bool:
    return ref_exists(repo, f"refs/heads/{branch}")


def worktree_add(repo: Path, path: Path, branch: str, start: str) -> None:
    if path.exists():
        raise GitError(f"{path} already exists")
    if branch_exists(repo, branch):
        raise GitError(f"branch {branch} already exists in {repo}")
    path.parent.mkdir(parents=True, exist_ok=True)
    _must(repo, "worktree", "add", "--quiet", "--no-track", "-b", branch, str(path), start)


def worktree_remove(repo: Path, path: Path) -> None:
    _must(repo, "worktree", "remove", str(path))


def branch_delete(repo: Path, branch: str) -> None:
    _must(repo, "branch", "-D", branch)


def dirty_lines(path: Path) -> list[str]:
    return [line for line in _must(path, "status", "--porcelain").splitlines() if line.strip()]


def current_branch(path: Path) -> str:
    return _must(path, "rev-parse", "--abbrev-ref", "HEAD").strip()


def head(path: Path) -> str:
    return _must(path, "rev-parse", "HEAD").strip()


def unpushed_commits(path: Path, branch: str, base: str) -> int:
    remote = f"origin/{branch}"
    against = remote if ref_exists(path, remote) else f"origin/{base}"
    return int(_must(path, "rev-list", "--count", f"{against}..{branch}").strip() or 0)


def commits_behind(path: Path, base: str) -> int:
    return int(_must(path, "rev-list", "--count", f"HEAD..origin/{base}").strip() or 0)


def commits_ahead(repo: Path, base: str, branch: str) -> int:
    return int(_must(repo, "rev-list", "--count", f"origin/{base}..{branch}").strip() or 0)


def changed_files(path: Path, base: str) -> list[str]:
    committed = _must(path, "diff", "--name-only", f"origin/{base}...HEAD").splitlines()
    working = _must(path, "diff", "--name-only", "HEAD").splitlines()
    untracked = _must(path, "ls-files", "--others", "--exclude-standard").splitlines()
    return sorted({name for name in (*committed, *working, *untracked) if name})


def path_exists_at(repo: Path, ref: str, name: str) -> bool:
    return _git(repo, "cat-file", "-e", f"{ref}:{name}").ok


def grep_files(repo: Path, ref: str, words: list[str], limit: int = 10) -> list[str]:
    if not words:
        return []
    patterns = [part for word in words for part in ("-e", word)]
    result = _git(repo, "grep", "-l", "-i", "-F", *patterns, ref, "--")
    if result.returncode not in (0, 1):
        raise GitError(f"git grep in {repo}: {result.describe()}")
    prefix = f"{ref}:"
    names = [line.removeprefix(prefix) for line in result.stdout.splitlines()]
    return names[:limit]
