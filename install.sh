#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PYTHON_BIN="${PYTHON_BIN:-python3.12}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1; then
    echo "正在通过 Homebrew 安装 Python 3.12……"
    brew install python@3.12
    PYTHON_BIN="$(brew --prefix python@3.12)/bin/python3.12"
  else
    echo "未找到 Python 3.12 和 Homebrew。请先从 https://brew.sh 安装 Homebrew。"
    exit 1
  fi
fi
"$PYTHON_BIN" -m venv .venv
export PIP_USER=false
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/python -m pip install torch torchvision torchaudio
./.venv/bin/python -m pip install -r requirements.txt
echo "安装完成，请运行 ./start.sh"
