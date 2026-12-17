# 去水印 AI（Watermark AI）

> **一句话方案：** Chrome / Edge Manifest V3 扩展（本地可编辑蒙版 + 前后对比 + 导出）+ FastAPI 本地后端，用 **LaMa big-lama ONNX 学习式修复模型**做逐区域图像修复，用 **Lucas–Kanade 仿射 + 多尺度蒙版模板跟踪**逐帧处理动态视频水印；默认全部在本机运行，不上传素材。仓库根部同时提供一个 **DSH Desktop 面板版（图片版，dshmarket 上架准备中）**，见下文“DSH Desktop 面板版”。

项目状态：**0.2.0 可运行 / 已通过 GPU 自动化验收**。图片、视频、模型、依赖、测试脚本、示例配置、条款与隐私模板都在本目录中。默认后端为 `http://127.0.0.1:8765`，**不需要 API key**。当前 `.venv` 已安装并实测 **NVIDIA CUDA 13 GPU 运行时**（回退 CPU 仍可用）。

![图片自动检测与蒙版编辑](docs/screenshots/browser_02_image_mask.png)
![半透明/旋转水印自动笔画蒙版与返工升级到手动精修界面](docs/screenshots/browser_09_manual_escalation.png)

## 功能与管理

- **图片（PNG / JPEG / WebP 静态图）**：选择或拖入 → 自动检测文字（RapidOCR）与 Logo/半透明叠加层候选 → **文字候选自动生成像素级编辑蒙版**：半透明、低对比、旋转文字自动做**笔画级精修**（高通 top-hat/black-hat），高对比不透明文字使用紧贴的 OCR 框 → 可编辑蒙版（画刷、矩形、删除/橡皮、撤销、重做、清空）→ 一键 AI 修复 → 前后滑块对比 → 原分辨率 PNG 导出。
- **先自动，再返工，最后手动**：结果不满意可点“自动返工”最多 2 次（依次将蒙版外扩 2→4→6px 重新处理；初始尝试 + 2 次自动返工 = 3 次自动结果）。达到上限自动切换到“手动精修模式”；界面随时也提供“手动画 / 精修蒙版”和结果面板的“手动精修蒙版”选项。手动修改蒙版后再次处理即可。自动返工不会无限重复相同操作。
- **视频（MP4 / WebM / MOV 等）**：选择或拖入 → 逐帧预览、时间轴、上一帧/下一帧 → 在 0 秒画初始蒙版 → 后端在每一帧跟踪蒙版并用 LaMa 修复 → 可在任意帧保存修正关键帧后重新处理 → 原视频/结果并列预览 → 导出 MP4（原分辨率、原帧率、保留音轨等，见下）。
- **视频输出增强**：新增 `fast / balanced / high` 三档 H.264 质量（CRF 22 / 18 / 14，veryfast / medium / slow）；**保留全部音轨**（AAC/MP3/ALAC/AC3/EAC3 直接流复制，PCM/Opus 等不兼容编码逐轨转 AAC）、文本字幕转为 MP4 `mov_text`（SRT/ASS/WebVTT 等）、保留章节与全局元数据。位图字幕等 MP4 无法容纳的轨道会跳过并记录在结果中，不会静默丢弃整个任务。
- **GPU 加速**：`onnxruntime-gpu 1.32.0` + CUDA 13 cuBLAS / runtime / cuDNN / NVRTC pip wheels，Windows 上自动启用 `CUDAExecutionProvider`；健康检查/扩展徽标显示 `GPU (CUDA)` 或 `CPU`。同机同模型基准：**CPU 平均 1.951 s/次 → GPU 0.249 s/次，约 7.8× 加速**。无 NVIDIA GPU 时照常回退 CPU。
- **真实学习式模型**：LaMa big-lama（Samsung Research，Apache-2.0），`lama_fp32.onnx` 固定 512×512 输入。**不是**模糊、马赛克、裁剪或贴图；只把蒙版覆盖的像素替换为模型输出，图片蒙版外像素保持不变（自动化测试验证为 0 改动）。
- **任务体验**：进度条、状态文本、取消、失败/取消后重试、400/403/413/415/503 等可读错误提示、后端不健康时的操作指引。
- **范围限制**：图片单边 ≤ 4096；视频 ≤ 60 秒、≤ 1080p（单边 ≤ 1920 且总像素 ≤ 1920×1080）、≤ 3600 帧；超限明确拒绝，不静默缩放或降质。默认保留本地缓存 24 小时，UI 可立即清理。
- **最小权限 / 默认本地**：扩展仅 `storage` + 本地后端 host permission；远程后端是可选设置，按 origin 请求权限并有醒目警告。无 analytics、无远程字体、无 content script。
- **合规**：处理前必须勾选“素材为本人所有或已获授权，且不用于绕过 DRM、付费墙或访问控制”；后端同样强制 `attestation: true`。附 [隐私说明模板](docs/PRIVACY_TEMPLATE.md)、[使用条款模板](docs/TERMS_TEMPLATE.md)，以及扩展内可编辑页面 `extension/legal/privacy.html` / `terms.html`。

## 目录树

