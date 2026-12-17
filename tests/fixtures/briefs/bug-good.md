---
profile: bug
role: root-cause
---
# [SBX-2] subtract returns the wrong sign

## Reproduction
1. On `origin/main`, run `python -c "import calc; print(calc.subtract(5, 3))"`; it prints -2.
2. If it prints 2 on `origin/main`, the bug does not reproduce: STOP and report.

## Builds on
- `calc.py`, issue #2.

## Searched
- `git grep -n subtract origin/main`.

## VERIFY FIRST
- `calc.py:4`

## Acceptance
- [ ] `calc.subtract(5, 3) == 2`, with a regression test

One open PR, under 30 files. You never merge.
