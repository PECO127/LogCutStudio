# LogCut Studio（Premiere Pro 大素材两级快剪 CLI + Skill）

一套极简、无网页壳子、无多余 LUT、**无需安装 PyTorch / Node.js** 的本地大素材剪辑工具链与 AI 对话 Skill，专为 **Adobe Premiere Pro** 处理几百 G 原始/灰片素材设计。所有运行时、模型、缓存与输出均锁定在所在目录，不占 C 盘，同时适配 **RTX 5060 (8GB)** 与 **RTX 5080 (16GB)**。

## 两级工作流设计

1. **第一级（本地显卡离线跑，0 API 额度、不上传商业素材）**
   - `cli/pr_pipe.py scan`：多线程扫描相机卡 + 解析 **Sony `M01.XML`**（机位、镜头、伽马、机内 `OK/NG`）+ 免 LUT 物理质检，输出 `manifest.json` 和 `summary.md`（标出 `A/B/C/REJECT` 与精确可用时间段）。
   - `cli/pr_pipe.py log-shots`：启动便携版 **`llama.cpp` CUDA + `Qwen3-VL-4B-Instruct` (Q4_K_M, ~3.4GB 显存)**，以 ~1–2 秒/条的速度离线写出中文镜头台账 `shot_log.md`（景别、运镜、主体动作、环境光线、氛围用途），跑完自动退出并释放 100% 显存。同时支持 `--backend api --api-base ... --api-key ... --model ...` 接入任意 OpenAI 兼容多模态 API。
   - `cli/pr_pipe.py transcribe`：本地 **Faster-Whisper CUDA**（纯 CTranslate2 + cuDNN，无需 PyTorch）批量生成带时间戳逐字稿 `transcripts.md`，8GB 显卡自动启省显存量化，跑完自动释放显存。

2. **第二级（对话中由强模型精看候选拼图 + 输出多轨 Premiere Pro XML）**
   - AI 先秒读几百 KB 的 `summary.md`、`shot_log.md`、`transcripts.md`，从几百条素材中锁出 10–30 条候选；
   - `cli/pr_pipe.py contact-sheet`：仅把候选抽成 1–3 张带时间戳拼图（或对关键镜按 1fps 抽细看条），让对话里的强模型亲眼核对构图、表情与卡点，既省额度又真正看懂素材；
   - `cli/pr_pipe.py build-xml`：编译 `cut_plan.json`（`V1` 主线、`V2` B-roll 覆盖、`V3` 禁用备选、分箱、双向音画链接 + 同步 `.srt` 字幕）为 **Premiere Pro 2026 FCP7 XMEML v5**；
   - `cli/pr_pipe.py cut-silence`：按音频响度直接去停顿/气口输出 PR XML；
   - `cli/pr_pipe.py proxy`：NVENC 短 GOP 无 B 帧干净代理（默认不套 LUT，保留帧率/时间码与最多 4 声道音频）。

## 快速部署（Windows，新电脑约 3–5 分钟）

1. 克隆本仓库到 D 盘或 E 盘（避开 C 盘）：
   ```powershell
   git clone https://github.com/PECO127/LogCutStudio.git D:\LogCutStudio
   ```
2. 双击运行 `install_from_source.bat`（自动安装轻量 Python 依赖、下载便携 FFmpeg、`llama.cpp` CUDA 与 ModelScope 高速通道的 `Qwen3-VL-4B`）。
3. 将 `skills\premiere-footage-pipeline` 复制到 `C:\Users\<用户名>\.gemini\config\skills\`。
4. 以后开新对话直接发素材目录和剪辑想法即可自动调用。

## 仓库目录结构

- `cli/pr_pipe.py` — 统一 CLI 入口（`scan` / `log-shots` / `transcribe` / `contact-sheet` / `build-xml` / `cut-silence` / `proxy`）
- `cli/media_probe.py` — 多线程 `ffprobe` 与 Sony `M01.XML` 解析
- `cli/premiere_xml.py` — Premiere Pro FCP7 XMEML v5 & SRT 工具
- `cli/whisper_asr.py` — 免 PyTorch / 免 PyAV 的 Faster-Whisper CUDA 封装
- `skills/premiere-footage-pipeline/SKILL.md` — Antigravity 对话工作流 Skill
- `premiere_scripts/` — Premiere Pro `.jsx` 实用脚本（含一键批量挂载代理 `01_BatchAttachProxies.jsx`）
- `tests/test_pipeline.py` — 单元测试
