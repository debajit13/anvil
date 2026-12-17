# Pull requests and merging

- Workers never merge, and neither do you: never run `gh pr merge`. A hook refuses it in workers.
- A worker opens a pull request only when its spawn had `--pr-authorized`. Otherwise it pushes a
  branch and stops; tell the owner the branch name.
- Watching pull requests, driving review comments and merging under policy are not running yet.
  Until they are, the owner merges by hand; after a merge, `anvil reap <label>` clears the worker.
