# DSHmarket（DSH 插件市场）上架清单

> 目标市场：DSH Desktop 左侧栏的 **插件市场（dshmarket）**，不是 Chrome Web Store / Edge Add-ons。
> 收录来源：`awesome-dsh-plugin/awesome-dsh-plugin` 的 `data/plugins/*.yml`；不是向 dsh-market 应用仓库投稿。

## 当前状态（2026-12-18）

- ✅ 仓库根目录已做成可安装的 DSH bundle：`dsh-watermark-ai@0.2.0`，`dsh.bundle` 指向 `cordis.patch.yml`，并声明 `dsh.client`。
- ✅ 已在本机 DSH Desktop（`0.3.0-rc.3`，profile `desktop`）通过插件管理器安装，结果为 `application: applied`，左侧出现 **去水印 AI**。
- ✅ 已在真实 DSH 面板中验证：后端自动启动（GPU/CUDA）；选择 `tests/fixtures/image_text.png`；自动检测生成蒙版；切换手动精修；画刷绘制蒙版；撤销；LaMa 修复；原图/结果对比；自动返工（外扩 2→4）；原尺寸 PNG 导出（下载文件 SHA-256 与后端结果一致）。
- ✅ 公开 GitHub 仓库已创建：<https://github.com/flyx1412/dsh-watermark-ai>（public，默认分支 `main`，topics：`dsh-plugin`、`watermark-removal`、`image-editing`、`lama`、`fastapi`）。源码不含 `.venv`、模型权重、用户素材或测试输出。
- 🚀 收录 PR 已创建：<https://github.com/awesome-dsh-plugin/awesome-dsh-plugin/pull/24073>（open，只新增 `data/plugins/flyx1412__dsh-watermark-ai.yml` 一个文件）。
- ⏳ 仓库创建于 **2026-12-17 16:41:46 UTC**（北京时间 2026-12-18 00:41）；CI 的 repo age 检查需满 1 天后才会通过。`regate.yml` 每 6 小时自动重跑被年龄拦住的 PR，预计下一次有效复检后转绿；在转绿并由维护者合并前，不能算已上架。

## 1. 公开 GitHub 仓库（已完成）

已创建仓库：`flyx1412/dsh-watermark-ai`（包名也是 `dsh-watermark-ai`）；public，默认分支 `main`。

仓库根目录就是 DSH 插件包，也是完整项目。推送前确认不要提交：

- `.venv/`（本机环境）
- `backend/models/*.onnx`（权重，`setup` 脚本会下载并校验）
- `backend/data/`、`tests/results/`、`outputs/`、`dist/`（用户素材/构建输出，已在 `.gitignore`）

最小可用源代码包含：`package.json`、`cordis.patch.yml`、`index.js`、`client.js`、`locale/`、`docs/`、`backend/`（不含模型文件）、`scripts/`、`extension/`、`README.md`、`LICENSE`、`THIRD_PARTY_NOTICES.md`。

建好仓库后添加 topic：**`dsh-plugin`**（CI 会检查）。建议再添加 `watermark-removal`、`image-editing`、`lama`、`fastapi`。

> 仓库创建时间必须满 **1 天** 后才能通过收录 CI 的 repo age 检查；提交 PR 前不要新建仓库后立刻投。

## 2. 本地/新用户如何运行（上架文案要如实说明）

插件面板使用 `http://127.0.0.1:8765` 的本地后端；它不会自动下载模型或安装 Python 包。安装后，如果仓库根（或安装包根）存在 `.venv` 与 `backend/models/lama_fp32.onnx`，Host 插件会尝试自动启动后端；否则用户需要：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup-gpu.ps1   # NVIDIA GPU；或 scripts\setup.ps1
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

DSH 插件版目前**仅支持图片**（PNG/JPEG/WebP，≤4096 单边；LaMa 图片修复），不包含视频；旧版 Chrome/Edge 扩展继续提供图片+视频。上架描述不要声称 DSH 版支持视频。

## 3. 提 PR：只加一个 YAML 文件

向 <https://github.com/awesome-dsh-plugin/awesome-dsh-plugin> 提 PR，新增一个文件：

