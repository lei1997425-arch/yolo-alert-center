#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ ! -x .venv/bin/python ]]; then
  ./install.sh
fi
export PYTORCH_ENABLE_MPS_FALLBACK=1
exec .venv/bin/python app.py
