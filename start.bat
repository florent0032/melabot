@echo off
REM ─────────────────────────────────────────────
REM  Mela 一键启动脚本 (Windows)
REM  用法: start.bat          (默认开发模式)
REM        start.bat --prod    (生产模式，不安装依赖)
REM ─────────────────────────────────────────────
setlocal enabledelayedexpansion

set "ROOT=%~dp0"
set "MODE=%1"
if "%MODE%"=="" set "MODE=dev"

REM ── 1. 激活虚拟环境 ─────────────────────────
if exist "%ROOT%venv\Scripts\activate.bat" (
    echo 🐍 检测到虚拟环境，正在激活…
    call "%ROOT%venv\Scripts\activate.bat"
    set "PY=python"
) else (
    echo ⚠️  未检测到虚拟环境，使用系统 Python
    echo    提示: 运行 python -m venv venv 创建虚拟环境
    set "PY=python"
)

REM ── 2. 安装依赖（仅 dev 模式）──────────────────
if not "%MODE%"=="--prod" (
    echo.
    echo 📦 安装后端依赖…
    %PY% -m pip install -q -r "%ROOT%requirements.txt"

    echo 📦 安装前端依赖…
    cd /d "%ROOT%dashboard\flagent"
    call npm install --silent
    cd /d "%ROOT%"
)

REM ── 3. 启动后端 ────────────────────────────────
echo.
echo   __  __      _         __  __       _
echo  ^|  \/  ^| ___^| ^|_ __ _ ^|  \/  ^| ___ ^| ^|_ ^
echo  ^| ^|\/^| ^|/ _ \ __/ _` ^|^| ^|\/^| ^|/ _ \^| __^|
echo  ^| ^|  ^| ^|  __/ ^|^| (_^| ^|^| ^|  ^| ^| (_) ^| ^|_ ^
echo  ^|_^|  ^|_^|\___^|\__\__,_^|^|_^|  ^|_^|\___/ \__^|
echo.
echo 🚀 启动后端 (http://localhost:8000) …
start "Mela Backend" %PY% -m uvicorn flagent.server.app:app --host 0.0.0.0 --port 8000

REM ── 4. 启动前端 ────────────────────────────────
echo 🚀 启动前端 (http://localhost:3000) …
cd /d "%ROOT%dashboard\flagent"
start "Mela Frontend" npm run dev
cd /d "%ROOT%"

REM ── 5. 提示 ────────────────────────────────────
echo.
echo ═════════════════════════════════════════════
echo   🍈 Mela 已启动！
echo   后端  → http://localhost:8000
echo   前端  → http://localhost:3000
echo   关闭此窗口不会停止服务，请手动关闭弹出的终端窗口
echo ═════════════════════════════════════════════
echo.
pause
