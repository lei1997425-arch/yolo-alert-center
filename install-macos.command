#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
echo "YOLO Alert Center / YOLO 告警中心"
echo "Installing Python environment and dependencies..."
chmod +x install.sh start.sh start-macos.command stop-macos.command
./install.sh
./start-macos.command
