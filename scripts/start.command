#!/bin/zsh
cd "$(dirname "$0")/.." || exit 1
exec .venv/bin/python -m streamlit run app/main.py
