#!/usr/bin/env bash
# Hermes monitor script for a projects-check job. Stable output when Taskclaw and the vault agree, so no model runs.
set -euo pipefail
exec "$HOME/.hermes/hermes-agent/venv/bin/python" "$HOME/.hermes/bin/projects.py" check
