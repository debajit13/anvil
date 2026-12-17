#!/bin/sh
set -eu

repo="${1:?usage: make-sandbox.sh <owner/repo> [dir]}"
root="${2:-$HOME/.anvil-sandbox}"
name="${repo#*/}"
checkout="$root/$name"

mkdir -p "$root"

if gh repo view "$repo" --json name >/dev/null 2>&1; then
  echo "github: $repo exists"
else
  gh repo create "$repo" --private --add-readme \
    --description "Scratch repository for testing Anvil workers" >/dev/null
  echo "github: created $repo (private)"
fi

if [ -d "$checkout/.git" ]; then
  git -C "$checkout" fetch -q origin
  echo "checkout: $checkout exists, fetched"
else
  gh repo clone "$repo" "$checkout" -- -q
  echo "checkout: cloned into $checkout"
fi

bare="$root/$name-local.git"
if [ -d "$bare" ]; then
  echo "bare: $bare exists"
else
  git clone -q --bare "$checkout" "$bare"
  echo "bare: created $bare"
fi
