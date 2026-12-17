## Reproduction
1. On `origin/$base`, reproduce the bug described above before changing anything: write a
   failing test for it, or run the command the issue gives, and see it fail.
2. If it does not reproduce on `origin/$base`, STOP: run
   `anvil set self state=blocked note="does not reproduce on origin/$base"` and report what you ran.

## VERIFY FIRST
$verify_first

## Builds on
$builds_on

## Searched
$searched

## Acceptance
$acceptance
- [ ] A regression test fails on `origin/$base` and passes with the fix
