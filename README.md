# LogCut Studio（Premiere Pro 多机位大素材极简工作流 CLI + Skill）

一套 **<1 GB、零本地 AI 模型、免 PyTorch、免 Node.js、免多余 LUT** 的大体积原始/灰片素材预处理与多机位粗剪工具链，专为 **Adobe Premiere Pro** + AI 对话协作打造。

## 4 步实战架构（专为 A/B 多机位 + 同期补录 + B-roll 设计）

1. **本地零模型建档与波形对齐**
   - `cli/pr_pipe.py scan`：多线程扫描相机卡 + Sony `M01.XML` + 免 LUT 物理质检（剔除失焦/抖动/黑屏/过曝）+ 25ms 人声频段与静音边界映射。
   - `cli/pr_pipe.py sync-multicam`：基于 **GCC-PHAT 波形互相关** 自动把同步录制的 A/B 机位（及外录录音机）按毫秒级精度锁成 `SyncGroup` 并选出最佳主音轨，同时分离出**单机补录同期**与**纯画面 B-roll**。
2. **云端批量写 B-roll 中文台账（不占显卡显存）**
   - `cli/pr_pipe.py log-shots --only-broll --backend api`：把纯画面 B-roll 的 2×2 时间戳拼图按 `--batch-size 6 --concurrency 3` 批量送给 OpenAI 兼容多模态接口（如本机 `DeepSeek Harness` `http://127.0.0.1:8788/v1` `deepseek-v4.1-flash`，自动绕过系统代理并带 429 重试），几分钟生成结构化 `shot_log.md`。（亦保留 `--backend local` 离线兜底能力。）
3. **对话 Agent 统筹精选（听主音轨 + 精看候选拼图）**
   - `cli/pr_pipe.py prep-audio`：只给每个 `SyncGroup` 的主音轨与单机补录导出严格 1:1 等长 32kbps 单声道 `.mp3`，听清语气与情绪又不重复听 B 机参考音。
   - `cli/pr_pipe.py contact-sheet`：只对缩出的候选 B-roll 与关键镜头抽 1–3 张带时间戳拼图（或单条 1fps 细看条）亲眼核对构图、微表情和动作卡点。
4. **多轨 Premiere Pro XML 导出 + 无 LUT 干净代理**
   - `cli/pr_pipe.py build-xml --auto-snap-silence --auto-place-bcam`：自动把口播入出点吸附到精确 25ms 静音边界（根治听音频时间戳漂移防吞字）、自动按毫秒偏移把对齐好的 B 机铺到 `V2`、叠加 B-roll 与禁用备选 `V3`，导出标准 Premiere Pro 2026 FCP7 XMEML v5 + 同步 `.srt`。
   - `cli/pr_pipe.py cut-silence`：按音频响度直接去停顿气口输出 PR XML。
   - `cli/pr_pipe.py proxy`：NVENC 短 GOP 无 B 帧干净代理（默认不套 LUT，保帧率/时间码与最多 4 声道）。

## 新电脑极速部署（约 1–2 分钟，<1 GB）

1. 克隆仓库到 D/E 盘（避开 C 盘）：
   ```powershell
   git clone https://github.com/PECO127/LogCutStudio.git D:\LogCutStudio
   ```
2. 运行 `install_from_source.bat`（只装 OpenCV + NumPy + 便携 FFmpeg，不装 PyTorch、不装 Node.js、不装本地大模型）。
3. 将 `skills\premiere-footage-pipeline` 复制到 `C:\Users\<用户名>\.gemini\config\skills\`。
4. 直接在对话中丢素材路径和剪辑要求即可。