```
watermark-ai/
├─ README.md                      本文件（安装、配置、验收、限制）
├─ LICENSE                        MIT（自有源码）
├─ THIRD_PARTY_NOTICES.md         组件、模型、FFmpeg 等的许可证与来源
├─ .env.example                   后端示例配置（复制为 .env）
├─ .gitignore
├─ package.json                   DSH bundle 清单（dsh.bundle + dsh.client）
├─ cordis.patch.yml / index.js    DSH Host：尝试自动启动本地后端
├─ client.js                      DSH Client：原生 React 去水印面板（图片）
├─ locale/*.json                  DSH 插件标题/描述（zh / en）
├─ docs/DSH_PLUGIN*.md + dsh-preview.svg  DSH 插件详情图与文案
├─ extension/                     可直接“加载已解压的扩展”的 MV3 目录（无需构建）
│  ├─ manifest.json               MV3 清单：permissions=[storage]，可选 host permission
│  ├─ background.js               点击工具栏图标打开 app.html
│  ├─ app.html / app.css / app.js 完整 UI：编辑、检测、任务、对比、导出
│  ├─ js/api.js                   仅访问用户配置后端的 API 客户端
│  ├─ icons/icon{16,32,48,128}.png + icon-source-512.png
│  └─ legal/privacy.html, terms.html, legal.css  扩展内法律模板（含占位符）
├─ backend/
│  ├─ requirements.txt            通用运行依赖（钉版本）
│  ├─ requirements-cpu.txt        + onnxruntime 1.32（便携 CPU 运行时）
│  ├─ requirements-gpu.txt        + onnxruntime-gpu 1.32 + CUDA 13 NVIDIA pip wheels
│  ├─ requirements-dev.txt        测试额外依赖（pytest/httpx/playwright）
│  ├─ run_server.py               按 .env / 环境变量启动 uvicorn
│  ├─ models/
│  │  ├─ lama_fp32.onnx           已验证权重（208 MB，已为本目录下载）
│  │  ├─ model-manifest.json      来源、SHA-256、输入输出、许可证
│  │  ├─ RealESRGAN_x4plus_anime_6B.onnx  可选 4× 动漫超分（ONNX，约 18 MB）
│  │  ├─ real-esrgan-manifest.json 超分模型来源、许可、SHA-256
│  │  └─ README.md                模型下载/离线放置说明
│  ├─ app/
│  │  ├─ main.py                  FastAPI：素材、检测、任务、结果、缓存、健康检查
│  │  ├─ config.py                配置/限制/保留期；读取 .env
│  │  ├─ jobs.py                  队列 worker、图片/视频任务、取消/重试、结果
│  │  ├─ inpaint.py               LaMa ONNX 推理、ROI、蒙版外扩、GPU/CPU provider 与 CUDA DLL 搜索
│  │  ├─ tracking.py              LK 仿射 + 多尺度 masked NCC 蒙版跟踪
│  │  ├─ detection.py             RapidOCR 候选 + 自动笔画级蒙版（top-hat/black-hat）
│  │  ├─ media.py                 探测/帧流/质量档、音轨复制或转码、字幕/章节/元数据保留
│  │  ├─ storage.py               本地临时存储与 24h 清理
│  │  └─ errors.py                可读错误类型
│  └─ data/                       运行时上传/结果/预览（默认 24h 过期；可清理）
├─ scripts/
│  ├─ setup.ps1 / setup.sh        创建 .venv、安装依赖、拉取并校验模型（CPU 默认）
│  ├─ setup-gpu.ps1               PowerShell 包装：setup.ps1 -Gpu（NVIDIA CUDA 13 运行时）
│  ├─ start.ps1 / start.sh        启动本地后端（前台）
│  ├─ fetch-model.ps1 / .sh       单独下载/校验模型
│  ├─ fetch_model.py              并行 HTTP Range 下载 + 固定大小/SHA-256 校验
│  ├─ upscale_image.py            可选：Real-ESRGAN 4× 动漫超分（分块+重叠融合）
│  └─ make_icons.py               生成原创扩展图标
├─ tests/
│  ├─ make_fixtures.py            纯程序合成素材（含半透明/动态/双音轨+字幕+章节增强 MKV）
│  ├─ run_acceptance.py           真实模型端到端验收（6 场景）+ 11 项健壮性检查
│  ├─ browser_smoke.py            Playwright 加载真实 MV3 扩展的 UI 全流程（29 步）
│  ├─ benchmark_inference.py      同一模型 CPU/GPU 温启动推理延迟对比
│  ├─ fixtures/                   合成素材、参考、蒙版、增强视频
│  └─ results/                    实际验收输出、报告、截图、导出文件、基准 JSON
├─ docs/
   ├─ ARCHITECTURE.md             数据流、算法、取消/安全/限制细节
   ├─ PRIVACY_TEMPLATE.md         隐私说明模板（分发前填写）
   ├─ TERMS_TEMPLATE.md           使用条款模板（分发前填写）
│  └─ screenshots/                浏览器实测截图（README 使用）
└─ outputs/                       本次用户图片的去水印/4× 输出（1× 与 4096×6144）
```

`.venv/`、`backend/models/*.onnx`、`backend/data/`、`tests/results/` 在 `.gitignore` 中；但当前交付目录已包含 `.venv`、两个权重与验收输出，开箱可运行。

## DSH Desktop 面板版（dshmarket 上架准备）

同一仓库根目录现在是可安装的 **DSH bundle**（包名 `dsh-watermark-ai`，当前 `0.2.0`，`engines.dsh` 为 `^0.3.0-rc.3`）：

- **安装/入口**：在 DSH Desktop 的插件管理里添加本地目录（或从 GitHub 仓库安装）后，左侧会新增 **去水印 AI** 面板。左侧图标 → 主面板 = DSH 原生 React 页面，不是 iframe。
- **功能（当前仅图片）**：选择或拖入 PNG / JPEG / WebP（≤4096 单边）→ 自动检测文字水印并生成可编辑蒙版（半透明/旋转尝试笔画级精修）→ 其他候选点击“加入蒙版” → 画刷、矩形、删除 / 橡皮、撤销 / 重做 / 清空 → 确认授权 → GPU/CPU LaMa 修复 → 原图 / 结果并列对比 → 自动返工最多 2 次（外扩 +2px）→ 导出原尺寸 PNG。视频请继续使用 Chrome / Edge 扩展或宿主工具。
- **后端依赖**：面板使用 `http://127.0.0.1:8765` 的本地 Watermark AI 后端。若仓库根部存在 `.venv` 与 `backend/models/lama_fp32.onnx`，`index.js` 会在插件加载时尝试自动启动 `backend/run_server.py`，并只管理它自己启动的进程；否则请在项目根运行 `scripts/setup-gpu.ps1`（或 `scripts/setup.ps1`）与 `scripts/start.ps1`。后端新增允许 `dsh-app://app` 与 loopback HTTP 来源（DSH 面板所在来源）的 CORS 校验；远程来源仍只接受显式 `WATERMARK_ALLOWED_ORIGINS`。
- **上架状态**：本地已安装到 DSH Desktop profile 并完成真实图片流程验证；公开仓库为 <https://github.com/flyx1412/dsh-watermark-ai>，已向 awesome-dsh-plugin 提交收录 PR [#24073](https://github.com/awesome-dsh-plugin/awesome-dsh-plugin/pull/24073)。PR 尚待仓库满 1 天后的自动复检与维护者合并；**合并前不算已上架**。详见 [docs/DSHMARKET_SUBMISSION.md](docs/DSHMARKET_SUBMISSION.md)。
- **限制**：DSH 版首版不做视频、不做 GIF/HEIC；自动检测对 Logo/叠加层只给候选，需要手动确认；复杂、半透明或大面积水印可能有残留。插件依赖本地 Python 环境，不会自动安装依赖或下载模型。

