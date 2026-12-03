#!/usr/bin/env bash
# Hermes script for the morning-brief job: prints the fact sheet that is injected into the prompt.
set -euo pipefail
exec "$HOME/.hermes/hermes-agent/venv/bin/python" "$HOME/.hermes/bin/morning_brief.py" --mark
