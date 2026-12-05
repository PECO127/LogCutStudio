# LogCut Studio（灰片快剪工作台）

专为 **Adobe Premiere Pro** 和 **大体积灰片（Log）剪辑流程** 设计的 100% 本地化素材整理、质检、AI 检索、硬件代理与粗剪桥接工作台。所有模型、缓存、代理和导出均锁定在当前程序目录，不占用 C 盘空间，适配 **8GB 显存及以上 NVIDIA GPU（RTX 5060 / 5080 / 40xx / 30xx）**。

## 核心功能

1. **灰片自动侦测 & 17 套科学级 33×33×33 `.cube` 还原 LUT**
   - 递归扫描多机位/多层相机卡结构，直接解析 **Sony `M01.XML` 伴随元数据**（`CaptureGammaEquation`、`LensModel`、机内 `OK/NG` 标记），无元数据灰片自动进行像素级 Log 特征判定。
   - 基于 `colour-science` 官方相机 Log 曲线与宽色域矩阵自动生成 17 套带电影感高光柔和滚降的 `.cube` LUT（Sony S-Log3/2、Canon C-Log/2/3、Panasonic V-Log、DJI D-Log/D-Log M、Apple Log、Fujifilm F-Log/2、ARRI LogC3/4、RED Log3G10、Nikon N-Log、BMD Gen5），并支持上传自定义 `.cube`。
   - 生成 **Rec.709 还原后的 20 帧悬停雪碧图**，鼠标滑过卡片零延迟看片。

2. **60fps WebGL 3D LUT 暗房监视器**
   - 浏览器内原生 GLSL 三线性 3D LUT 渲染，支持拖动 **原灰片 ⇄ Rec.709 分屏对比线**（`W`）、**IRE 伪彩曝光监视器**（`C`）及 NLE 快捷键（`Space`、`J/K/L`、`I/O`、`Enter`、`1/2/3`、`F`、`X`、`[`/`]`）。

3. **专为灰片校准的自动废片体检**
   - 曝光体检在原始 Log IRE 曲线上计算（区分不同 Log 的真实中灰与过曝天花板）；清晰度与二阶加速度防抖在 Rec.709 还原帧上计算，区分平滑运镜与剧烈晃动/甩镜，自动切分可用段与废段。

4. **本地 GPU 中文搜画面 + 同场景多条（Multi-Take）自动对比**
   - 集成 **Google SigLIP 2**（`google/siglip2-base-patch16-256`），先做 Rec.709 还原再建向量索引，支持中英文自然语言检索画面与具体秒数、以图找相似镜头，并自动把重复拍摄的多条同机位聚合成 `Take组` 对比选优。

5. **本地 Faster-Whisper 语音搜台词 + 文稿粗剪 + 一键去气口**
   - 集成 **Faster-Whisper** 进行本地语音转文字与词级时间戳定位，勾选台词句子即可拼出粗剪时间线与 `.srt` 字幕；亦支持纯音频响度自动去停顿/气口试算与导出。

6. **NVENC 硬件代理工厂（支持代理内嵌 Rec.709 LUT）**
   - 调用 NVIDIA NVENC 生成短 GOP 无 B 帧（`GOP=12`）或 Apple ProRes 422 Proxy 代理，严格保留原片帧率、起始时间码和多声道音频布局（兼容 Sony 4 声道）。
   - 支持 **代理内嵌 Rec.709 还原 LUT**：PR 开代理剪辑无需挂 Lumetri、画面清晰流畅，关代理即刻切回无损 10-bit 原始灰片。

7. **Premiere Pro 无缝导出桥接（FCP7 XMEML v5 + EDL + 导演选片表 + JSX）**
   - **无损三轨筛片时间线（Pancake）**：`V2`=精选/手动入出点，`V1`=稳定可用，`V3(禁用)`=抖动/失焦/过曝废段，随时可在 PR 按 `Shift+E` 恢复。
   - **精华拉片粗剪线** / **纯智能分箱整理工程（含标签与问题时间码标记）** / **口播文稿粗剪（+SRT）** / **CMX 3600 EDL** / **单文件离线导演选片表 HTML**。
   - 附带 Premiere Pro ExtendScript `.jsx` 实用脚本（含一键递归批量挂载代理 `01_BatchAttachProxies.jsx`）。

8. **8GB 显存友好（RTX 5060 与 PR 同开不爆显存）**
   - 自动检测显存大小：<=8GB 时视觉索引自动降 batch、大型语音模型优先启用 `int8_float16`、视觉与语音模型互斥自动卸载，顶部提供一键「释放显存」按钮。

## 从源码安装运行（Windows）

1. 准备 Python 3.11/3.12 与 Node.js 20+（以及 NVIDIA 显卡驱动）。
2. 克隆仓库后双击运行 `install_from_source.bat`（自动创建局部 `.venv`、安装 CUDA PyTorch、下载便携版 FFmpeg 并构建前端）。
3. 双击 `启动_LogCutStudio.bat`，浏览器自动打开 `http://127.0.0.1:8765`。

## 致谢开源项目

- [colour-science/colour](https://github.com/colour-science/colour)
- [BtbN/FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds)
- [Google SigLIP 2](https://huggingface.co/google/siglip2-base-patch16-256)
- [SYSTRAN/faster-whisper](https://github.com/SYSTRAN/faster-whisper)
- [PySceneDetect](https://github.com/Breakthrough/PySceneDetect) / OpenCV / FastAPI / React