[![](https://img.shields.io/badge/powered_by-dsh-4D6BFE?style=flat-square&logo=deepseek&logoColor=white)](https://github.com/deepseek-ai/deepseek-harness)

## 安装、模型与启动

### 前置条件

- Windows 11（本次实测：Windows 11 10.0.26300，Python 3.12.14）或 macOS/Linux（脚本已提供，但本次未在 POSIX 实测）。
- Python 3.10+（`scripts/setup.ps1` 会优先找 `python`、`py -3`、DSH 自带 Python 或常见安装路径；也可 `-Python C:\Path\python.exe`）。
- Chrome / Edge 116+（扩展为纯静态 HTML/CSS/ES module，无构建步骤）。
- 首次安装依赖与权重需要网络；CPU 环境约需 1.5 GB 磁盘；**GPU 运行时额外约 1.2 GB**（NVIDIA pip wheels）。**不需要 API key，也不需要 `.env`。**
- GPU：Windows 11 + NVIDIA 显卡 + 较新的驱动（本次 RTX 4060 Laptop，驱动 616.56 / CUDA UMD 13.4）。本项目 GPU 运行时是 **NVIDIA CUDA 13**，不需要单独安装 CUDA Toolkit，pip wheels 提供用户态 DLL。AMD/Intel GPU 的 DirectML 路径曾试过 `onnxruntime-directml 1.24.4`，在本 LaMa 模型的 MatMul 节点上运行失败，因此**未作为交付路径**，这些显卡请用 CPU。

### Windows：安装 / 启动（CPU 或 GPU）

在项目根目录打开 PowerShell。**CPU（默认，适用于任何机器）**：

```powershell
cd "D:\大肥鱼\DeepSeek  QQ\watermark-ai"
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

**NVIDIA GPU 加速（推荐有 NVIDIA 显卡的 Windows 机器）**：

```powershell
cd "D:\大肥鱼\DeepSeek  QQ\watermark-ai"
powershell -ExecutionPolicy Bypass -File scripts\setup-gpu.ps1
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

> 当前交付目录的 `.venv` **已安装并实测 GPU 运行时**，只需直接运行 `scripts\start.ps1`。`setup-gpu.ps1` 等价于 `setup.ps1 -Gpu`；如果重新运行不带 `-Gpu` 的 `setup.ps1`，会切回 CPU 运行时。脚本会先装通用依赖，卸载所有冲突的 onnxruntime 分发，再用 `--no-deps` 只安装所选运行时，避免 RapidOCR 的 CPU 依赖覆盖 GPU 文件。

- `setup.ps1` 会创建 `.venv`，从阿里云 / 腾讯云 / 华为云 / 官方 PyPI 依次尝试安装 `backend/requirements.txt` 通用依赖及运行时（`requirements-cpu.txt` 或 `requirements-gpu.txt`），然后调用 `scripts/fetch_model.py` 下载并校验 LaMa 权重（约 208 MB，并行 Range 加速；已缓存时秒过）。`-SkipModel` 跳过权重，`-PipIndex https://mirror/simple` 指定镜像。
- 如果镜像下载大 wheel 卡住，可用 `-PipIndex https://mirrors.cloud.tencent.com/pypi/simple`（本次 Tencent 镜像约 20MB/s，Aliyun 首次尝试曾停在 0 字节；脚本本身会依次尝试镜像）。
- `start.ps1` 前台启动后端并打印地址/数据目录/模型路径；默认 `http://127.0.0.1:8765`。**保持这个终端窗口开启**。Ctrl+C 停止。启动后 `/api/health` 的 `model.providers` 会显示实际 provider；当前 GPU 环境为 `["CUDAExecutionProvider","CPUExecutionProvider"]`。
- 扩展顶部绿色徽标会显示 `GPU (CUDA)` 或 `CPU`。如果请求了 GPU 但实际回退 CPU，后端 `model.providerWarning` 和扩展告警会给出原因（通常是 CUDA/cuDNN DLL 缺失或驱动不匹配）。
- 缺少模型时后端仍会启动，但 `/api/health` 返回 `status: degraded`，扩展页面顶部显示可操作提示：运行 `scripts\fetch-model.ps1`（或 `scripts\setup.ps1`）后点“重新检查”。权重大小或 SHA-256 不匹配同样会被拒绝并提示。依赖缺失时 `start.ps1` 会提示先运行 `setup.ps1`，扩展会显示“无法连接处理后端”及启动命令。

### macOS / Linux

```bash
cd /path/to/watermark-ai
bash scripts/setup.sh
bash scripts/start.sh
```

`setup.sh` 安装通用依赖 + CPU 运行时（`requirements-cpu.txt`）；`start.sh` 启动。POSIX 脚本未在本次 Windows 环境实测。Linux 如缺 `venv` 或图形库，请按系统提示安装 `python3-venv` 等；`opencv-python` 需要系统图形库时也可自行改装 headless 构建（RapidOCR 依赖声明为 `opencv-python`）。Linux 的 NVIDIA GPU 运行时未实测：可在自建环境安装 `onnxruntime-gpu==1.32.0` 与对应 CUDA/cuDNN 系统库，并设 `WATERMARK_DEVICE=auto`；Windows 上已验证的 pip-wheel 路径不保证在 Linux 可用。

### 加载扩展（Chrome / Edge）

1. 打开 `edge://extensions` 或 `chrome://extensions`，开启右上角“开发人员模式 / Developer mode”。
2. 点击“加载已解压的扩展 / Load unpacked”，选择项目中的 **`extension`** 文件夹（不是项目根目录）。
3. 可在扩展菜单把它固定到工具栏，点击图标 → 在新标签页打开“去水印 AI”。页面顶部的绿色徽标应显示 `后端就绪 · LaMa 已加载 · GPU (CUDA) · 本地处理`（CPU 环境显示 `CPU`）。
4. 若徽标不是绿色：先确认 `scripts\start.ps1` 窗口仍在运行；点“重新检查”；再按顶部/README 提示处理缺失依赖或权重。若徽标显示 CPU 而你想用 GPU，运行 `scripts\setup-gpu.ps1` 后重启后端和刷新页面。

> 当前 Edge 159 的品牌构建限制命令行侧载扩展，所以本次浏览器自动化使用 Playwright 自带的 Chromium 160（真实加载 unpacked MV3 扩展，`chrome-extension://…` 页面）。手动加载请按上面步骤在浏览器界面操作。

### 模型配置 / 手动下载 / 离线

| 项目 | 值 |
| --- | --- |
| 模型 | LaMa big-lama，固定 512×512 ONNX，fp32 |
| 文件 | `backend/models/lama_fp32.onnx` |
| 大小 | 208,044,816 字节 |
| SHA-256 | `1faef5301d78db7dda502fe59966957ec4b79dd64e16f03ed96913c7a4eb68d6` |
| 来源 | https://huggingface.co/Carve/LaMa-ONNX （镜像：https://hf-mirror.com/Carve/LaMa-ONNX/resolve/main/lama_fp32.onnx） |
| 原模型 | https://github.com/advimman/lama （Samsung Research，big-lama） |
| 许可证 | **Apache-2.0**（模型卡元数据 + 原仓库） |
| 本项目的修改 | 无；直接使用 Carve 导出的文件（输出为 `output` RGB float32 0..255，输入 image float32 RGB 0..1 + mask 1=hole） |

```powershell
# 仅下载/校验模型（在 scripts\setup.ps1 已自动执行）
powershell -ExecutionPolicy Bypass -File scripts\fetch-model.ps1
# 指定可达镜像、并行数（默认 12 路 × 4MiB Range）
.\.venv\Scripts\python.exe scripts\fetch_model.py --url https://your-mirror/lama_fp32.onnx --workers 12
# 离线：把已验证文件放到 backend/models/lama_fp32.onnx，或写 .env: WATERMARK_MODEL_PATH=绝对路径
```

下载脚本验证大小和 SHA-256 后才原子替换目标文件；镜像不通时自动尝试下一个。已下载文件位于 `backend/models/`，可直接离线拷贝。

### 后端配置（.env）

`Copy-Item .env.example .env` 后按需修改；全部变量见 [.env.example](.env.example)。最常用：

```dotenv
WATERMARK_HOST=127.0.0.1        # 默认仅本机；不要直接暴露公网
WATERMARK_PORT=8765             # 改端口需在扩展“后端设置”里填新地址（会按 origin 请求可选权限）
WATERMARK_DATA_DIR=...          # 默认 backend/data
WATERMARK_RETENTION_HOURS=24
WATERMARK_MODEL_PATH=...        # 默认 backend/models/lama_fp32.onnx
WATERMARK_DEVICE=auto           # auto / cpu / cuda / dml；本机实测实际 provider 为 CUDAExecutionProvider + CPUExecutionProvider
WATERMARK_THREADS=0             # 0 = 交给 ONNX Runtime
WATERMARK_ALLOWED_ORIGINS=      # 额外的浏览器 Origin 白名单（逗号分隔）；不要写 *
# 其余：WATERMARK_FFMPEG、限制、最大 MB 等
```

**远程 / 自建 GPU 后端（可选）**：把同一个 `backend` 部署到有 NVIDIA GPU 的机器，并按该系统的要求安装 `onnxruntime-gpu` + 匹配的 CUDA/cuDNN（本项目只在 Windows 11 + RTX 4060 Laptop 上实测了 CUDA 13 pip-wheel 路径；Linux/其他 GPU 未实测）。代码按 `CUDA → DirectML → CPU` 的可用 provider 自动选择；`WATERMARK_DEVICE=cpu` 可强制 CPU。在服务器设 `WATERMARK_HOST=0.0.0.0`，**自己加 TLS/反向代理/认证/防火墙**；扩展默认只放行本机与 extension origin，后端 `WATERMARK_ALLOWED_ORIGINS` 可按需加入扩展 origin（Chrome 扩展 origin 形如 `chrome-extension://<id>`，Edge 相同 scheme；默认无需配置）。在扩展“后端设置”输入 `https://your-gpu-host:port`，保存时会请求该 origin 的可选权限并出现醒目红色远程警告，提示素材会上传到该服务器、由运营者决定用途与保留期限。本项目不运营官方远程服务，也不内置账号/API key 系统；不要把无认证的后端直接暴露到不可信网络。

## 使用教程

### 图片

1. 在“图片去水印”标签点“选择图片”或把 PNG/JPEG/WebP 拖入。图片显示在画布上，右侧显示像素尺寸/格式/大小。
2. 点“自动检测并精修水印蒙版”：
   - OCR 文字候选会自动生成**像素级蒙版**：半透明、低对比、旋转文字走**笔画级精修**（候选列表会标“笔画精修 · 已加入”）；高对比不透明文字使用“紧贴文字框 · 已加入”（这是保稳策略，避免高亮文字只被掏空边缘）；
   - Logo / 叠加层候选只列在下方，需逐个点“加入蒙版”确认——启发式可能把太阳、产品等场景物误检为候选，请检查并删除误检。
   - “蒙版来源”徽标显示“自动 · 笔画精修”/“自动优先”/“手动精修中”。
3. 可选手动编辑：`画刷`、`矩形`、`删除 / 橡皮`、`撤销`/`重做`/`清空蒙版`。一旦用画刷/橡皮/矩形实际改了蒙版，就进入“手动精修模式”（不会再显示自动返工）。也可直接点击“手动画 / 精修蒙版”按钮进入手动模式。
4. 勾选授权确认，按需调整“蒙版外扩”（0–12 px，默认 2）。点击 **AI 去水印**。
5. 结果出来后，右侧出现**“自动返工”与“手动精修蒙版”**：
   - “自动返工”最多 2 次，每次把蒙版外扩增加 2px（2→4→6）后重新处理，用于清理残留毛边；初始尝试 + 2 次自动返工合计 3 次自动结果。
   - 第 2 次自动返工完成后，自动模式停止并切换到“手动精修中”：请用画刷/矩形/橡皮修改蒙版，再点 AI 去水印。想更早手动也可以随时点“手动精修蒙版”。手动模式不会重复自动返工，避免原地循环。
   - 这是“先自动”，不是强迫手动；若第一次结果满意，直接导出即可。
6. 页面下方是**原图 / 处理后滑块对比**；点击“导出处理结果”下载原分辨率 PNG。原文件从不被改写；结果只存后端临时缓存。

### 视频

1. 切到“视频去水印”标签并选择/拖入 MP4/WebM/MOV（不支持或超过 60 秒 / 1080p 会立即给出原因）。
2. 加载后显示首帧、时长/分辨率/帧率/音轨/帧数。**把时间轴放在 0.00 秒**（初始位置），用矩形或画刷画住移动水印的初始区域；修改会自动保存为第 0 帧关键帧。
3. 可播放预览、拖时间轴、上一帧/下一帧。后续帧如果自动跟踪失准：暂停在出问题的帧 → 清空/擦掉旧蒙版 → 按该帧实际位置和形状重画 → 点击“将当前蒙版保存为修正关键帧”。处理时后端会在关键帧之间重新跟踪（最多 16 个关键帧）。
4. 选择视频输出质量：`快速 / 较小文件`（CRF 22, veryfast）、`平衡`（CRF 18, medium，默认）或 `高画质`（CRF 14, slow）。再勾选授权确认 → “AI 去水印（逐帧跟踪修复）”。处理期间可**取消**；失败或被取消后按“重试”用相同请求重新提交。取消/失败后的“重试”不算返工次数；同样提供自动返工（最多 2 次）、到上限转手动精修。
5. 完成后下方并列显示“原视频（含水印）”和“去水印结果”播放器（可直接播放），并显示实际输出分辨率/帧率/时长/帧数、质量档、音轨（复制/转 AAC 的数量）、文本字幕/章节、跟踪置信度。点“导出处理结果”下载 MP4。
6. MP4 输出会保留全部音轨、可转换的文本字幕、章节和全局元数据；源视频是 MKV/MOV 等也可处理，输出固定为 MP4。位图字幕（PGS/DVD 等）无法转为 mov_text，会跳过并在结果中列出；字幕字体/特效、附件、额外数据轨、HDR/10bit、VFR 时间基尚不保留（详见限制）。

快捷键/操作注意：画布用鼠标拖拽/触摸笔输入；笔刷大小以源像素计，缩放后按比例映射；矩形以松开鼠标时的位置为准。

### 可选：插画 4× AI 超分（离线脚本，不在扩展 UI 内）

水印修复本身不放大图片；如要把已经去水印的插画放大 4×，可用 Real-ESRGAN 的动漫专用 6-block ONNX 模型：

```powershell
.\.venv\Scripts\python.exe scripts\upscale_image.py `
  --input outputs\watermark_removed_1024x1536.png `
  --output outputs\watermark_removed_4x_4096x6144.png `
  --jpeg outputs\watermark_removed_4x_4096x6144.jpg
```

- 模型文件 `backend/models/RealESRGAN_x4plus_anime_6B.onnx`（17,906,556 字节；来源/许可/SHA 见 `backend/models/real-esrgan-manifest.json`）。权重源自 Real-ESRGAN x4plus anime 6B（BSD-3-Clause），ONNX 转换版取自 `deepghs/imgutils-models`（仓库元数据 MIT）。不是 LaMa 的替代，也不参与接口/任务队列，扩展中目前没有超分按钮。
- 速度/质量：256px 分块、64px 重叠、48px 实际邻域上下文、双轴互补线性权重融合（避免硬切缝）；GPU 上 1024×1536→4096×6144（40 tiles）实测约 14–17 s（含模型加载）。
- 边界：AI 超分是**生成/锐化细节**，不是找回原画师原始像素；可能改变发丝、花瓣、线条粗细或产生风格化纹理。本函数只针对插画/动漫效果调优，不保证照片/文字/人脸效果；超分后如再编辑水印，请基于原分辨率 PNG 重新做，而不是在放大图上重新生成。

## 实际执行的验收命令与真实结果

环境：Windows 11（`Windows-11-10.0.26300-SP0`），Python 3.12.14，NVIDIA GeForce RTX 4060 Laptop 8GB，`onnxruntime-gpu 1.32.0`，本次完整验收实际 provider 为 `CUDAExecutionProvider` → `CPUExecutionProvider`。所有素材为 `tests/make_fixtures.py` 程序合成，无外部图片/视频/字体图库（字体仅用系统 Arial / Pillow 默认）。同一模型也单独用 `WATERMARK_DEVICE=cpu` 做过基准与历史 CPU 验收。

安装/启动脚本实际执行：`scripts\\setup.ps1 -SkipModel`（CPU 模式）与 `scripts\\setup-gpu.ps1 -SkipModel`（GPU 模式）均退出码 0；GPU 模式最终只保留 `onnxruntime-gpu` 分发（不是两个 onnxruntime 混装）。`scripts\\start.ps1` 启动后 `GET /api/health` 返回 `status=ok`、`model.ready=true`、`ffmpeg.available=true`；GPU 验收记录 `model.accelerator=GPU (CUDA)`。`scripts\\fetch_model.py` 实际下载 208,044,816 字节并 SHA-256 校验通过。四个 `.ps1` 文件保存为 UTF-8 with BOM，以兼容 Windows PowerShell 5.1 的中文解析。

### 1) 后端 + 真实 LaMa 的六个场景与健壮性

在项目根目录实际执行：

```powershell
.\.venv\Scripts\python.exe tests\make_fixtures.py
.\.venv\Scripts\python.exe tests\run_acceptance.py
```

`run_acceptance.py` 自动启动自己的 uvicorn（随机空闲端口），上传、检测、提交任务、下载结果，并对像素指标与音轨/帧数做断言。最终报告在 [`tests/results/acceptance-report.json`](tests/results/acceptance-report.json)，返回码 0（**全部通过**）。

| 场景 | 实测处理耗时（GPU） | 蒙版内 MAE（处理前→后，相对干净参考） | 蒙版内 PSNR（前→后） | 其他真实结果 |
| --- | --- | --- | --- | --- |
| 图片文字水印（960×540） | 1.084 s | **68.410 → 1.101** | 7.733 → **44.743 dB** | 蒙版外改动像素 **0**；自动检测识别 `DEMOWATERMARK`（0.992）；高对比文字自动使用紧贴 OCR 框 |
| 图片 Logo 水印（960×540） | 0.252 s | **33.470 → 1.515** | 12.014 → **42.339 dB** | 蒙版外改动像素 **0**；自动检测 OCR 找到 `NOVA`/`WATERMARKSTUDIO`；图标部分由手动整框覆盖（见限制） |
| 图片半透明水印（960×540，手动精确蒙版） | 0.349 s | **35.568 → 1.235** | 16.025 → **42.083 dB** | 蒙版外改动像素 **0**；使用**精修笔画蒙版**（等效于用户手动修正），验证手动兜底路径 |
| 视频动态水印（480×270，12fps，1.5s，18 帧；移动 + 0.92→1.08 缩放） | **5.284 s** | **94.407 → 3.895**（帧均；最大 8.480） | 蒙版内相对干净参考均值 30.298，最小 21.945 dB | 输出 18/18 帧，480×270，12fps，1.5s，H.264/AAC；蒙版外相对干净参考 PSNR 均值 36.987（最小 36.838）；相邻帧运动误差 2.143；跟踪策略 `keyframe×1 + lk-affine×17`，平均置信度 **0.996**，最低 0.971，无低置信度帧；3 个抽样帧 OCR 未再检出 `LIVE/DEMO` 水印文字 |
| **图片半透明/旋转水印自动蒙版**（NO 手动编辑，直接用 `/detect` 返回的 `autoMaskDataUrl` 提交） | 0.291 s | 自动蒙版内 **41.567 → 3.016**（相对干净参考） | 15.267 → 26.878 dB；**整图 PSNR 39.383 dB** | 自动蒙版与真值笔画蒙版 **IoU 0.7867**、召回 0.8088、精确率 0.9665；3 个 OCR 文字候选全部走 `stroke-tophat`（旋转角度 −22.6°/−22.5°）；蒙版覆盖全图 5.103%；蒙版外改动像素 **0**；自动蒙版 area=26452 px（旧粗框约 32% 全图） |
| **视频输出增强**（同一 18 帧，输入 MKV：AAC + PCM 双音轨、SubRip 字幕、2 章节、全局元数据；质量 `high`） | **5.271 s** | **94.407 → 3.903**（帧均；最大 8.479） | — | 输出 2 条 AAC 音轨（原 AAC **流复制 1 条**，PCM 转 AAC 1 条，语言 eng/zho 保留）；1 条 SubRip 字幕转为 `mov_text`（中文 zho）；2 个章节 + 全局 title 元数据保留；18/18 帧，480×270，12fps，1.5s；`videoEncoder={codec:libx264,preset:slow,crf:14,pixelFormat:yuv420p}` |

\* 处理耗时是当次完整测试环境实测（Windows 上共享 RTX 4060 Laptop 同时有桌面负载，GPU 速度会有波动）。同机、同模型、同 `image_text` ROI 的温启动推理基准：**CPU 平均 1.9513 s/次（1.9337–1.9727）→ GPU 平均 0.2489 s/次（0.2435–0.2505）= 约 7.8× 加速**；结果在 `tests/results/benchmark-cpu.json`、`benchmark-cuda.json`。GPU 完整 18 帧视频最终验收 5.271–5.284s（多次 GPU 验收 5.09–5.28s），而 CPU 历史验收同视频约 43.5–116.4s。以报告原始 JSON 为准。

其他实测：
- 取消：在视频任务 `running`、进度 9.17% 时调用取消，本次 **0.41 s** 后状态变为 `cancelled`（GPU 快，取消很快落到帧边界），无残留结果文件；随后用相同请求**重试**成功（最终结果即上表视频）。此前 CPU 运行取消延迟 2.47–2.66s。
- 健壮性：**11/11 通过**（详见报告）——未授权确认 403；不支持扩展名 415；损坏 PNG 可读 400；4097×16 图片被明确拒绝 400；空蒙版 400；视频缺 0 秒初始蒙版 400；未知 `quality` 参数 400；61 秒视频被明确拒绝 400；1922×108 超 1080p 被明确拒绝 400；未知任务 404；以上异常后 `/api/health` 仍 `status=ok`、模型 ready。
- 自动候选检测在各场景输入上分别返回：文字图 3 个候选（1 个 OCR 文字 + 2 个场景误报的叠加层候选，仅建议不自动应用）；Logo 图 3 个（2 个文字 OCR + 1 个 Logo 框）；半透明图 9 个（3 个文字 OCR + 6 个叠加层候选）；视频首帧 3 个（1 个文字 + 2 个叠加层候选）。**自动检测不是 100% 准确**：文字候选的自动蒙版在低对比/旋转时走笔画精修、高对比时用紧贴框，其余候选需手动确认；误检仍可能发生。
- 自动蒙版只对 `confidence >= 0.45` 的文字候选生效；低置信文字候选标“置信度低 · 未加入”。高对比（p99.5 ≥ 150）文字使用紧贴 OCR 框是刻意保稳策略：测试发现对粗体白字做 high-pass 只覆盖笔画边缘与高光，反而残留阴影，所以没有强行“全自动笔画化”。

### 2) 浏览器扩展 UI 全流程（真实加载 MV3 扩展）

```powershell
# 仅首次需要：测试依赖与浏览器
.\.venv\Scripts\python.exe -m pip install -r backend\requirements-dev.txt
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe tests\browser_smoke.py
```

结果：**29/29 步通过**，`tests/results/browser-smoke-report.json`，返回码 0；页面无未捕获 JS 异常，控制台 0 个 error。本次浏览器后端运行在 GPU (CUDA)，扩展顶部徽标显示 `后端就绪 · LaMa 已加载 · GPU (CUDA) · 本地处理`。实际步骤摘要：
- 加载 unpacked MV3 扩展并注册 service worker（`chrome-extension://kpand…/background.js`），`app.html?test=1` 正常，标签切换。
- 上传 `image_text.png` → 点自动检测（真实 OCR 0.992，高对比文字使用紧贴框）→ AI 去水印 → 对比图加载 → 导出 `image_text-no-watermark.png`（960×540）。
- 上传 `image_logo.png` → 鼠标矩形 → 撤销/重做（蒙版采样像素 9177 恢复）→ 橡皮（9177→7399）→ 撤销恢复 → 修复完成；**因为手动编辑过，自动进入“手动精修模式”，不显示自动返工**，只显示手动修改指引。
- 上传 `image_translucent.png` → 自动检测：`autoMaskMeta={appliedText:3, strokeRefined:3, boxFallback:0, areaPixels:26452}`，徽标 `自动 · 笔画精修`，3 个文字候选项均为“笔画精修 · 已加入” → 勾选授权并处理 → 出现“自动返工（剩 2 次）”和“手动精修蒙版”。
- 第 1 次点自动返工：`autoReworkCount=1`，payload 外扩 `dilate 2→4`；第 2 次：`autoReworkCount=2`，`dilate 4→6`；第 2 次完成时 UI 自动切换 `manualMode=true`、徽标 `手动精修中`、自动返工按钮隐藏、手动精修按钮可见，提示“自动返工已用完（2 次）…”。再点“回到画布继续手动精修”可回到画布。
- 上传 `video_dynamic.mp4` → `videoPlayable=True` → 0 秒矩形写入关键帧 → 下一帧蒙版空、上一帧恢复 → 当前帧候选检测 → 选择高质量 `quality=high` 并提交 → 进度到逐帧修复时点“取消”并出现重试 → 点“重试”完成 18 帧，平均跟踪置信度 0.996 → 原视频/结果两个播放器 → 导出 `video_dynamic-no-watermark.mp4`（480×270、1.5s、12fps、音轨存在，质量 high、CRF 14）通过 FFmpeg 探测复核。

浏览器实测截图见 [docs/screenshots/](docs/screenshots/) 与 `tests/results/browser_08_translucent_auto_mask.png`、`browser_09_manual_escalation.png`（新增自动蒙版与返工升级界面）。`browser_smoke.py` 通过 `app.html?test=1` 的测试钩子读取内部状态；不带该参数时没有该全局对象，不影响正常使用。

### 失败项 / 调试中曾失败并已修复的问题（如实记录）

1. **半透明水印旧版验收失败（已用新自动精修 + 手动兜底解决）**：最开始用 OCR 框的粗旋转外接矩形作为蒙版，蒙版覆盖整图 32.46%，背景 MAE 只从 6.681 降到 6.527（PSNR 23.287→27.891），断言失败且窗户线条/山坡被抹平。随后用精细笔画蒙版验证了手动兜底路径；本次新增**自动笔画精修**：`/detect` 返回像素级 `autoMaskDataUrl`，3 个旋转半透明候选全部 `stroke-tophat`，自动蒙版 IoU 0.7867，直接提交得到蒙版内 MAE 41.567→3.016、整图 PSNR 39.383 dB、蒙版外 0 改动，`image_translucent_auto` 场景通过。仍然保留手动选项和返工升级，因为自动蒙版不是完美（≈0.79 IoU，复杂图片仍可能涂抹/残留）。
2. **动态跟踪器初版数值不稳定（已修复）**：初版 `masked NCC` 用 float32 直接算 `sum(x²)-sum(x)²/n` 方差，近似常量区域出现抵消误差，选到错误位置，与真值框 IoU 均值仅 0.056；改为按帧标准化特征、对低方差 patch 判为无效相关，并在高置信度时优先使用 LK 仿射后，17 个动态帧 IoU 均值 0.9934（最小 0.9903），跟踪平均置信度 0.996。
3. **GPU 首次尝试 DirectML 失败（已换 CUDA 并验证）**：先装 `onnxruntime-directml 1.24.4`，`DmlExecutionProvider` 能创建会话，但运行 LaMa 的 FFC `MatMul_5` 节点报 non-zero status（`E:\_work\...MLOperatorAuthorImpl.cpp`），多次关闭 mem pattern 仍失败；于是卸载 DirectML，改装 `onnxruntime-gpu 1.32.0` 并安装 CUDA 13 的 NVIDIA pip wheels。缺 `cublasLt64_13.dll` 时 ORT 曾回退 CPU；在 `inpaint.py` 增加对 `site-packages/nvidia/**/*.dll` 所在目录的 DLL 搜索路径准备后，实际 `session.get_providers()` 返回 `CUDAExecutionProvider`，完成全部 GPU 验收。DirectML 路径不作为交付承诺。
4. **GPU 文件被 RapidOCR 的 CPU 依赖覆盖（已修复安装脚本）**：RapidOCR 依赖 `onnxruntime` 分发；一次 `setup-gpu.ps1` 安装时 pip 又拉入 CPU wheel，把共享的 `onnxruntime/` 目录覆盖成 CPU provider。修复后的 `setup.ps1` 分两阶段：先装通用依赖，再卸载 `onnxruntime`/`onnxruntime-gpu`/`onnxruntime-directml`，最后 `--no-deps` 安装所选运行时；再次运行 `setup-gpu.ps1 -SkipModel` 后只剩 `onnxruntime-gpu 1.32.0`，`get_available_providers()` 为 `[TensorrtExecutionProvider, CUDAExecutionProvider, CPUExecutionProvider]`，真实会话使用 CUDA。
5. **其他已修 UI 缺陷**：视频加载后 `stageLoading` 覆盖层未隐藏导致等待超时；取消按钮初始禁用/候选按钮检测后保持禁用；视频返工/手动模式按钮状态（已加入 UI 测试）；自动蒙版加载后 undo 快照与叠加（已加入 UI 测试）。最终一轮 `run_acceptance.py`（6 场景 + 11 健壮性）与 `browser_smoke.py`（29 步）均为 0 失败；以上是开发/首测中真实出现过的失败和处理结果，不是最终失败。

## 性能、CPU / GPU / 远程回退

- **模型输入固定 512×512**。图片按水印外接框周围裁剪 ROI 后推理；视频每帧都推理（不跳帧，以免丢跟踪）。
- **实测 GPU（当前环境）**：RTX 4060 Laptop 8GB，驱动 616.56 / CUDA UMD 13.4，`onnxruntime-gpu 1.32.0` + CUDA 13 pip wheels。`session.get_providers()` 为 `[CUDAExecutionProvider, CPUExecutionProvider]`，`model.accelerator=GPU (CUDA)`；`tests/benchmark_inference.py` 温启动 5 次：GPU 平均 0.2489 s/次（0.2435–0.2505）vs CPU 平均 1.9513 s/次（1.9337–1.9727），约 **7.8×**。完整 18 帧 GPU 验收 5.09–5.28s（最终 5.284s）。
- **CPU 回退**：`onnxruntime` CPU wheel 仍可独立安装（`scripts\setup.ps1` 默认）；`WATERMARK_DEVICE=cpu` 可强制 CPU（即使装了 GPU wheel 也可用于排错/对照）。CPU 路径功能完整；历史验收：单张 960×540 2–11.5s，18 帧视频 43.5–116.4s，受 CPU 负载影响明显。按 CPU 单帧约 2s 估算，1080p/60 秒/3600 帧上机器小时级别；未整段回归。
- **GPU 下最大规格**：按 512 输入 LaMa 约 0.25s/帧粗算，1080p/60s 的 3600 帧推理约 15 分钟量级，加解码/编码/跟踪/ROI 变化的额外开销可能更高（十几到数十分钟），**此上限组合没有整段回归**，代码不自动降分辨率/丢帧。长视频建议分段或使用更强 GPU。
- **GPU 安装/诊断**：`scripts\setup-gpu.ps1`；它安装 `onnxruntime-gpu==1.32.0`、`nvidia-cublas==13.11.0.59`、`nvidia-cudnn-cu13==9.29.0.40`、`nvidia-cuda-runtime==13.5.76`、`nvidia-cuda-nvrtc==13.5.79`。`inpaint.py` 在导入 onnxruntime 前把 `site-packages/nvidia/**/*.dll` 所在目录加入 Windows DLL 搜索路径（本机目录是 `nvidia/cu13/bin/x86_64` 与 `nvidia/cudnn/bin`），避免 `cublasLt64_13.dll` 缺失导致静默回退 CPU。若实际回退，`/api/health` 的 `model.providerWarning` 与 UI 告警会说明。
- **DirectML 不支持为交付路径**：曾实测 `onnxruntime-directml 1.24.4`，LaMa 的 FFC MatMul 节点运行失败；AMD/Intel GPU 目前请用 CPU。`TensorrtExecutionProvider` 出现在 ORT 可用列表但本项目未安装 TensorRT 库、未使用。
- **远程后端回退**：同一仓库的 backend 可部署到 Linux/GPU 服务器（见 `.env.example`、`WATERMARK_HOST/PORT`），扩展“后端设置”指向它；上传内容与隐私责任按隐私说明第 4 节。无内置认证，需自行在反代层保护。未在真实远端环境测试；Linux CUDA 运行时也未实测。
- 运行内存/延迟与素材大小、ROI 尺寸、帧数、GPU/CPU 负载相关；错误/超时会返回可读信息，不会崩溃或伪造成功。

## 已知限制与未完成项

- **语义上的能力有限**：LaMa 是通用图像修复（inpainting），对简单/渐变/规则纹理背景效果好；大面积水印覆盖人脸、复杂纹理、文字或需要生成全新结构时会涂抹/模糊。它不会“恢复出原始被遮挡内容”。
- **自动检测与自动笔画蒙版不是完美**：非文字 Logo/半透明区域候选仍可能漏检或误检。半透明/旋转文字现在会自动生成笔画级蒙版（合成场景 IoU 0.7867），但自动蒙版质量低于手工精修（同场景手工 mask IoU≈0.97、整图 PSNR 53.3 vs 自动 39.4 dB），复杂图片可能残留浅色边缘/阴影或被误抠背景。因此保留“自动返工最多 2 次 → 手动精修”，手动画刷/橡皮可用于最终修正。高对比粗体白字 auto 路径刻意用紧贴 OCR 框（笔画 high-pass 会漏掉阴影像素，并不更好）。
- **视频动态跟踪是外观层**：LK 仿射（旋转/缩放/平移）优先，模板匹配备份；没有训练的视频对象分割/光流生成模型。严重遮挡、快速非刚性形变（形状改变超出仿射）、画面切换、叠在多纹理背景上的低对比水印可能失跟或闪烁。应用会报告低置信度帧，需用户添加修正关键帧重试。测试仅覆盖合成的平移+缩放动态水印（18 帧、单前景、简单背景），未覆盖真实世界复杂视频。
- **视频输出增强的边界**：视频画面仍重新编码为 H.264（可选 fast/balanced/high），音轨中 MP4 兼容编码（AAC/MP3/ALAC/AC3/EAC3）流复制，其余转码 AAC；文本字幕（SRT/ASS/WebVTT 等）转 `mov_text`，但字体样式/特效、位图字幕（PGS/DVD/DVB）、附件/字体、额外数据轨、3D/alpha、HDR/10bit、多视角等不支持或会跳过（位图字幕会在结果 `subtitlesSkipped` 列出）。章节/全局元数据的合成双音轨+字幕测试通过；不同容器/源编码/异常轨道仍可能跳过或转码，需看结果 `audioTracks/subtitleTracks`。VFR 时间基仍不保留（按检测到的恒定帧率输出，VFR 可能时移）；旋转/特殊色彩元数据未逐一验证。未做音频水印去除。
- **输入限制**：静态图片仅 PNG/JPEG/WebP（不支持动图/HEIC/TIFF/BMP；BMP/TIFF 等虽可能被 Pillow 打开但会在 `image_info` 被格式白名单拒绝）；视频支持 MP4/WebM/MOV 及 FFmpeg 可解码的扩展名，但其他容器未测试。超限明确拒绝，不做分片/自动缩放。最大 60s/1080p/3600 帧的全尺寸端到端回归未跑。
- **运行环境**：Windows 11 + Python 3.12.14 + RTX 4060 Laptop 8GB + NVIDIA CUDA 13 实测（GPU/CPU 两条路径都跑过基准；最终完整验收在 GPU）。macOS/Linux shell 脚本、AMD/Intel GPU、Linux CUDA、TensorRT、其他 NVIDIA 型号/驱动、真实远程后端、Chrome/Edge 最新商店版本均未逐一手动验证。浏览器 UI 实测用 Playwright 自带 Chromium 160 headless；Edge 159 只探测到命令行扩展侧载不生效，未手动点测。生产浏览器环境需你按 README 手动加载确认。
- **GPU 安装代价/许可**：NVIDIA CUDA/cuDNN pip wheels 约 1.2 GB，并受 NVIDIA 各自的许可协议约束；`onnxruntime-gpu` 为 MIT。若只使用本地 CPU，不需安装这些包。详细见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 与 `backend/requirements-gpu.txt`。
- **UI 视觉**：截图已核验主要页面与导出结果；小屏/深色模式/高 DPI 未逐一测试；建议自用前检查。
- **法律模板**：`extension/legal/privacy.html`、`terms.html`、`docs/*_TEMPLATE.md` 含 `[分发者名称]` 等占位符，**对外分发前必须填写并审阅**。本项目不提供法律意见。
- **模型/依赖**：LaMa 权重和组件许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)；FFmpeg 为 GPLv3 独立可执行文件，若连二进制一起再分发请自行履行 GPL 义务或改为安装时从包源获取。RapidOCR 的本地模型精度有限。未实现模型签名校验（只有大小+SHA-256 固定的自检，防错下载而非防篡改的签名）。
- **未实现的功能**：专用自动水印分割模型、自适应/可学习的笔画蒙版精修、自动重构 VFR 时间基、视频跟踪期实时叠加、分段并行/批处理、GPU 批量推理、远程认证与配额、安装程序/商店打包、多语言 UI（中文首版）。这些不影响本次交付与验收，但属于后续可迭代项。

## API 摘要（本地）

服务启动后可在 `http://127.0.0.1:8765/docs` 看交互文档。主要端点：

| 方法路径 | 说明 |
| --- | --- |
| `GET /api/health` | 模型/FFmpeg/limits/能力状态；`model.providers/accelerator/providerWarning` 表示实际 GPU/CPU；缺权重时返回可操作的中文 `message` |
| `POST /api/assets` | multipart `file` 上传；校验类型/尺寸/时长并返回素材元数据与 id |
| `POST /api/assets/{id}/detect` | body `{time?}`；返回候选文字/叠加层框、**`autoMaskDataUrl`（全帧透明底白色像素级 auto 蒙版，可直接作为蒙版提交）**、`autoMaskMeta`；candidate 带 `angle/polygon/refined/refineMode`。仅文字候选自动加入；heuristic 候选仍只是建议 |
| `GET /api/assets/{id}/frame?time=秒` | 视频帧 JPEG（浏览器不能直接解码时的预览回退） |
| `POST /api/jobs` | `{kind, assetId, attestation:true, dilate, maskDataUrl | keyframes:[{time,maskDataUrl}], quality?}`；视频 `quality` 为 `fast|balanced|high`（默认 balanced）。返回 queued job |
| `GET /api/jobs/{id}` | 状态、进度、消息、error、result（含 tracking 统计；视频含 `quality/videoEncoder/audioTracks/audioTrackCount/audioCopiedTracks/audioTranscodedTracks/subtitleTracks/subtitlesSkipped/chapterCount/metadataCopied`） |
| `POST /api/jobs/{id}/cancel` | 请求取消 |
| `GET /api/jobs/{id}/result` | inline 结果 PNG/MP4（预览用，支持范围请求由 Starlette FileResponse 提供） |
| `GET /api/jobs/{id}/download` | 带 `Content-Disposition` 下载，文件名 `原名-no-watermark.*` |
| `DELETE /api/cache` | 清除上传/结果/预览（活跃任务时 409） |
| `GET /api/cache/status` | 本地缓存计数/字节/保留期 |

非扩展客户端若带 `Origin` 头，需要从 chrome-extension/moz-extension、`dsh-app://app`、loopback HTTP 页面（DSH 面板）或 `WATERMARK_ALLOWED_ORIGINS` 白名单；浏览器写请求还需 `X-Watermark-Client: watermark-ai-extension`。**这不是强认证**（本地自用够用；公开部署请用反代加认证）。

## 架构与更多文档

详细模块与算法说明见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。
许可证/来源见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)、[backend/models/model-manifest.json](backend/models/model-manifest.json)（LaMa）与 `backend/models/real-esrgan-manifest.json`（可选 4× 超分）。
验收证据：`tests/results/acceptance-report.json`、`tests/results/browser-smoke-report.json`、`tests/results/benchmark-cpu.json`、`benchmark-cuda.json`、各 `*_before_after_clean.png` 对比图（含 `image_translucent_auto_before_after_clean.png` 与生成物 `image_translucent_auto_mask.png`）、`browser_08_translucent_auto_mask.png`、`browser_09_manual_escalation.png`、`browser_image_export.png`、`browser_video_export.mp4`、`video_dynamic_enhanced_after.mp4`。

