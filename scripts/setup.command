#!/bin/zsh
set -e
cd "$(dirname "$0")/.."
if command -v python3.12 >/dev/null 2>&1; then
  PYTHON=python3.12
else
  PYTHON=python3
fi
if ! "$PYTHON" -c 'import sys; assert sys.version_info[:2] == (3,12)' 2>/dev/null; then
  echo '请先安装 Python 3.12，再重新运行。详见 docs/MACOS.md。'
  exit 1
fi
"$PYTHON" -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python scripts/doctor.py
echo '安装完成。双击 scripts/start.command 启动；浏览器访问 http://127.0.0.1:8501。'
