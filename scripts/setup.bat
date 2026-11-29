@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0.."
py -3.12 -c "import sys; assert sys.version_info[:2] == (3,12)" >nul 2>&1
if errorlevel 1 goto fallback
py -3.12 -m venv .venv
if errorlevel 1 goto failed
goto install
:fallback
python -c "import sys; assert sys.version_info[:2] == (3,12)" >nul 2>&1
if errorlevel 1 goto missing
python -m venv .venv
if errorlevel 1 goto failed
:install
.venv\Scripts\python.exe -m pip install --upgrade pip
if errorlevel 1 goto failed
.venv\Scripts\python.exe -m pip install -e ".[dev]"
if errorlevel 1 goto failed
.venv\Scripts\python.exe scripts\doctor.py
if errorlevel 1 goto failed
echo 安装完成。双击 scripts\start.bat 启动。
pause
exit /b 0
:missing
echo 请先安装 64 位 Python 3.12，详见 docs\WINDOWS.md。
pause
exit /b 1
:failed
echo 安装失败，请保留上方错误信息，参考 docs\WINDOWS.md。
pause
exit /b 1
