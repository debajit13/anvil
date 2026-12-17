from __future__ import annotations

from pathlib import Path

import pytest

from anvil.fleet import git
from tests.gitrepo import commit_file, make_clone
from tests.gitrepo import git as run_git


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    return make_clone(tmp_path)


def test_a_worktree_on_a_new_branch_from_the_base(clone: Path, tmp_path: Path) -> None:
    git.fetch(clone, "main")
    tree = tmp_path / "wt" / "repo-SBX-1"
    git.worktree_add(clone, tree, "SBX-1-multiply", "origin/main")
    assert git.current_branch(tree) == "SBX-1-multiply"
    assert git.dirty_lines(tree) == []
    assert git.commits_ahead(clone, "main", "SBX-1-multiply") == 0
    with pytest.raises(git.GitError, match="already exists"):
        git.worktree_add(clone, tmp_path / "other", "SBX-1-multiply", "origin/main")


def test_dirty_unpushed_and_changed_files(clone: Path, tmp_path: Path) -> None:
    tree = tmp_path / "wt"
    git.worktree_add(clone, tree, "work", "origin/main")
    (tree / "notes.txt").write_text("x")
    assert git.dirty_lines(tree) == ["?? notes.txt"]
    commit_file(tree, "calc.py", "def add(a, b):\n    return b + a\n", "swap")
    assert git.unpushed_commits(tree, "work", "main") == 1
    assert git.changed_files(tree, "main") == ["calc.py", "notes.txt"]
    run_git(tree, "push", "-q", "origin", "work")
    git.fetch(clone, "work")
    assert git.unpushed_commits(tree, "work", "main") == 0


def test_remove_a_clean_worktree_and_its_branch(clone: Path, tmp_path: Path) -> None:
    tree = tmp_path / "wt"
    git.worktree_add(clone, tree, "work", "origin/main")
    git.worktree_remove(clone, tree)
    git.branch_delete(clone, "work")
    assert not tree.exists()
    assert not git.branch_exists(clone, "work")


def test_a_dirty_worktree_is_not_removed(clone: Path, tmp_path: Path) -> None:
    tree = tmp_path / "wt"
    git.worktree_add(clone, tree, "work", "origin/main")
    (tree / "calc.py").write_text("changed")
    with pytest.raises(git.GitError):
        git.worktree_remove(clone, tree)
    assert tree.exists()


def test_behind_the_base(clone: Path, tmp_path: Path) -> None:
    tree = tmp_path / "wt"
    git.worktree_add(clone, tree, "work", "origin/main")
    commit_file(clone, "more.py", "x = 1\n", "more")
    run_git(clone, "push", "-q", "origin", "main")
    git.fetch(clone, "main")
    assert git.commits_behind(tree, "main") == 1


def test_paths_and_grep_on_a_ref(clone: Path) -> None:
    assert git.path_exists_at(clone, "origin/main", "calc.py")
    assert not git.path_exists_at(clone, "origin/main", "nope.py")
    assert git.grep_files(clone, "origin/main", ["subtract"]) == ["docs/adr/0001-calc.md"]
    assert git.grep_files(clone, "origin/main", ["zzzz-absent"]) == []
    assert git.grep_files(clone, "origin/main", []) == []
