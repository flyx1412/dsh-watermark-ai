# 架构说明

## 总览

```
┌──────────────────────────── Chrome / Edge (Manifest V3) ────────────────────────────┐
│ extension/app.html + app.css + app.js + js/api.js                                    │
│   文件选择/拖放 → 本地画布 → 自动检测（OCR + 高频叠加启发式）→ 自动像素级蒙版          │
│   画刷/矩形/橡皮/撤销/重做 → 手动精修 → 自动返工最多 2 次后升级为手动                 │
│   图片前后对比滑块 / 视频时间轴 + 修正关键帧 / 质量档 · 进度 · 取消 · 重试 · 导出       │
│   chrome.storage.local 仅保存后端地址                                                │
└─────────────────────────────────────┬────────────────────────────────────────────────┘
                                      │ HTTP JSON / multipart, 默认 127.0.0.1:8765
                                      ▼
┌──────────────────────────── 本地 FastAPI 后端 (backend/app) ─────────────────────────┐
│ main.py     路由 / 上传校验 / 范围限制 / 任务提交 / 文件下载 / 清理缓存               │
│ jobs.py     单 worker 队列：图片修复、视频逐帧修复；进度、取消事件、重试由调用方重提   │
│ inpaint.py  LaMa ONNX fp32（固定 512×512）ROI + CPU/GPU provider 选路、DLL 路径         │
│ tracking.py 屏幕空间蒙版跟踪：LK 仿射优先 + 多尺度 masked NCC 模板匹配备份             │
│ detection.py RapidOCR 文字候选 + DoG 叠加候选 + 自动笔画蒙版（top-hat/black-hat）     │
│ media.py    FFmpeg 探测、rawvideo 帧流、H.264 质量档 + 音轨/字幕/章节/元数据保留       │
│ storage.py  backend/data 中临时素材/结果/预览，24h 过期清理 + 手动清理                 │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

## 图片流程

1. `POST /api/assets` 保存上传文件，Pillow 识别真实格式与 EXIF 方向后的尺寸。只接受静态 PNG/JPEG/WebP，单边 ≤ 4096。
2. 前端把原图绘制到画布，蒙版保存在与源图同尺寸的离屏 canvas（透明=保留，白色不透明=移除）。显示时把蒙版以半透明红色叠加。
3. 工具：画刷（`source-over` 白色笔画）、矩形（填充白色矩形）、删除 / 橡皮（`destination-out` 擦除）、撤销 / 重做（PNG data URL 快照，每素材/每关键帧最多 24 步）、清空蒙版。任何实际改动蒙版的画刷/矩形/橡皮/撤销/重做都会把当前素材切到 `manualMode`；`dilate` 负责最后 0–12px 的外扩。
4. 自动检测：`POST /api/assets/{id}/detect`。RapidOCR 返回文字框与旋转角/多边形；`detection.attach_auto_mask()` 把这些候选转换为全帧 RGBA 的 `autoMaskDataUrl`（透明底、白色不透明=移除），并返回 `autoMaskMeta`：
   - 若候选窗口的 high-pass p99.5 ≥ 150（高对比不透明文字），使用紧贴 OCR 框的矩形；对粗体白字用 high-pass 会只抠出高光/笔画边缘，反而残留阴影，因此这是保稳回退。
   - 否则在候选框内计算灰度 top-hat（亮文字）或 black-hat（暗文字）响应，以 `threshold=max(4,min(30,0.2*p99.5))` 二值化，保留面积 ≥6px 的连通域；只接受面积占比 1.2%–72% 的笔画蒙版，否则回退紧贴框。该路径覆盖半透明、低对比、旋转文字，旋转角只用于记录/UI 展示，分割基于像素。
   - 只处理 `confidence≥0.45` 的 text 候选；低置信文字候选/所有 Logo/叠加层候选仍需手动确认。自动检测仍是建议，不是保证。
5. 前端把 `autoMaskDataUrl` 以 source-over 叠到现有蒙版上（透明像素不覆盖已有手动编辑）；同时保留旧后端“按文字框画矩形”的回退分支。导出图片蒙版为黑底白字 PNG（data URL）→ `POST /api/jobs {kind:'image', assetId, attestation:true, maskDataUrl, dilate}`。
6. Worker 解码原图（保留 Alpha 时单独保留）、将蒙版二值化并外扩；在蒙版外接框周围裁一个方形 ROI（最小 128px，随 mask 外接框尺寸 × 1.8 + 16 增大，按 8 对齐），超出原图用 `BORDER_REFLECT_101` 补边。ROI/蒙版缩放到 512×512；送入 LaMa；输出反缩放到 ROI。只把蒙版像素替换为模型输出，其余像素完全保留原始 RGB。结果按原尺寸写 PNG（带 Alpha 输入保留 Alpha）。
7. 前端用原文件 object URL 与 `GET /api/jobs/{id}/result` 做前后滑块对比，`GET /api/jobs/{id}/download` 以 `Content-Disposition` 触发原尺寸 PNG 下载。
8. 返工升级（前端状态）：`autoReworkCount` 初始 0；每点一次“自动返工”+1、复制最近 payload 并把 `dilate` 提高 2（cap 12）；初始尝试 + 2 次返工后若仍不满意，`jobDone` 将 `manualMode=true` 并隐藏自动返工，只显示手动精修指引。任何手动编辑、手动按钮或旧自动返工上限都会切到 `manualMode`。手动模式后用户改蒙版再点 AI 去水印即可；没有无限自动循环。

## 视频流程

- 限制：上传时探测解码后的首帧真实尺寸、时长、帧率、音轨；要求时长 ≤ 60s、单边 ≤ 1920、总像素 ≤ 1920×1080、预计总帧数 ≤ 3600；超限返回明确中文错误，不处理也不静默降采样。
- 前端逐帧编辑：HTMLVideoElement 隐藏用于解码，可见 canvas 绘制当前帧；若浏览器不能直接解码该容器，则自动回退到 `GET /api/assets/{id}/frame?time=…` 取后端 JPEG 帧（因此 MOV 等也可编辑）。时间轴以 1/fps 为步进，可用上一帧/下一帧。
- 初始蒙版必须位于第 0 帧；修改蒙版会自动保存为该帧的关键帧。后续任意帧可重新涂蒙版并“保存为修正关键帧”（最多 16 个）。提交时把按时间排序的关键帧转换为 PNG data URL。

### 蒙版跟踪（`tracking.py`）

1. **LK 仿射优先**：在上一帧蒙版内 `goodFeaturesToTrack`，金字塔 Lucas–Kanade 跟踪到当前帧；RANSAC `estimateAffinePartial2D` 得到相似变换（含旋转/缩放），用最近邻 warp 上一帧蒙版。内点比例/数量足够高（conf ≥ 0.55）时采用。
2. **多尺度 masked NCC 模板匹配备份**：对 grey / Sobel 梯度幅值两种标准化特征，在预测中心附近本地搜索窗口内对蒙版像素做零均值归一化互相关；尝试缩放 `[0.88, 0.94, 1.0, 1.06, 1.12]`。对近似常量补丁（方差过小）拒绝相关性，避免 float32 抵消噪声被错误放大；用 `TM_CCORR` 组合方差公式实现只比较蒙版像素的 NCC。
3. 当模板分数不足，才采用较弱置信度的 LK 或保持上一帧（低置信度记录），并在任务结果 `tracking.lowConfidenceFrames` 提示用户添加修正关键帧。
4. 达到某关键帧帧号时重置 tracker（`reset`）。测试中 18 帧移动+缩放水印的 17 个跟踪帧均为 LK affine，IoU 约 0.99，平均置信度 0.996。

> 这是屏幕空间的外观跟踪，不是语义分割。遮挡、快速非刚性形变、镜头切换或纹理背景上低对比水印可能失跟；此时需用户指定多个修正关键帧。

### 逐帧 LaMa 修复与编码

- `RawVideoReader` 用 FFmpeg `-f rawvideo -pix_fmt rgb24` 逐帧流式读取（不把全视频载入内存）。
- 每帧用当前跟踪蒙版调用 LaMa ROI inpaint（与图片同一个模型，不做模糊/马赛克替代）。`cropSide` 初始固定，稳定局部尺寸。
- `media.ffmpeg_info()` 扩展解析音频/字幕流的绝对值索引、语言、默认 disposition 与章节数。`RawVideoWriter` 把修复后的 RGB 帧写入 FFmpeg rawvideo 输入（输入 0），原文件作为输入 1：`-map 0:v:0` 输出逐帧修复后的画面；所有音轨 `-map 1:a:N`（AAC/MP3/ALAC/AC3/EAC3 逐轨 `-c:a:j copy`，其余逐轨转 AAC 192k），文本字幕 `-map 1:s:N` 转 `mov_text`（原 `mov_text` 复制），`-map_metadata 1 -map_chapters 1` 保留全局元数据与章节；视频 `-c:v libx264 -preset X -crf Y -pix_fmt yuv420p -movflags +faststart`。质量档 `fast=(veryfast,22)`、`balanced=(medium,18)`（默认）、`high=(slow,14)`。位图字幕不映射并在 `subtitlesSkipped` 记录。音频缺失时不报错（不映射音轨）。VFR 未保留。
- 结果返回 `durationSeconds` 是重新探测输出文件得到的实际时长；不是照抄输入。

## GPU 运行时（`inpaint.py` / `setup-gpu.ps1`）

- 依赖：`onnxruntime-gpu==1.32.0` + CUDA 13 pip wheels（`nvidia-cublas`, `nvidia-cuda-runtime`, `nvidia-cuda-nvrtc`, `nvidia-cudnn-cu13`）。不安装系统版 CUDA Toolkit。
- Windows 下，pip wheel 的 DLL 不在 PATH：`_prepare_gpu_dll_paths()` 在 `import onnxruntime` 前扫描 `site.getsitepackages()` / `sys.path` 中每个 `nvidia/` 下所有含 `.dll` 的目录（本机：`nvidia/cu13/bin/x86_64`、`nvidia/cudnn/bin`），调用 `os.add_dll_directory` 并前置 PATH；CUDA/CUDNN 环境变量目录也纳入。
- `load()` 使用 `providers = [CUDA, Dml, CPU] ∩ available`（`WATERMARK_DEVICE=auto`），或强制 `CPU`；实际 `session.get_providers()` 记录在 `/api/health` 的 `model.providers`。若请求 GPU 但实际只有 CPU，`providerWarning` 给出可操作说明；不会静默宣称加速。
- 基准：`tests/benchmark_inference.py`（同一 `image_text` ROI，温启动，不含载入/预热）CPU 均值 1.9513s → CUDA 0.2489s，约 7.8×（RTX 4060 Laptop 8GB，共享桌面负载；`tests/results/benchmark-cpu.json` / `benchmark-cuda.json`）。视频 18 帧 GPU 验收 5.09–5.28s（最终 5.284s）。
- DirectML 曾尝试但 `onnxruntime-directml 1.24.4` 在 LaMa FFC 的 MatMul 节点运行失败，已卸载，不作为交付。TensorRT EP 未安装库、不使用。
- 安装脚本分两阶段解决依赖冲突：RapidOCR 依赖 onnxruntime 分发会把 CPU wheel 拉回来覆盖 GPU 文件；`setup.ps1` 先装通用依赖，卸载所有 onnxruntime 分发，再用 `--no-deps` 安装唯一选定运行时（`requirements-cpu.txt` 或 `requirements-gpu.txt`）。`requirements-dev.txt` 只依赖通用 `requirements.txt`，不会覆盖运行时。

## 检测细节与局限

- RapidOCR (`rapidocr-onnxruntime 1.4.4`) 使用随包 PP-OCR ONNX 模型，纯 CPU，首次初始化数秒。返回文字框、识别文本、多边形/旋转角；界面自动把这些文字候选作为像素级 auto 蒙版的输入（高对比文字用紧贴框，半透明/低对比/旋转文字用笔画精修）。
- 非文字候选使用 DoG 高频、形态学连接和连通域筛选（面积、宽高比、边缘位置、能量/密度打分）；只作为按钮建议，需用户确认。它可能把产品、按钮、窗户等误认为叠加层，也可能漏检。不会自动把启发式候选直接加入蒙版。
- 对半透明水印，自动笔画蒙版在合成场景的 IoU=0.7867、整图 PSNR=39.383 dB；手工精确蒙版的同场景整图 PSNR=53.286 dB、蒙版内 MAE 1.235。自动路径保留浅色边缘/少量背景误抠，因此保留手动精修与自动返工升级；不是“一键完美”。
- `attach_auto_mask` 目前只用 OCR 文字框作为 ROI：半透明/旋转的**文字**水印有自动笔画蒙版；Logo/图标、复杂艺术字或未被 OCR 检出的水印仍需手动（或点候选加入）。高对比粗体白字使用紧贴框，避免 high-pass 只抠高光而残留阴影。

## 任务与取消

- 全局单工作线程队列（`JobManager`），避免多个 GPU/CPU 推理相互抢资源；每次提交生成 job id。状态：`queued` → `running` → `done` / `error` / `cancelled`。
- 取消：`POST /api/jobs/{id}/cancel` 设置共享取消事件；queued 任务立即 cancelled；running 任务在帧循环的读取/推理后检查并抛出 `JobCancelled`，终止 FFmpeg 子进程并删除 `.partial`/结果文件。若正在执行当前帧模型推理，需等当前推理返回。GPU 验收实测视频取消延迟 0.41s；CPU 历史运行 2.47–2.66s。
- 重试：前端保存最近一次 job payload，失败/取消后显示“重试”重新提交（同一素材/蒙版/关键帧）；后端不需要隐藏状态，新任务重新排队即可。
- 取消/失败时临时输出清理；必要时可点“清理本地缓存”删除全部上传/蒙版/结果/预览文件。清理缓存前会检查没有活跃任务。

## 安全与隐私

- 默认绑定 `127.0.0.1:8765`，不监听外部网卡。
- 后端 `origin_guard` 只允许无 Origin 的 CLI/测试调用、`chrome-extension://`（及 `moz-extension:`/`safari-web-extension:`）、以及 `WATERMARK_ALLOWED_ORIGINS` 明确列出的来源；浏览器发起的非 GET API 请求还必须带 `X-Watermark-Client: watermark-ai-extension`（简单 CSRF 防护，不是强认证）。
- 扩展 `permissions: ["storage"]`；`host_permissions` 仅默认本地地址；`optional_host_permissions` 在用户配置远程后端时通过用户手势按 origin 申请。无 content script，无 cookies，无第三方脚本/字体。
- 上传文件保存为服务器生成的 UUID 文件名，不使用用户文件名做路径；上传文件名只用于界面显示/导出命名（取 basename）。
- 无内置远程后端、无 API key。如果用户把后端公开到网络，需要自己加认证、TLS、反向代理、速率限制与访问控制；本项目不声称可直接暴露公网。
- 首次安装依赖需访问 PyPI 镜像下载软件包（不是用户媒体）；之后处理不在网络中传输素材。

