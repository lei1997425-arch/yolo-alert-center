#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ -f data/server.pid ]] && kill -0 "$(cat data/server.pid)" 2>/dev/null; then
  kill "$(cat data/server.pid)"
  echo "YOLO Alert Center stopped."
else
  echo "YOLO Alert Center is not running."
fi