路径：`data/plugins/flyx1412__<repo>.yml`（把 `flyx1412` 替换为 GitHub owner，`<repo>` 为仓库名；不含尖括号）。

若仓库名是建议的 `dsh-watermark-ai`，示例模板（**把 `flyx1412` 全部替换**）：

```yaml
url: https://github.com/flyx1412/dsh-watermark-ai
name: flyx1412/dsh-watermark-ai
category: vision
description:
  en: Image watermark repair panel with editable stroke masks and a local LaMa backend; supports PNG, JPEG and WebP up to 4096 pixels and original-size PNG export.
  zh: 图片水印修复面板：自动生成可编辑的笔画蒙版，支持本地 LaMa 后端修复、自动返工和原尺寸 PNG 导出；支持单边不超过 4096 像素的 PNG、JPEG 和 WebP 图片。
icon: https://raw.githubusercontent.com/flyx1412/dsh-watermark-ai/main/extension/icons/icon128.png
```

说明：

- 不要手工改 `README.md` / `README.zh.md`（它们由维护脚本生成，PR 只加上述 YAML）。
- 不要写 YAML 注释；`description.en` 是必填单行文本并以英文句号结尾。
- `category` 当前取 **`vision`**（图片处理）；维护者可按他们的分类规则调整。
- `icon` 可选，但我们的仓库有原创 PNG 图标，建议带上；必须是 GitHub raw 位图 URL。
- 若以后发布到 npm 或 GitHub Release `.tgz`，再考虑加 `tarball:`；当前从 GitHub 源码安装即可。
- 可选：仓库已经声明 `screenshots.json`，市场详情页会读取 `docs/screenshots/` 的 DSH 实际 UI 截图。

## 4. PR 标题与正文（可用模板）

标题：`Add flyx1412/dsh-watermark-ai to vision`

正文：

```markdown
## What it does

Adds a DSH main panel for image watermark repair:

- choose/drop a local PNG, JPEG or WebP image (≤4096 px per side);
- automatically build an editable stroke mask for detected text watermarks;
- refine the mask with brush, rectangle, eraser, undo/redo and clear;
- confirm the rights statement, then run a local LaMa backend (GPU/CUDA when available, CPU fallback);
- compare input/result, retry auto rework (up to two 2px dilation increases), and export an original-size PNG.

The DSH image edition requires the local backend from the same repository and does not include video. No media is uploaded to a third party.

## Submission checklist

- [x] Added one file at `data/plugins/flyx1412__dsh-watermark-ai.yml` (no README edits)
- [x] Repo declares `dsh.bundle` in `package.json` (plus `dsh.client` for the React panel)
- [x] Description is single-line, factual and matches the code
- [x] Repo has the `dsh-plugin` topic
- [ ] Repo is at least 1 day old (check before submitting)

## Verification

Installed the bundle in DSH Desktop 0.3.0-rc.3. The sidebar entry opens a native React main panel; the host plugin auto-started the local backend (GPU CUDA). Tested with a synthetic 960×540 fixture: upload → auto mask → manual brush/undo → LaMa output → auto rework → PNG export whose SHA-256 matches the backend result.

[![](https://img.shields.io/badge/powered_by-dsh-4D6BFE?style=flat-square&logo=deepseek&logoColor=white)](https://github.com/deepseek-ai/deepseek-harness)
```

## 5. 当前发布记录与后续

- GitHub 账号 `flyx1412` 已通过 GitHub Device Flow 授权（`repo`、`read:user`）；临时登录令牌只保存在本机工具临时目录，不写入仓库。
- 公开仓库：<https://github.com/flyx1412/dsh-watermark-ai>；初版 108 个文件，含源码、文档、截图、合成测试素材；不含 `.venv`、208MB LaMa 权重与本地数据。
- Fork：<https://github.com/flyx1412/awesome-dsh-plugin>；提交分支 `add-dsh-watermark-ai`。
- 收录 PR：<https://github.com/awesome-dsh-plugin/awesome-dsh-plugin/pull/24073>。
- 需要观察：等仓库满 1 天后，PR 的 repo-age 检查自动复检；维护者人工审核并用其他机械检查通过后，dshmarket 商店页面会在站点重建后收集条目。**PR 尚未合并，当前不能说已经上架。**