## 已知未完成/未验证

- 自动检测仍只是候选建议 + OCR 框内的像素级笔画精修，没有训练专用的全图水印分割/检测模型；不能保证自动找全文字/Logo/半透明水印。自动笔画蒙版合成场景 IoU 0.7867，质量低于手工精确蒙版；Logo/图标、复杂艺术字、OCR 未检出的文字仍需手动（或确认候选）。
- 自动返工只是增大掩码外扩（2→4→6）重新处理，不会换模型/学习失败原因；若残留来自错误蒙版形状或复杂背景，自动返工会帮助有限，所以 2 次后必须手动。
- 跟踪不是生成式视频 inpainting；遮挡、快速非刚性形变、旋转/缩放之外的复杂形变或背景本身高速运动未验证。
- 视频整段 1080p/60s 的最大范围未做整段回归；仅验证了 480×270/18 帧合成视频（含增强 MKV）。GPU 下该规格粗估十几到数十分钟；CPU 每帧约 2s，3600 帧会非常慢（见 README 性能）。
- 视频输出已支持全部音轨/文本字幕/章节/全局元数据与质量档；但仍不支持 VFR 时间基、位图字幕、字幕字体样式/特效、附件、额外数据轨、HDR/10bit、alpha；不同容器/源编码的奇怪轨道可能跳过或转码，结果会报告 `subtitlesSkipped` 等。
- 仅 Windows 11 + Python 3.12.14 + RTX 4060 Laptop 8GB / CUDA 13 pip wheels 实测；CPU 路径有历史验收与基准。`setup.sh`/`start.sh`/`fetch-model.sh` POSIX 脚本未在该环境运行；AMD/Intel GPU（DirectML 尝试失败）、Linux CUDA、TensorRT、其他 NVIDIA 型号/驱动、真实远程后端均未验证。
- UI 通过 Playwright bundled Chromium 160 自动化验证（29 步，0 JS 异常/console error）；系统 Edge 159 因品牌构建限制命令行加载扩展，只进行了启动探测，未手动点验 UI。
- 界面的法律页/条款是模板，含占位符，必须由分发者填写后才能对外发布。