浏览器商店上架资料（草稿，**尚未上传**）：`dist/store/` 包含 `watermark-ai-extension-0.2.0.zip`、1280×800 截图、宣传图与 `STORE_LISTING.md`（文案、权限理由、隐私披露、待填发布者信息、审核测试说明）。当前缺少发布者身份/联系方式、公网隐私政策/支持 URL、审核可用的公网后端下载或远程后端 URL、以及 Chrome/Microsoft 开发者账号登录；Chrome Web Store 审核还需开发者账号注册费/验证。补齐后才能正式提交。**本次目标为 DSHmarket（DSH 插件市场），与浏览器商店是不同渠道；DSH 插件收录需要公开 GitHub 仓库并满足 `dsh.bundle`、仓库创建满 1 天、`dsh-plugin` topic 等条件，详见 `docs/DSHMARKET_SUBMISSION.md`。**

## 许可证

本项目自有源码/测试/文档/图标：**MIT**（见 [LICENSE](LICENSE)）。LaMa 权重：Apache-2.0；可选 Real-ESRGAN anime 6B 权重/ONNX 转换：BSD-3-Clause（Copyright (c) 2021 Xintao Wang）；GPU 可选的 NVIDIA CUDA/cuDNN pip wheels 按 NVIDIA 许可分发、`onnxruntime-gpu` 为 MIT；第三方依赖与 FFmpeg 的许可与义务见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。使用前请阅读扩展内使用条款与隐私说明模板，并在对外分发前补全其中占位符。
