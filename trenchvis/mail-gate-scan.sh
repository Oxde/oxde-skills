#!/usr/bin/env bash
# Hermes monitor script for the mail-desk job. Stable output when nothing needs doing, so no model runs.
set -euo pipefail
exec "$HOME/.hermes/hermes-agent/venv/bin/python" "$HOME/.hermes/bin/mail_gate.py" scan
