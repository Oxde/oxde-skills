#!/usr/bin/env bash
# Hermes monitor script for the deadline-desk job. Stable output when nothing changed, so no model runs.
set -euo pipefail
exec "$HOME/.hermes/hermes-agent/venv/bin/python" "$HOME/.hermes/bin/deadline_desk.py" scan
