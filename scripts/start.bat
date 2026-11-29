@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0.."
if not exist .venv\Scripts\python.exe (
  echo 请先运行 scripts\setup.bat 安装环境。
  pause
  exit /b 1
)
.venv\Scripts\python.exe -m streamlit run app\main.py --server.address 127.0.0.1 --server.port 8501
if errorlevel 1 pause
