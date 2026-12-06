---
name: premiere-footage-pipeline
description: >-
  Ultra-lean (<1GB, zero local AI model) multi-cam A/B sync, B-roll logging, audio-visual
  screening, silence-snapped rough-cut Premiere Pro XML, and clean NVENC proxy workflow
  for large (100GB-1TB+) raw/Log video shoots. Use when the user asks to organize, sync
  A/B cameras, screen, log, cut silence, build a multi-track Premiere Pro XML timeline,
  or generate NVENC proxies for a folder of footage.
---

# Premiere Pro 大素材多机位两级剪辑流水线（<1GB 零本地模型版）

专为 **A/B 多机位 + 同期补录 + 大量 B-roll 灰片** 设计的极简工作流：本地零 AI 模型（仅 FFmpeg + OpenCV + NumPy FFT），视觉初筛走 `DeepSeek Harness`（`deepseek-v4.1-flash`），精选判断、听同期音频、精看候选拼图与多轨粗剪 XML 由当前对话 Agent 统筹完成。

## 核心原则

1. **绝不往 C 盘写大文件**：工作目录（`--out`）、代理与临时文件全部放素材所在盘或 D/E 盘。
2. **默认不挂 LUT**：老剪辑师肉眼直接读原灰片，默认不对看片拼图或代理烧录 LUT。
3. **A/B 机位先波形对齐，再听主音轨**：严禁把同步录制的 A/B 机位当两条独立口播重复听；先用 `sync-multicam`（GCC-PHAT 毫秒级互相关）对齐成组并选主音轨。
4. **防时间戳漂移（Snap-to-Silence）**：听 1:1 原长 `.mp3` 选句后，导出 XML 必须开启 `--auto-snap-silence` 将大致秒数自动吸附到精确 25ms RMS 静音边界（防吞字）。

## 本地工具定位

定位工具目录（如 `E:\惊喜\LogCutStudio` 或公司 D/E 盘克隆目录）：
```powershell
$ROOT = 'E:\惊喜\LogCutStudio'   # 按实际所在盘调整
$PY   = if (Test-Path "$ROOT\runtime\python\python.exe") { "$ROOT\runtime\python\python.exe" } else { "$ROOT\.venv\Scripts\python.exe" }
$CLI  = "$ROOT\cli\pr_pipe.py"
$env:PYTHONNOUSERSITE = "1"
$env:TMP = "$ROOT\cache\tmp"; $env:TEMP = "$ROOT\cache\tmp"
```

---

## 标准 4 步实战流程

### Step 1：本地建档 + 物理质检 + A/B 机位波形同步（零 AI 模型）
```powershell
# 1.1 扫盘 + Sony M01.XML + 免 LUT 物理质检 + 25ms 语音段/人声频段检测
& $PY -s $CLI scan "<素材目录1>" ["<素材目录2>"] --out "<工作目录>" --workers 4

# 1.2 GCC-PHAT 波形互相关自动对齐 A/B 机位，分成三类：多机位同步组 / 单机补录同期 / 纯画面 B-roll
& $PY -s $CLI sync-multicam "<工作目录>"
```
- 完成后读取 `<工作目录>\summary.md` 和 `<工作目录>\multicam_sync.md`。

### Step 2：DeepSeek（`wb-proxy`）并行写 B-roll 中文镜头台账
```powershell
# 仅扫纯画面 B-roll（不浪费请求在静态口播上）；127.0.0.1 自动绕过系统代理
# 保持 --detail auto（勿用 low，避免 2x2 四格拼图单格被压糊）
& $PY -s $CLI log-shots "<工作目录>" --only-broll --skip-reject --backend api --api-base "http://127.0.0.1:8788/v1" --api-key "$env:LOGCUT_API_KEY" --model "deepseek-v4.1-flash" --batch-size 6 --concurrency 3 --detail auto
```
- 如需顺便确认 A/B 机位构图景别，可去掉 `--only-broll` 或直接用 Step 3 的 `contact-sheet` 看 1 帧确认。
- 若遇到保密片/无 `wb-proxy` 且本机装了本地模型，可切 `--backend local`。
- 完成后读取 `<工作目录>\shot_log.md`。

### Step 3：Agent 统筹精选（听同期主音轨 + 精看候选拼图）
```powershell
# 3.1 只为每个 SyncGroup 的主音轨 + 单机补录抽取严格 1:1 等长 32kbps 单声道 MP3（零裁剪，坐标 100% 对齐原片）
& $PY -s $CLI prep-audio "<工作目录>"

# 3.2 对选出的候选 B-roll 与 A/B 机位抽取带时间戳原灰片拼图（或单条 1fps 细看条）
& $PY -s $CLI contact-sheet "<工作目录>" --clips c0001,c0003,c0005 --per-clip-frames 4 --cols 4 --rows 4
& $PY -s $CLI contact-sheet "<工作目录>" --detail-clip c0003 --start 2.0 --end 10.0 --fps 1.0
```
- **音频策略**：同期总有效时长 <= 30 分钟时，直接用 `read_file` 听 `audio_review/*.mp3`（顺便听出语气、情绪与卡壳）；若单场采访超过 1–2 小时，请用户先用 PR 2026 自带离线转录导文本/SRT 供初筛，再只抽关键几段听语气。
- 用 `read_file` 打开候选拼图 JPEG，亲眼核对构图、视线、微表情与时间戳。

### Step 4：生成多轨 Premiere Pro XML（自动吸附静音边界 + 自动对齐 B 机位）
编写 `<工作目录>\cut_plan.json`：
```json
{
  "sequence_name": "项目名_多机位粗剪_v1",
  "fps": 25.0,
  "auto_snap_silence": true,
  "auto_place_bcam": true,
  "tracks": {
    "V1": [
      {"clip": "c0001", "in": 12.0, "out": 24.5, "label": "采访核心段1", "snap_to_silence": true, "sync_bcam": true}
    ],
    "V2": [
      {"clip": "c0010", "in": 2.5, "out": 6.0, "timeline_at": 4.0, "label": "B-roll空镜覆盖"}
    ],
    "V3_disabled": [
      {"clip": "c0008", "in": 1.0, "out": 5.0, "label": "备选补录"}
    ]
  }
}
```
编译输出：
```powershell
& $PY -s $CLI build-xml "<工作目录>" --plan "<工作目录>\cut_plan.json" --out "<工作目录>\多机位粗剪_v1.xml" --auto-snap-silence --auto-place-bcam
```
- `auto_snap_silence` 自动把大致入出点吸附到精确 25ms 静音边界（+120ms/180ms 留白防吞字）。
- `auto_place_bcam` 自动按 `multicam_sync.json` 的毫秒偏移把对应的 B 机位铺在 `V2` 上方严丝合缝对齐。
- 按需生成无 LUT 短 GOP NVENC 干净代理：
  ```powershell
  & $PY -s $CLI proxy "<工作目录>" --only-usable --height 720 --preset nvenc_h264_fast
  ```
