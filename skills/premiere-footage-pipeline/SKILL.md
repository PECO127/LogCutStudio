---
name: premiere-footage-pipeline
description: >-
  Two-stage local GPU + agent visual workflow for organizing, logging, screening,
  rough-cutting, and proxying large (100GB-1TB+) raw/Log video shoots for Adobe Premiere Pro.
  Use when the user asks to process, screen, log, transcribe, cut silence, build a rough-cut
  Premiere Pro XML timeline, or generate NVENC proxies for a folder of camera footage.
---

# Premiere Pro 大素材两级剪辑流水线（本地 VLM 台账 + 候选拼图精看 + PR XML）

用于高效处理几百 G 相机原始素材（灰片 / Log / 常规素材均适用）并无缝交付 Adobe Premiere Pro 工程与粗剪时间线。

## 核心原则

1. **绝不往 C 盘写大文件**：工作目录（`--out`）、代理目录、临时文件必须放在素材所在盘或 D/E 盘（如 `E:\惊喜\LogCutStudio\data\work\<项目名>`）。
2. **默认不挂 LUT**：用户可以直接看懂原灰片，除非用户明确要求，否则不要对看片图或代理套用还原 LUT（仅在本地物理质检和本地 VLM 读图时在内存做轻量对比度拉伸）。
3. **两级看片（省额度 + 真正看懂素材）**：
   - **第一级（本地显卡离线跑，零额度）**：扫描元数据/Sony XML + 物理质检 + 本地 `Qwen3-VL-4B` 生成中文镜头台账 `shot_log.md` + `Faster-Whisper` 生成逐字稿 `transcripts.md`。
   - **第二级（Agent 亲眼确认候选）**：先读 `summary.md`、`shot_log.md`、`transcripts.md` 缩出 10–30 条候选，再用 `contact-sheet` 生成 1–3 张带时间戳拼图并用 `read_file` 亲眼核对构图、表情、运镜与精确入出点，最后编译多轨 Premiere Pro XML。

## 本地工具定位

优先定位便携版工具目录（常见位置 `E:\惊喜\LogCutStudio`，跨机时检查 D/E/F 盘根目录或用户指定路径）：
- Python 运行时：`<TOOL_ROOT>\runtime\python\python.exe`（回退 `<TOOL_ROOT>\.venv\Scripts\python.exe`）
- 主 CLI 脚本：`<TOOL_ROOT>\cli\pr_pipe.py`
- 便携 FFmpeg：`<TOOL_ROOT>\bin\ffmpeg.exe`
- 本地 VLM 引擎：`<TOOL_ROOT>\bin\llama\llama-server.exe` + `<TOOL_ROOT>\models\vlm\Qwen3VL-4B-Instruct-Q4_K_M.gguf`

执行任何命令前，在 PowerShell 中设定隔离变量避免污染 C 盘：
```powershell
$ROOT = 'E:\惊喜\LogCutStudio'
$PY   = "$ROOT\runtime\python\python.exe"
$CLI  = "$ROOT\cli\pr_pipe.py"
$env:PYTHONNOUSERSITE = "1"
$env:HF_HOME = "$ROOT\models\hf"
$env:TMP = "$ROOT\cache\tmp"; $env:TEMP = "$ROOT\cache\tmp"
```

---

## 标准执行步骤

### Step 1：扫描与物理质检（几百 G 建档）
```powershell
& $PY -s $CLI scan "<素材目录1>" ["<素材目录2>"] --out "<工作目录>" --workers 4
```
- 自动跳过代理/缓存目录，解析 Sony `M01.XML`（`CaptureGammaEquation`、`LensModel`、`OK/NG` 标记）、帧率、时间码、10-bit 与音频声道数。
- 生成 `<工作目录>\manifest.json` 和 `<工作目录>\summary.md`（标出 `A/B/C/REJECT`、清晰度/稳定性评分与可用区间）。

