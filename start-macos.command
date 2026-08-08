#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p data
if [[ -f data/server.pid ]] && kill -0 "$(cat data/server.pid)" 2>/dev/null; then
  echo "YOLO Alert Center is already running."
else
  export PYTORCH_ENABLE_MPS_FALLBACK=1
  nohup ./.venv/bin/python app.py >data/server.log 2>&1 &
  echo $! >data/server.pid
  echo "YOLO Alert Center started."
fi
sleep 2
open http://127.0.0.1:8878
echo "Open: http://127.0.0.1:8878"
