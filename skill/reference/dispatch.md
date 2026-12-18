# Dispatch: from the owner's words to a worker

"take SBX-2 in sandbox" means: ticket `SBX-2` (a GitHub issue; its prefix maps to a repository in
config `[issues.prefixes]`), worked in the configured repository `sandbox` (config `[repos]`).

Run these three steps without asking anything more, unless a step refuses:

```sh
anvil brief new SBX-2 --repo sandbox --out briefs/SBX-2.md
anvil brief check briefs/SBX-2.md
anvil spawn --task-file briefs/SBX-2.md --ticket SBX-2 --repo sandbox --new-worktree
```

- **Profile.** `brief new` picks `bug` for a bug-labelled issue and `feature` otherwise. Pass
  `--profile` when the words say otherwise: `techdebt` (a cleanup), `investigation` (find out
  why), `research` (compare options), `review` (read and report). Reading profiles take
  `--no-worktree` in `spawn` instead of `--new-worktree`.
- **Check.** Exit 0 with SPAWNABLE: spawn. Lint errors: fix the brief file (see
  `briefs.md`) and check again; never spawn with `--allow-unlinted` unless the owner said so.
  Verdict READ: read the whole brief once. If it touches a risk area (migrations, money,
  permissions, security, production, data deletion), tell the owner and wait for their word;
  otherwise spawn and say why in your reply.
- **Spawn.** It refuses with a reason and creates nothing when the ticket already has a job, an
  open PR names it, the WIP limit or the seat limit is reached. Report the reason; do not force.
  Pass `--pr-authorized` only when the owner asked for a pull request.
- **After spawning**, reply in one line (label, branch, model) and go back to the background wait.

More than one ticket ("take SBX-2 and SBX-3"): run the three steps per ticket, one after the
other, then one reply.

A plain task with no ticket ("ask a worker to look into X"): write a brief file with a title,
an `## Acceptance` list and a stop condition, check it, and
`anvil spawn <label> --task-file F --cwd <dir>` (or `--repo R --new-worktree`).
