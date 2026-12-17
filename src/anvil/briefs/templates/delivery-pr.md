## Delivery
- Make the smallest change that meets every Acceptance line, with tests for it.
- Run only the tests you touched, and make them pass.
- Commit on branch `$branch`, each message starting with `[$key]`.
- Push with `git push -u origin $branch`, then run `anvil set self state=pushed branch=$branch`.
- Keep to one open PR, under $pr_files files and $pr_lines lines. If the change grows past that,
  STOP and report.
