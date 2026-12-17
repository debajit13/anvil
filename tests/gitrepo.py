from __future__ import annotations

import subprocess
from pathlib import Path

IDENTITY = ["-c", "user.name=Anvil Test", "-c", "user.email=test@example.invalid",
            "-c", "commit.gpgsign=false", "-c", "init.defaultBranch=main"]


def git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", *IDENTITY, "-C", str(cwd), *args], check=True,
                          capture_output=True, text=True)
    return done.stdout


def commit_file(repo: Path, name: str, text: str, message: str) -> None:
    target = repo / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", message)


def make_clone(root: Path) -> Path:
    origin = root / "origin.git"
    seed = root / "seed"
    clone = root / "clone"
    subprocess.run(["git", *IDENTITY, "init", "-q", "--bare", str(origin)], check=True)
    subprocess.run(["git", *IDENTITY, "init", "-q", str(seed)], check=True)
    commit_file(seed, "calc.py", "def add(a, b):\n    return a + b\n", "calc")
    commit_file(seed, "docs/adr/0001-calc.md", "# Calc module\nAdd and subtract.\n", "adr")
    git(seed, "remote", "add", "origin", str(origin))
    git(seed, "push", "-q", "origin", "main")
    subprocess.run(["git", *IDENTITY, "clone", "-q", str(origin), str(clone)], check=True)
    for key, value in (("user.name", "Anvil Test"), ("user.email", "test@example.invalid"),
                       ("commit.gpgsign", "false")):
        git(clone, "config", key, value)
    return clone