### Step 2：多模态大模型批量写中文镜头台账（两种后端按需选）
```powershell
# 方案 A（非保密素材 + 本机运行了 DeepSeek Harness wb-proxy 时优先推荐：0 显存占用，3 并发 × 6 条/批，约 3-4 条/秒）
# 注意：2x2 拼图保持 --detail auto（不要用 low，否则单格被压到 256px 细节变糊）
& $PY -s $CLI log-shots "<工作目录>" --skip-reject --backend api --api-base "http://127.0.0.1:8788/v1" --api-key "$env:LOGCUT_API_KEY" --model "deepseek-v4.1-flash" --batch-size 6 --concurrency 3 --detail auto

# 方案 B（保密商业素材 / 离线 / 无 wb-proxy 时：本地 Qwen3-VL-4B, ~3.4GB 显存，5060/5080 通用，跑完自动释放显存）
& $PY -s $CLI log-shots "<工作目录>" --skip-reject --backend local
```
- `127.0.0.1` 自动绕过系统代理；支持 429 自动重试、批量缺项单条回退以及断点续跑。完成后读取 `<工作目录>\shot_log.md`。

### Step 3：口播/采访语音转文字（可选，有对白时必跑）
```powershell
& $PY -s $CLI transcribe "<工作目录>" --model small --language zh
```
- 自动针对 <=8GB 显存显卡启用省显存策略，跑完自动释放 CUDA 显存。
- 完成后读取 `<工作目录>\transcripts.md`，结合用户创作要求直接做语义筛选（去掉口癖、重复 NG 和跑题句）。

### Step 4：抽取候选拼图，Agent 亲自看片确认细节
从 `summary.md` + `shot_log.md` + `transcripts.md` 锁定候选后：
```powershell
# 批量看 10-30 条候选概览（默认直接显示原始灰片；如需提亮辅助辨认加 --auto-contrast）
& $PY -s $CLI contact-sheet "<工作目录>" --clips c0001,c0003,c0005 --per-clip-frames 4 --cols 4 --rows 4

# 对需要精确卡点/看微表情的单条关键素材，按 1fps 细看某时间段
& $PY -s $CLI contact-sheet "<工作目录>" --detail-clip c0003 --start 2.0 --end 10.0 --fps 1.0
```
- 用 `read_file` 打开生成的拼图 JPEG，亲自核对每条候选的构图、视线、动作起止与时间戳。

### Step 5：生成多轨 Premiere Pro 粗剪 XML（+ 同步 SRT）
在 `<工作目录>\cut_plan.json` 写下精确剪辑方案：
```json
{
  "sequence_name": "项目名_粗剪_v1",
  "fps": 25.0,
  "tracks": {
    "V1": [
      {"clip": "c0001", "in": 0.5, "out": 4.2, "label": "开场建立", "subtitle": ""}
    ],
    "V2": [
      {"clip": "c0003", "in": 2.8, "out": 5.5, "timeline_at": 2.0, "label": "B-roll覆盖"}
    ],
    "V3_disabled": [
      {"clip": "c0002", "in": 0.0, "out": 4.0, "label": "备选Take2"}
    ]
  },
  "bins": {
    "01_已入线": ["c0001", "c0003"],
    "02_备选": ["c0002"],
    "99_废片": ["c0004"]
  }
}
```
编译为 Premiere Pro FCP7 XMEML v5：
```powershell
& $PY -s $CLI build-xml "<工作目录>" --plan "<工作目录>\cut_plan.json" --out "<工作目录>\粗剪_v1.xml"
```
- 输出可直接拖入 Premiere Pro 2026 项目面板：原片无损链接、音画双向绑定、精确 NTSC/PAL 帧率、`V3` 默认禁用（PR 里 `Shift+E` 随时救回）。

### Step 6：按需生成 NVENC 干净代理（不套 LUT）
```powershell
& $PY -s $CLI proxy "<工作目录>" --only-usable --height 720 --preset nvenc_h264_fast
```
- 强制短 GOP 无 B 帧（`GOP=12`）保证 PR 倒放与拖动顺滑；超过 2 声道（如 Sony FX3/FX6 4 声道）自动输出 `.mov` PCM 确保 PR 附加代理不报声道不匹配。
- 配套批量挂载脚本位于 `<TOOL_ROOT>\premiere_scripts\01_BatchAttachProxies.jsx`。

## 必须规避的 Windows/PR 工程坑（已在 `pr_pipe.py` 中处理）
- **不要用 `cv2.imwrite` 写中文路径**（Windows OpenCV 会静默失败）——统一用 `cv2.imencode` + `Path.write_bytes`。
- **不要直接传文件路径给 `faster-whisper`**（PyAV 19 移除 `metadata_errors` 参数会报错）——通过 FFmpeg 管道解码 16kHz float32 NumPy 数组传入。
- **PR XML `<link>` 的 `<clipindex>` 必须按各轨道独立计数**，否则多轨时间线音画会失联。
