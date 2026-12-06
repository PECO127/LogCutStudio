@echo off
chcp 65001 >nul
title LogCut CLI - 一键部署两级剪辑工具链 (无需 PyTorch / Node.js)

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"

set "PIP_CACHE_DIR=%ROOT%\cache\pip"
set "UV_CACHE_DIR=%ROOT%\cache\uv"
set "HF_HOME=%ROOT%\models\hf"
set "TMP=%ROOT%\cache\tmp"
set "TEMP=%ROOT%\cache\tmp"
set "HF_HUB_DISABLE_SYMLINKS_WARNING=1"
set "HF_HUB_DISABLE_XET=1"

mkdir "%ROOT%\bin\llama" "%ROOT%\cache\pip" "%ROOT%\cache\tmp" "%ROOT%\models\vlm" "%ROOT%\models\whisper" 2>nul

echo [1/4] 创建本地轻量 Python 虚拟环境 (.venv, 不含 PyTorch)...
python -m venv "%ROOT%\.venv"
if %errorlevel% neq 0 (
    echo [错误] 未检测到 Python 3.11/3.12，请先安装 Python 或让 AI 助手用 uv 创建环境。
    pause
    exit /b 1
)

echo [2/4] 安装轻量依赖 (OpenCV + Faster-Whisper + CUDA/cuDNN 运行库)...
"%ROOT%\.venv\Scripts\pip.exe" install -r "%ROOT%\requirements.txt"

echo [3/4] 下载便携版 FFmpeg (NVENC/NVDEC) 与 llama.cpp CUDA 推理引擎...
if not exist "%ROOT%\bin\ffmpeg.exe" (
    powershell -NoProfile -Command "$zip='%ROOT%\cache\tmp\ffmpeg.zip'; curl.exe -L --fail -o $zip 'https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip'; Expand-Archive -Path $zip -DestinationPath '%ROOT%\cache\tmp\ff' -Force; $src=(Get-ChildItem '%ROOT%\cache\tmp\ff' -Recurse -Filter ffmpeg.exe | Select -First 1).DirectoryName; Copy-Item \"$src\ffmpeg.exe\" '%ROOT%\bin\ffmpeg.exe' -Force; Copy-Item \"$src\ffprobe.exe\" '%ROOT%\bin\ffprobe.exe' -Force; Remove-Item '%ROOT%\cache\tmp\ff' -Recurse -Force; Remove-Item $zip -Force"
)
if not exist "%ROOT%\bin\llama\llama-server.exe" (
    powershell -NoProfile -Command "$tag='b13030'; $base='https://github.com/ggml-org/llama.cpp/releases/download/'+$tag; $z1='%ROOT%\cache\tmp\llama1.zip'; $z2='%ROOT%\cache\tmp\llama2.zip'; curl.exe -L --fail -o $z1 \"$base/llama-$tag-bin-win-cuda-12.4-x64.zip\"; curl.exe -L --fail -o $z2 \"$base/cudart-llama-bin-win-cuda-12.4-x64.zip\"; Expand-Archive $z1 '%ROOT%\bin\llama' -Force; Expand-Archive $z2 '%ROOT%\bin\llama' -Force; Remove-Item $z1,$z2 -Force"
)

echo [4/4] 从 ModelScope 高速下载本地多模态模型 Qwen3-VL-4B (约 2.8GB, 5060/5080 通用)...
if not exist "%ROOT%\models\vlm\Qwen3VL-4B-Instruct-Q4_K_M.gguf" (
    powershell -NoProfile -Command "$ms='https://modelscope.cn/models/Qwen/Qwen3-VL-4B-Instruct-GGUF/resolve/master'; curl.exe -L -C - --fail -o '%ROOT%\models\vlm\mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf' \"$ms/mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf\"; curl.exe -L -C - --fail -o '%ROOT%\models\vlm\Qwen3VL-4B-Instruct-Q4_K_M.gguf' \"$ms/Qwen3VL-4B-Instruct-Q4_K_M.gguf\""
)

echo.
echo ========================================================
echo   部署完成！
echo   最后一步：将本目录下 skills\premiere-footage-pipeline 文件夹
echo   复制到 C:\Users\你的用户名\.gemini\config\skills\
echo   以后直接在对话里发素材文件夹路径和剪辑要求即可使用。
echo ========================================================
pause
