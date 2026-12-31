@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist "%~dp0.venv\Scripts\pythonw.exe" (
  start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0main.py"
  exit /b 0
)
if defined VIRTUAL_ENV if exist "%VIRTUAL_ENV%\Scripts\pythonw.exe" (
  start "" "%VIRTUAL_ENV%\Scripts\pythonw.exe" "%~dp0main.py"
  exit /b 0
)
where pythonw >nul 2>nul
if errorlevel 1 (
  echo [RamC] 未找到 Python 环境，无法从源码启动。
  echo 请先在项目目录运行: tools\setup_dev_env.ps1
  pause
  exit /b 1
)
start "" pythonw "%~dp0main.py"
exit /b 0
