#!/usr/bin/env bash
# Copies the Trenchvis tools from this checkout into ~/.hermes on the Hermes laptop.
# Run it on the laptop after `git pull`. It copies files only: it does not create, edit or
# run any cron job, and it does not touch ~/.hermes/.env or any state.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
bin="$HOME/.hermes/bin"; scripts="$HOME/.hermes/scripts"; skills="$HOME/.hermes/skills/productivity"
[ -d "$HOME/.hermes" ] || { echo "install: $HOME/.hermes not found; this is meant for the Hermes laptop" >&2; exit 1; }
mkdir -p "$bin" "$scripts" "$skills"
stamp="$(date +%Y%m%d-%H%M%S)"
copy() {  # copy <source> <destination>, keeping a dated backup of a file that differs
  if [ -f "$2" ] && ! cmp -s "$1" "$2"; then cp "$2" "$2.bak-$stamp"; fi
  cp "$1" "$2"; echo "installed $2"
}
for f in mail_gate.py deadline_desk.py morning_brief.py projects.py; do copy "$here/$f" "$bin/$f"; done
for f in mail-gate-scan.sh deadline-desk-scan.sh morning-brief-facts.sh projects-check.sh; do copy "$here/$f" "$scripts/$f"; chmod +x "$scripts/$f"; done
for s in mail-gate deadline-desk projects; do mkdir -p "$skills/$s"; copy "$here/skill-$s/SKILL.md" "$skills/$s/SKILL.md"; done
echo "Done. Job prompts are stored inside the cron jobs; update those with: hermes cron edit <job id>"
