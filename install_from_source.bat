@echo off
chcp 65001 >nul
title LogCut Studio - 从源码一键安装环境

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"

set "PIP_CACHE_DIR=%ROOT%\cache\pip"
set "UV_CACHE_DIR=%ROOT%\cache\uv"
set "npm_config_cache=%ROOT%\cache\npm"
set "TMP=%ROOT%\cache\tmp"
set "TEMP=%ROOT%\cache\tmp"

mkdir "%ROOT%\bin" "%ROOT%\cache\pip" "%ROOT%\cache\npm" "%ROOT%\cache\tmp" "%ROOT%\models\hf\hub" "%ROOT%\models\whisper" 2>nul

echo [1/4] 创建本目录 Python 虚拟环境 (.venv)...
python -m venv "%ROOT%\.venv"
if %errorlevel% neq 0 (
    echo 请先安装 Python 3.11 或 3.12 并加入 PATH。
    pause
    exit /b 1
)

echo [2/4] 安装 PyTorch (CUDA 12.8，支持 RTX 5060/5080 及 30/40 系) 与依赖...
"%ROOT%\.venv\Scripts\pip.exe" install torch torchvision --index-url https://download.pytorch.org/whl/cu128
"%ROOT%\.venv\Scripts\pip.exe" install -r "%ROOT%\requirements.txt"

echo [3/4] 下载便携版 FFmpeg (BtbN win64-gpl, 含 NVENC/NVDEC)...
if not exist "%ROOT%\bin\ffmpeg.exe" (
    powershell -NoProfile -Command "$zip='%ROOT%\cache\tmp\ffmpeg.zip'; curl.exe -L --fail -o $zip 'https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip'; Expand-Archive -Path $zip -DestinationPath '%ROOT%\cache\tmp\ff' -Force; $src=(Get-ChildItem '%ROOT%\cache\tmp\ff' -Recurse -Filter ffmpeg.exe | Select -First 1).DirectoryName; Copy-Item \"$src\ffmpeg.exe\" '%ROOT%\bin\ffmpeg.exe' -Force; Copy-Item \"$src\ffprobe.exe\" '%ROOT%\bin\ffprobe.exe' -Force; Remove-Item '%ROOT%\cache\tmp\ff' -Recurse -Force; Remove-Item $zip -Force"
)

echo [4/5] 下载便携版 llama.cpp CUDA 与本地多模态模型 Qwen3-VL-4B (约 3GB，RTX 5060/5080 通用)...
mkdir "%ROOT%\bin\llama" "%ROOT%\models\vlm" 2>nul
if not exist "%ROOT%\bin\llama\llama-server.exe" (
    powershell -NoProfile -Command "$tag='b13030'; $base='https://github.com/ggml-org/llama.cpp/releases/download/'+$tag; $z1='%ROOT%\cache\tmp\llama1.zip'; $z2='%ROOT%\cache\tmp\llama2.zip'; curl.exe -L --fail -o $z1 \"$base/llama-$tag-bin-win-cuda-12.4-x64.zip\"; curl.exe -L --fail -o $z2 \"$base/cudart-llama-bin-win-cuda-12.4-x64.zip\"; Expand-Archive $z1 '%ROOT%\bin\llama' -Force; Expand-Archive $z2 '%ROOT%\bin\llama' -Force; Remove-Item $z1,$z2 -Force"
)
if not exist "%ROOT%\models\vlm\Qwen3VL-4B-Instruct-Q4_K_M.gguf" (
    powershell -NoProfile -Command "$ms='https://modelscope.cn/models/Qwen/Qwen3-VL-4B-Instruct-GGUF/resolve/master'; curl.exe -L -C - --fail -o '%ROOT%\models\vlm\mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf' \"$ms/mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf\"; curl.exe -L -C - --fail -o '%ROOT%\models\vlm\Qwen3VL-4B-Instruct-Q4_K_M.gguf' \"$ms/Qwen3VL-4B-Instruct-Q4_K_M.gguf\""
)

echo [5/5] 编译可选网页端界面 (需要 Node.js 20+)...
pushd "%ROOT%\frontend"
call npm install --no-audit --no-fund
call npm run build
popd

echo.
echo 安装完成！
echo 1) 推荐用法：将 skills\premiere-footage-pipeline 文件夹复制到 C:\Users\你的用户名\.gemini\config\skills\，直接在对话里发素材目录即可。
echo 2) 如需网页看片台，双击 启动_LogCutStudio.bat。
pause
