---
profile: feature
role: mechanical
---
# [SBX-1] Add a multiply function to calc

## Context
`calc.py` has `add` and `subtract`. Add `multiply(a, b)` next to them.

## VERIFY FIRST
- `calc.py:1` defines `add`; run `python -m pytest tests/test_calc.py` and see it pass.

## Builds on
- `calc.py` (the module this extends) and `docs/adr/0001-calc.md`.

## Searched
- `git grep -i multiply origin/main`: no existing multiply.
- Open issues mentioning calc: none besides this one.

## Acceptance
- [ ] `calc.multiply(a, b)` returns the product of two integers
- [ ] `tests/test_calc.py` has a test for `multiply`, including a negative number

## Process
Keep to one open PR, under 30 files and 1,000 lines. If the tests fail before you change
anything, STOP and report.

You do not merge: Anvil merges when the policy is met.
