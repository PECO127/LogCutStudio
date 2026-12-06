@echo off
chcp 65001 >nul
title LogCut CLI - 极简安装 (<1GB，无本地模型，配合云端视觉/音频工作流)

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"

set "PIP_CACHE_DIR=%ROOT%\cache\pip"
set "TMP=%ROOT%\cache\tmp"
set "TEMP=%ROOT%\cache\tmp"

mkdir "%ROOT%\bin" "%ROOT%\cache\pip" "%ROOT%\cache\tmp" 2>nul

echo [1/3] 创建极简 Python 虚拟环境 (.venv)...
python -m venv "%ROOT%\.venv"
if %errorlevel% neq 0 (
    echo [错误] 未检测到 Python 3.11/3.12，请先安装 Python 或用 uv 创建。
    pause
    exit /b 1
)

echo [2/3] 安装极简依赖 (OpenCV + NumPy + Pytest，约 50MB)...
"%ROOT%\.venv\Scripts\pip.exe" install -r "%ROOT%\requirements.txt"

echo [3/3] 下载便携版 FFmpeg (含 NVENC/NVDEC 硬件加速，约 200MB)...
if not exist "%ROOT%\bin\ffmpeg.exe" (
    powershell -NoProfile -Command "$zip='%ROOT%\cache\tmp\ffmpeg.zip'; curl.exe -L --fail -o $zip 'https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip'; Expand-Archive -Path $zip -DestinationPath '%ROOT%\cache\tmp\ff' -Force; $src=(Get-ChildItem '%ROOT%\cache\tmp\ff' -Recurse -Filter ffmpeg.exe | Select -First 1).DirectoryName; Copy-Item \"$src\ffmpeg.exe\" '%ROOT%\bin\ffmpeg.exe' -Force; Copy-Item \"$src\ffprobe.exe\" '%ROOT%\bin\ffprobe.exe' -Force; Remove-Item '%ROOT%\cache\tmp\ff' -Recurse -Force; Remove-Item $zip -Force"
)

echo.
echo ========================================================
echo   极简部署完成！(总占用不到 1 GB，零本地大模型)
echo   将 skills\premiere-footage-pipeline 复制到：
echo   C:\Users\你的用户名\.gemini\config\skills\
echo   以后直接在对话里发素材路径和剪辑需求即可。
echo ========================================================
pause
