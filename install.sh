#!/bin/sh
set -eu

dry_run=0
assume_yes=0
start_service=1
for argument in "$@"; do
  case "$argument" in
    --dry-run) dry_run=1 ;;
    --yes|-y) assume_yes=1 ;;
    --no-service) start_service=0 ;;
    -h|--help)
      cat <<'USAGE'
usage: ./install.sh [--dry-run] [--yes] [--no-service]

Installs Anvil from this checkout:
  1. checks uv, git, tmux, gh, claude and npm are on PATH
  2. builds a release in $ANVIL_HOME/app/releases/<commit> and points app/current at it
  3. links anvil and anvild into ~/.local/bin
  4. writes a starter config at ~/.config/anvil/config.toml if there is none
  5. migrates the database
  6. installs the anvild service (launchd or systemd) and starts it
  7. runs anvil doctor

Running it again is safe: finished steps are skipped.
  --dry-run     print what would be done, change nothing
  --yes         do not ask before each change
  --no-service  skip step 6 (run anvild yourself, e.g. in tmux)
USAGE
      exit 0 ;;
    *) echo "unknown option: $argument (see --help)" >&2; exit 2 ;;
  esac
done

source_dir=$(cd "$(dirname "$0")" && pwd)
anvil_home="${ANVIL_HOME:-$HOME/.anvil}"
config_file="${ANVIL_CONFIG:-$HOME/.config/anvil/config.toml}"
bin_dir="${ANVIL_BIN_DIR:-$HOME/.local/bin}"
releases="$anvil_home/app/releases"
current="$anvil_home/app/current"

say() { printf '%s\n' "$*"; }
step() { printf '\n== %s\n' "$*"; }

confirm() {
  if [ "$assume_yes" -eq 1 ] || [ "$dry_run" -eq 1 ]; then
    return 0
  fi
  printf '%s [y/N] ' "$1"
  read -r answer
  case "$answer" in y|Y|yes) return 0 ;; *) say "skipped"; return 1 ;; esac
}

run() {
  if [ "$dry_run" -eq 1 ]; then
    say "  would run: $*"
  else
    say "  running: $*"
    "$@"
  fi
}

step "1. tools"
missing=0
for tool in uv git tmux gh claude npm; do
  if command -v "$tool" >/dev/null 2>&1; then
    say "  ok      $tool ($(command -v "$tool"))"
  else
    say "  missing $tool"
    missing=1
  fi
done
if [ "$missing" -eq 1 ]; then
  say "  install the missing tools (macOS: brew install uv tmux gh node; brew install --cask claude-code) and run this again"
  exit 1
fi

step "2. release"
commit=$(git -C "$source_dir" rev-parse HEAD)
short=$(printf '%s' "$commit" | cut -c1-12)
if [ -n "$(git -C "$source_dir" status --porcelain --untracked-files=no)" ]; then
  say "  note: uncommitted changes in $source_dir are not part of the release ($short is)"
fi
release="$releases/$commit"
if [ -x "$release/.venv/bin/anvild" ]; then
  say "  release $short is already built"
elif confirm "build release $short in $release?"; then
  run mkdir -p "$releases"
  if [ -d "$release" ]; then
    run rm -rf "$release"
  fi
  run git clone --quiet --no-checkout "$source_dir" "$release"
  run git -C "$release" checkout --quiet --detach "$commit"
  if [ "$dry_run" -eq 1 ]; then
    say "  would run: uv sync --frozen (in the release)"
    say "  would run: npm ci && npm run build (in the release's ui)"
  else
    (cd "$release" && uv sync --frozen --quiet)
    (cd "$release/ui" && npm ci --silent && npm run build --silent)
  fi
fi
if [ "$(readlink "$current" 2>/dev/null || true)" = "$release" ]; then
  say "  app/current already points at $short"
else
  run mkdir -p "$anvil_home/app"
  run ln -sfn "$release" "$current"
fi

step "3. commands"
run mkdir -p "$bin_dir"
for command in anvil anvild; do
  target="$current/.venv/bin/$command"
  if [ "$(readlink "$bin_dir/$command" 2>/dev/null || true)" = "$target" ]; then
    say "  $bin_dir/$command already links to the current release"
  else
    run ln -sfn "$target" "$bin_dir/$command"
  fi
done
case ":$PATH:" in
  *":$bin_dir:"*) ;;
  *) say "  add $bin_dir to PATH in your shell profile" ;;
esac

step "4. config"
if [ -f "$config_file" ]; then
  say "  $config_file exists; left as it is"
elif confirm "write a starter config at $config_file?"; then
  run mkdir -p "$(dirname "$config_file")"
  if [ "$dry_run" -eq 1 ]; then
    say "  would write the starter config"
  else
    cp "$source_dir/scripts/starter-config.toml" "$config_file"
    say "  wrote $config_file; add your repositories under [repos.<name>]"
  fi
fi

anvil_bin="$current/.venv/bin/anvil"
step "5. database"
if [ "$dry_run" -eq 1 ]; then
  say "  would run: anvil db migrate"
else
  ANVIL_HOME="$anvil_home" "$anvil_bin" db migrate
fi

step "6. service"
if [ "$start_service" -eq 0 ]; then
  say "  skipped (--no-service)"
elif confirm "install and start the anvild service?"; then
  if [ "$dry_run" -eq 1 ]; then
    say "  would run: anvil daemon install --start"
  else
    ANVIL_HOME="$anvil_home" "$anvil_bin" daemon install --start
  fi
fi

step "7. doctor"
if [ "$dry_run" -eq 1 ]; then
  say "  would run: anvil doctor"
else
  ANVIL_HOME="$anvil_home" "$anvil_bin" doctor || true
fi
say ""
say "done. Next: anvil coord start, then tell the coordinator a ticket."
