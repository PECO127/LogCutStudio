@echo off
chcp 65001 >nul
title LogCut Studio - 灰片快剪工作台 (绿色便携版)

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"

REM 强制所有 AI 模型、缓存和临时文件留在当前目录，绝不写入 C 盘
set "PYTHONNOUSERSITE=1"
set "PYTHONPATH=%ROOT%\backend"
set "HF_HOME=%ROOT%\models\hf"
set "HUGGINGFACE_HUB_CACHE=%ROOT%\models\hf\hub"
set "TORCH_HOME=%ROOT%\models\torch"
set "XDG_CACHE_HOME=%ROOT%\cache\xdg"
set "TMP=%ROOT%\cache\tmp"
set "TEMP=%ROOT%\cache\tmp"
set "PIP_CACHE_DIR=%ROOT%\cache\pip"
set "UV_CACHE_DIR=%ROOT%\cache\uv"
set "HF_HUB_DISABLE_SYMLINKS_WARNING=1"
set "HF_HUB_DISABLE_XET=1"

REM 自动优先使用内置绿色免安装 Python，其次回退到 .venv
set "PY_EXE=%ROOT%\runtime\python\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=%ROOT%\.venv\Scripts\python.exe"
if not exist "%PY_EXE%" (
    echo [错误] 未找到 Python 运行环境。如果你是从 GitHub 克隆源码，请先运行 install_from_source.bat。
    pause
    exit /b 1
)

echo ========================================================
echo   LogCut Studio · 灰片快剪工作台 (Premiere Pro 专属)
echo   运行目录: %ROOT%
echo   绿色便携模式：所有模型与缓存均锁定在本目录，不写 C 盘
echo ========================================================
echo.

REM 如果 8765 端口已在运行，直接打开浏览器
powershell -NoProfile -Command "if (Test-NetConnection 127.0.0.1 -Port 8765 -InformationLevel Quiet) { exit 0 } else { exit 1 }"
if %errorlevel%==0 (
    echo 检测到 LogCut Studio 已在后台运行，正在打开工作台页面...
    start "" "http://127.0.0.1:8765"
    exit /b 0
)

echo 正在启动本地服务 (http://127.0.0.1:8765) ...
echo 启动完成后将自动打开浏览器，请保持此黑色窗口开启（关闭窗口即退出服务）。
echo.

start "" /b powershell -NoProfile -Command "Start-Sleep -Seconds 2; Start-Process 'http://127.0.0.1:8765'"

"%PY_EXE%" -s -m uvicorn app.main:app --host 127.0.0.1 --port 8765
pause
