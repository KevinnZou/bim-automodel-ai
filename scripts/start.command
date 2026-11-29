#!/bin/zsh
cd "$(dirname "$0")/.." || exit 1
if [[ ! -x .venv/bin/python ]]; then
  echo '请先运行 scripts/setup.command 安装环境。'; exit 1
fi
exec .venv/bin/python -m streamlit run app/main.py --server.address 127.0.0.1 --server.port 8501
