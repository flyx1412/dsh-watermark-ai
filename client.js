/*
 * Client half of the DSH "去水印 AI" bundle.
 *
 * A single lazy factory in the host's module table.  It registers a sidebar
 * entry and a main panel, then renders a native React image workflow backed by
 * the user's local Watermark AI backend at http://127.0.0.1:8765.
 */
window.__ModuleLoader__.load({
  id: 'dsh-watermark-ai',
  factory(require) {
    const React = require('react');
    const h = React.createElement;
    const { useState, useEffect, useRef } = React;

    const NS = 'watermark-ai-dsh';
    const API = 'http://127.0.0.1:8765';
    const MAX_UNDO = 16;
    const MAX_REWORK = 2;

    const zh = {
      nav: '去水印 AI',
      pageTitle: '去水印 AI',
      pageSubtitle: '在 DSH 内修复图片水印 · 本地 LaMa',
      imgOnly: '图片版',
      statusChecking: '正在检查后端…',
      statusReady: '后端就绪',
      statusDegraded: '后端未就绪',
      statusOffline: '未连接后端',
      refresh: '重新检查',
      heroTitle: '在 DSH 里，直接修好一张带水印的图片。',
      heroBody: '选择本地 PNG / JPEG / WebP，自动检测文字并生成可编辑笔画蒙版；需要修整时用画刷、矩形或橡皮，最后交给本机 LaMa 修复并导出原分辨率 PNG。',
      privacyLine: '素材只发送到你配置的本机后端（默认 127.0.0.1:8765），不会上传到第三方。',
      uploadTitle: '拖入图片，或点击选择',
      uploadHint: '支持 PNG / JPEG / WebP · 单边不超过 4096 像素',
      choose: '选择图片',
      uploading: '正在上传并读取图片…',
      backendNotReady: '还没连上本地 Watermark AI 后端。',
      backendStartLabel: '请在项目根目录启动后端（当前机器已配置 GPU 时更快）：',
      backendStartCmd: 'powershell -ExecutionPolicy Bypass -File scripts\\start.ps1',
      backendNoVenv: '如果尚未安装依赖和模型，先运行 scripts\\setup-gpu.ps1（NVIDIA GPU）或 scripts\\setup.ps1（CPU）。',
      backendOfflineDetail: '无法连接',
      healthDetails: '查看后端信息',
      modelLabel: '模型',
      accelLabel: '推理设备',
      notReadyReason: '后端返回的说明',
      workspaceOf: '当前图片',
      changeImage: '更换图片',
      toolbarLabel: '蒙版工具',
      brush: '画刷',
      rect: '矩形',
      eraser: '删除 / 橡皮',
      brushSize: '笔刷大小',
      undo: '撤销',
      redo: '重做',
      clearMask: '清空蒙版',
      hasMask: '蒙版已就绪',
      noMask: '尚未绘制蒙版',
      modeAuto: '自动优先',
      modeManual: '手动精修模式',
      toolBrushHint: '按住拖动，用画刷涂出水印区域。半透明/旋转水印建议沿笔画精修。',
      toolRectHint: '按住拖出一个完整覆盖水印的矩形，松开即加入蒙版。',
      toolEraserHint: '按住拖动擦除蒙版中多出来的部分；擦掉不会影响原图。',
      canvasAria: '原图与可编辑去水印蒙版',
      sectionDetect: '1 · 检测与蒙版',
      autoDetect: '自动检测并精修水印蒙版',
      detecting: '正在检测文字水印并生成笔画蒙版…',
      detectionIntro: '先自动：文字候选会生成像素级蒙版，半透明/旋转文字尝试笔画精修；高对比文字使用紧贴 OCR 框。自动蒙版可继续用画刷 / 橡皮修改。',
      candidatesLabel: '其他候选（需要手动确认）',
      candidateOverlay: '叠加层 / 半透明候选',
      candidateLogo: 'Logo / 图标候选',
      candidateConf: '置信度',
      addCandidate: '加入蒙版',
      addedCandidate: '已加入',
      noCandidates: '没有检测到明显候选。可以直接用画刷或矩形手动绘制蒙版。',
      detectionSaved: '检测完成：{count} 个候选，已自动加入 {applied} 个文字蒙版（笔画精修 {refined} 个）；{others} 个其他候选需手动确认。',
      detectionNoText: '检测到 {count} 个候选，但未自动加入文字蒙版（没有高置信度文字或蒙版为空）。可点击下方候选或手动绘制。',
      manualHint: '已进入手动精修：修改蒙版后再次点击“AI 去水印”。如果结果仍不满意，请调整蒙版而不是反复点自动返工。',
      sectionRepair: '2 · AI 修复并导出',
      dilate: '蒙版外扩（像素）',
      dilateHint: '0–12 px，用来覆盖抗锯齿边缘；越小越贴近笔画。',
      rights: '我确认：素材为本人所有或已获授权使用；我只用本工具做合法的水印移除，不用于绕过 DRM、付费墙、版权保护或其他访问控制。',
      run: 'AI 去水印',
      running: '正在修复…',
      cancel: '取消',
      cancelling: '正在请求取消…',
      retry: '重试',
      resultTitle: '修复完成',
      resultSummary: '{w}×{h} PNG · {sec} 秒 · {model}',
      original: '原图（输入）',
      repaired: '处理后（LaMa）',
      download: '导出处理结果（原尺寸 PNG）',
      downloading: '正在准备下载…',
      reworkTitle: '结果不满意？',
      reworkHint: '让 AI 自动返工：每次把蒙版外扩增加 2px 重新处理，最多 2 次；仍不满意时请手动修正蒙版。',
      rework: '自动返工（剩 {n} 次）',
      manualBtn: '手动精修蒙版',
      reworkExhausted: '自动返工已用完（2 次）。请用画刷、矩形或橡皮修改蒙版，然后再次点击“AI 去水印”。',
      resultNotice: '修复完成。可拖动或缩放图片检查效果，再导出原尺寸 PNG。',
      manualResultHint: '当前为手动精修模式：请修改蒙版后再次点击“AI 去水印”。',
      cancelled: '已取消处理。可以继续修改蒙版或再次点击“AI 去水印”。',
      failed: '处理失败：{msg}',
      noFileType: '请选择 PNG、JPEG 或 WebP 静态图片。',
      loadImageFailed: '无法在浏览器中读取这张图片。',
      uploadFailed: '上传失败：{msg}',
      detectFailed: '自动检测失败：{msg}',
      invalidDilate: '蒙版外扩必须是 0–12 的整数。',
      noMaskError: '请先自动检测或手动绘制蒙版。',
      noRights: '请先勾选授权确认。',
      exportFailed: '导出失败：{msg}',
      jobFailed: '任务失败',
      submitting: '正在提交任务…',
      progress: '处理进度',
      backendNeedModel: '本地后端返回：模型尚未就绪。请确认 backend/models/lama_fp32.onnx 已下载。',
      quickTitle: '图片修复流程',
      quick1: '添加图片',
      quick2: '检测 / 画蒙版',
      quick3: 'LaMa 修复',
      quick4: '对比并导出',
      devHint: 'DSH 插件 v0.2 · 图片版；视频与 Chrome 扩展仍可使用同一项目。',
    };

    const en = {
      nav: 'Watermark AI',
      pageTitle: 'Watermark AI',
      pageSubtitle: 'Repair image watermarks inside DSH · local LaMa',
      imgOnly: 'Image edition',
      statusChecking: 'Checking backend…',
      statusReady: 'Backend ready',
      statusDegraded: 'Backend not ready',
      statusOffline: 'Backend offline',
      refresh: 'Check again',
      heroTitle: 'Repair a watermarked image, right inside DSH.',
      heroBody: 'Choose a local PNG / JPEG / WebP. Automatic detection builds an editable stroke mask; refine it with the brush, rectangle or eraser, then let the local LaMa backend repair it and export an original-resolution PNG.',
      privacyLine: 'Media goes only to the backend you configure on this machine (default 127.0.0.1:8765); nothing is uploaded to a third party.',
      uploadTitle: 'Drop an image here, or click to choose',
      uploadHint: 'PNG / JPEG / WebP · up to 4096 pixels per side',
      choose: 'Choose image',
      uploading: 'Uploading and reading the image…',
      backendNotReady: 'The local Watermark AI backend is not connected yet.',
      backendStartLabel: 'Start the backend from the project root (GPU is faster on this machine):',
      backendStartCmd: 'powershell -ExecutionPolicy Bypass -File scripts\\start.ps1',
      backendNoVenv: 'If dependencies or the model are not installed yet, run scripts\\setup-gpu.ps1 (NVIDIA GPU) or scripts\\setup.ps1 (CPU) first.',
      backendOfflineDetail: 'Cannot connect to',
      healthDetails: 'Backend details',
      modelLabel: 'Model',
      accelLabel: 'Device',
      notReadyReason: 'Backend message',
      workspaceOf: 'Current image',
      changeImage: 'Change image',
      toolbarLabel: 'Mask tools',
      brush: 'Brush',
      rect: 'Rectangle',
      eraser: 'Delete / eraser',
      brushSize: 'Brush size',
      undo: 'Undo',
      redo: 'Redo',
      clearMask: 'Clear mask',
      hasMask: 'Mask ready',
      noMask: 'No mask yet',
      modeAuto: 'Auto first',
      modeManual: 'Manual refinement',
      toolBrushHint: 'Drag to paint the watermark area. For translucent or rotated marks, refine along the letter strokes.',
      toolRectHint: 'Drag a rectangle that covers the watermark; releasing adds it to the mask.',
      toolEraserHint: 'Drag to erase parts of the mask that should keep their original pixels.',
      canvasAria: 'Source image with editable watermark-removal mask',
      sectionDetect: '1 · Detect & mask',
      autoDetect: 'Detect & refine watermark mask',
      detecting: 'Detecting text watermarks and building a stroke mask…',
      detectionIntro: 'Automatic first: text candidates become a pixel mask. Low-contrast, translucent or rotated text gets a stroke-level mask; high-contrast text uses a tight OCR box. You can keep refining with the brush or eraser.',
      candidatesLabel: 'Other candidates (manual confirmation)',
      candidateOverlay: 'Overlay / translucent candidate',
      candidateLogo: 'Logo / icon candidate',
      candidateConf: 'confidence',
      addCandidate: 'Add to mask',
      addedCandidate: 'Added',
      noCandidates: 'No clear candidates found. You can paint or draw a mask manually with the brush or rectangle.',
      detectionSaved: 'Detection: {count} candidates; {applied} text masks added automatically ({refined} stroke-refined); {others} other candidates need confirmation.',
      detectionNoText: '{count} candidates found, but no text mask was added automatically (no high-confidence text or the mask was empty). Choose a candidate below or draw one manually.',
      manualHint: 'Manual refinement is active: edit the mask, then click “Remove watermark” again. If the result is still not good, adjust the mask instead of repeating auto rework.',
      sectionRepair: '2 · AI repair & export',
      dilate: 'Mask dilation (pixels)',
      dilateHint: '0–12 px to cover anti-aliased edges; smaller stays closer to the strokes.',
      rights: 'I confirm that this material is mine or I am authorised to use it, and I will use this tool only for lawful watermark removal — not to bypass DRM, paywalls, copyright protection or other access controls.',
      run: 'Remove watermark',
      running: 'Repairing…',
      cancel: 'Cancel',
      cancelling: 'Requesting cancellation…',
      retry: 'Try again',
      resultTitle: 'Repair complete',
      resultSummary: '{w}×{h} PNG · {sec} s · {model}',
      original: 'Original input',
      repaired: 'Result (LaMa)',
      download: 'Export result (original-size PNG)',
      downloading: 'Preparing download…',
      reworkTitle: 'Not happy with the result?',
      reworkHint: 'Auto rework reruns with 2px more mask dilation, up to twice. If it is still not good, refine the mask manually.',
      rework: 'Auto rework ({n} left)',
      manualBtn: 'Refine mask manually',
      reworkExhausted: 'Auto rework is used up (2 tries). Edit the mask with the brush, rectangle or eraser, then click “Remove watermark” again.',
      resultNotice: 'Repair complete. Zoom or scroll to inspect it, then export the original-size PNG.',
      manualResultHint: 'Manual refinement is active: edit the mask, then click “Remove watermark” again.',
      cancelled: 'Processing cancelled. You can edit the mask or click “Remove watermark” again.',
      failed: 'Processing failed: {msg}',
      noFileType: 'Choose a static PNG, JPEG or WebP image.',
      loadImageFailed: 'The browser could not read this image.',
      uploadFailed: 'Upload failed: {msg}',
      detectFailed: 'Detection failed: {msg}',
      invalidDilate: 'Mask dilation must be an integer from 0 to 12.',
      noMaskError: 'Detect or draw a mask first.',
      noRights: 'Please confirm the rights statement first.',
      exportFailed: 'Export failed: {msg}',
      jobFailed: 'Job failed',
      submitting: 'Submitting job…',
      progress: 'Progress',
      backendNeedModel: 'Local backend says the model is not ready. Check that backend/models/lama_fp32.onnx is downloaded.',
      quickTitle: 'Image repair flow',
      quick1: 'Add image',
      quick2: 'Detect / mask',
      quick3: 'LaMa repair',
      quick4: 'Compare & export',
      devHint: 'DSH plugin v0.2 · image edition; video and the Chrome extension are still in the same project.',
    };

    const css = `
.wma-page{height:100%;overflow:auto;padding:22px 24px 34px;box-sizing:border-box;background:var(--dsw-alias-bg-base);color:var(--dsw-alias-label-primary);font-family:inherit;font-size:14px;line-height:1.5}
.wma-page *{box-sizing:border-box}
.wma-inner{max-width:1240px;margin:0 auto;display:flex;flex-direction:column;gap:14px}
.wma-header{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.wma-brand{display:flex;align-items:center;gap:10px;min-width:0}
.wma-logo{width:38px;height:38px;border-radius:11px;flex:0 0 auto;display:grid;place-items:center;background:linear-gradient(145deg,#0f766e,#115e59);box-shadow:0 2px 7px rgba(15,118,110,.22)}
.wma-title{margin:0;font-size:22px;line-height:1.25;font-weight:680;letter-spacing:-.01em}
.wma-sub{margin:2px 0 0;color:var(--dsw-alias-label-secondary);font-size:12.5px}
.wma-header-right{margin-left:auto;display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.wma-pill{display:inline-flex;align-items:center;gap:6px;padding:4px 10px;border-radius:999px;border:1px solid var(--dsw-alias-border-l1);background:var(--dsw-alias-bg-layer-2);color:var(--dsw-alias-label-secondary);font-size:12px;white-space:nowrap}
.wma-pill.ok{color:var(--dsw-alias-state-success-primary);border-color:color-mix(in srgb,var(--dsw-alias-state-success-primary) 35%,var(--dsw-alias-border-l1))}
.wma-pill.err{color:var(--dsw-alias-state-error-primary);border-color:color-mix(in srgb,var(--dsw-alias-state-error-primary) 35%,var(--dsw-alias-border-l1))}
.wma-pill.warn{color:var(--dsw-alias-state-warn-primary)}
.wma-dot{width:7px;height:7px;border-radius:50%;background:currentColor;flex:0 0 auto}
.wma-btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;border:1px solid var(--dsw-alias-border-l2);background:var(--dsw-alias-bg-layer-1);color:var(--dsw-alias-label-primary);border-radius:9px;padding:7px 12px;font:inherit;font-size:13px;line-height:1.25;cursor:pointer;white-space:nowrap;transition:background .12s,border-color .12s,color .12s}
.wma-btn:hover:not(:disabled){background:var(--dsw-alias-bg-layer-2)}
.wma-btn:focus-visible,.wma-link:focus-visible,.wma-drop:focus-visible,.wma-input:focus-visible{outline:2px solid var(--dsw-alias-brand-primary);outline-offset:2px}
.wma-btn:disabled{opacity:.5;cursor:not-allowed}
.wma-btn.primary{border-color:transparent;background:var(--dsw-alias-brand-primary);color:var(--dsw-alias-bg-base)}
.wma-btn.primary:hover:not(:disabled){filter:brightness(1.06);background:var(--dsw-alias-brand-primary)}
.wma-btn.danger{color:var(--dsw-alias-state-error-primary)}
.wma-btn.ghost{border-color:transparent;background:transparent;color:var(--dsw-alias-label-secondary)}
.wma-btn.ghost:hover:not(:disabled){background:var(--dsw-alias-bg-layer-2);color:var(--dsw-alias-label-primary)}
.wma-btn.small{padding:5px 9px;font-size:12.5px;border-radius:8px}
.wma-btn.block{width:100%}
.wma-btn.active{border-color:var(--dsw-alias-brand-primary);background:var(--dsw-alias-bg-layer-2);color:var(--dsw-alias-label-primary);box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--dsw-alias-brand-primary) 35%,transparent)}
.wma-btn svg{display:block;flex:0 0 auto}
.wma-hero{border:1px solid var(--dsw-alias-border-l1);border-radius:16px;background:linear-gradient(135deg,color-mix(in srgb,var(--dsw-alias-brand-primary) 12%,var(--dsw-alias-bg-layer-1)),var(--dsw-alias-bg-layer-1) 66%);padding:18px 20px;display:flex;gap:20px;align-items:center;justify-content:space-between;flex-wrap:wrap}
.wma-hero h2{margin:0 0 5px;font-size:19px;line-height:1.35;font-weight:660}
.wma-hero p{margin:0;max-width:760px;color:var(--dsw-alias-label-secondary);font-size:13px}
.wma-steps{display:flex;gap:6px;flex-wrap:wrap}
.wma-step{font-size:11.5px;border:1px solid var(--dsw-alias-border-l1);background:var(--dsw-alias-bg-layer-1);border-radius:999px;padding:4px 8px;color:var(--dsw-alias-label-secondary);white-space:nowrap}
.wma-alert{border:1px solid color-mix(in srgb,var(--dsw-alias-state-error-primary) 35%,var(--dsw-alias-border-l1));border-radius:12px;background:color-mix(in srgb,var(--dsw-alias-state-error-primary) 8%,var(--dsw-alias-bg-layer-1));padding:12px 14px;font-size:13px}
.wma-alert strong{display:block;margin-bottom:4px}
.wma-alert code,.wma-code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px;background:var(--dsw-alias-bg-layer-2);border:1px solid var(--dsw-alias-border-l1);border-radius:6px;padding:1px 5px;overflow-wrap:anywhere}
.wma-muted{color:var(--dsw-alias-label-secondary);font-size:12.5px}
.wma-drop{border:1.5px dashed var(--dsw-alias-border-l2);border-radius:16px;background:var(--dsw-alias-bg-layer-1);padding:42px 20px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:8px;text-align:center;cursor:pointer;transition:border-color .15s,background .15s}
.wma-drop:hover,.wma-drop.over{border-color:var(--dsw-alias-brand-primary);background:var(--dsw-alias-bg-layer-2)}
.wma-drop h3{margin:4px 0 0;font-size:16px;font-weight:600}
.wma-drop-icon{width:50px;height:50px;border-radius:14px;border:1px solid var(--dsw-alias-border-l1);display:grid;place-items:center;background:var(--dsw-alias-bg-layer-2);color:var(--dsw-alias-brand-primary)}
.wma-grid{display:grid;grid-template-columns:minmax(0,1.55fr) minmax(300px,.85fr);gap:14px;align-items:start}
.wma-card{border:1px solid var(--dsw-alias-border-l1);border-radius:14px;background:var(--dsw-alias-bg-layer-1);min-width:0}
.wma-card-body{padding:14px}
.wma-card-head{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;padding:12px 14px 0}
.wma-card-title{margin:0;font-size:14.5px;font-weight:640;min-width:0;overflow-wrap:anywhere}
.wma-card h3.wma-card-title{padding:14px 14px 0}
.wma-card .wma-card-body>h3:first-child{margin:0 0 8px;font-size:14.5px;font-weight:640}
.wma-stage-wrap{position:relative;margin:10px 14px 0;border-radius:11px;overflow:hidden;border:1px solid var(--dsw-alias-border-l1);background:repeating-conic-gradient(#24323a 0% 25%,#1d2930 0% 50%) 50%/18px 18px;display:flex;justify-content:center}
.wma-stage{display:block;max-width:100%;height:auto;touch-action:none;cursor:crosshair;user-select:none}
.wma-tool-row{display:flex;align-items:center;gap:7px;flex-wrap:wrap;margin-top:10px}
.wma-tool-row .wma-sep{flex:1 1 12px}
.wma-range{display:inline-flex;align-items:center;gap:7px;font-size:12px;color:var(--dsw-alias-label-secondary);white-space:nowrap}
.wma-range input[type=range]{width:86px;accent-color:var(--dsw-alias-brand-primary)}
.wma-tool-hint{margin-top:9px;color:var(--dsw-alias-label-secondary);font-size:12.5px;min-height:19px}
.wma-section-title{display:flex;align-items:center;gap:8px;margin:0 0 8px;font-size:14.5px;font-weight:640}
.wma-intro{font-size:12.5px;color:var(--dsw-alias-label-secondary);margin:0 0 10px;white-space:pre-line}
.wma-inline-note{margin:8px 0 0;font-size:12.5px;color:var(--dsw-alias-label-secondary);white-space:pre-line}
.wma-message{margin-top:8px;font-size:12.5px;color:var(--dsw-alias-label-secondary);white-space:pre-line}
.wma-message.error,.wma-error{color:var(--dsw-alias-state-error-primary)}
.wma-error{margin-top:9px;border:1px solid color-mix(in srgb,var(--dsw-alias-state-error-primary) 30%,var(--dsw-alias-border-l1));background:color-mix(in srgb,var(--dsw-alias-state-error-primary) 7%,var(--dsw-alias-bg-layer-1));border-radius:9px;padding:8px 10px;font-size:12.5px;white-space:pre-line}
.wma-inline-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.wma-divider{height:1px;background:var(--dsw-alias-border-l1);margin:13px 0}
.wma-field{display:flex;align-items:center;gap:8px;margin-bottom:8px;flex-wrap:wrap}
.wma-field label{font-weight:600;font-size:13px;white-space:nowrap}
.wma-field .wma-muted{flex:1 1 160px;min-width:120px}
.wma-input{font:inherit;color:var(--dsw-alias-label-primary);background:var(--dsw-alias-bg-base);border:1px solid var(--dsw-alias-border-l2);border-radius:8px;padding:6px 9px;font-size:13px}
.wma-num{width:66px}
.wma-check{display:flex;align-items:flex-start;gap:8px;border:1px solid var(--dsw-alias-border-l1);border-radius:10px;background:var(--dsw-alias-bg-layer-2);padding:9px 10px;font-size:12.5px;line-height:1.5;cursor:pointer;margin:2px 0 9px}
.wma-check input{margin-top:3px;accent-color:var(--dsw-alias-brand-primary);flex:0 0 auto}
.wma-progress{height:6px;border-radius:999px;background:var(--dsw-alias-bg-layer-2);overflow:hidden;margin:10px 0 5px}
.wma-progress>i{display:block;height:100%;background:var(--dsw-alias-brand-primary);border-radius:inherit;transition:width .25s}
.wma-jobrow{display:flex;align-items:center;justify-content:space-between;gap:8px}
.wma-jobrow span{font-size:12.5px;color:var(--dsw-alias-label-secondary);overflow-wrap:anywhere}
.wma-cands{display:flex;flex-direction:column;gap:5px;margin-top:8px}
.wma-cand{display:flex;align-items:center;gap:8px;border:1px solid var(--dsw-alias-border-l1);border-radius:8px;padding:5px 7px;font-size:12px;background:var(--dsw-alias-bg-base)}
.wma-cand>span:first-child{flex:1;min-width:0;overflow-wrap:anywhere}
.wma-result{margin-top:2px}
.wma-result-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:10px}
.wma-result-item{min-width:0;border:1px solid var(--dsw-alias-border-l1);border-radius:10px;overflow:hidden;background:var(--dsw-alias-bg-base)}
.wma-result-item h4{margin:0;padding:7px 10px;font-size:12px;font-weight:600;color:var(--dsw-alias-label-secondary);border-bottom:1px solid var(--dsw-alias-border-l1)}
.wma-result-item img{display:block;width:100%;height:auto;max-height:560px;object-fit:contain;background:#25313a}
.wma-result-bar{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-top:11px}
.wma-rework{margin-top:11px;border:1px dashed var(--dsw-alias-border-l2);border-radius:10px;padding:10px;background:var(--dsw-alias-bg-layer-2)}
.wma-rework p{margin:0 0 8px;font-size:12.5px;color:var(--dsw-alias-label-secondary)}
.wma-rework-actions{display:flex;gap:7px;flex-wrap:wrap}
.wma-chip{display:inline-flex;align-items:center;gap:5px;border-radius:999px;padding:3px 8px;font-size:11.5px;border:1px solid var(--dsw-alias-border-l1);background:var(--dsw-alias-bg-layer-2);color:var(--dsw-alias-label-secondary)}
.wma-chip.ok{color:var(--dsw-alias-state-success-primary)}
.wma-chip.manual{color:var(--dsw-alias-state-warn-primary)}
.wma-footer{color:var(--dsw-alias-label-secondary);font-size:11.5px;padding:2px 2px 0;display:flex;gap:6px 14px;justify-content:space-between;flex-wrap:wrap}
.wma-link{border:0;background:none;color:var(--dsw-alias-brand-primary);font:inherit;font-size:12.5px;cursor:pointer;padding:0;text-decoration:underline;text-underline-offset:2px}
.wma-link:disabled{opacity:.5;cursor:not-allowed}
.wma-spin{width:16px;height:16px;border:2px solid color-mix(in srgb,var(--dsw-alias-brand-primary) 25%,transparent);border-top-color:var(--dsw-alias-brand-primary);border-radius:50%;display:inline-block;animation:wmaSpin .8s linear infinite}
@keyframes wmaSpin{to{transform:rotate(360deg)}}
.wma-empty{display:flex;flex-direction:column;align-items:center;gap:9px}
@media (max-width:980px){.wma-grid{grid-template-columns:1fr}.wma-page{padding:16px}.wma-result-grid{grid-template-columns:1fr}}
@media (max-width:620px){.wma-hero{padding:14px}.wma-steps{display:none}}
`;

    async function sleep(ms) { return new Promise((resolve) => setTimeout(resolve, ms)); }

    function errorText(data) {
      if (!data) return '';
      if (typeof data === 'string') return data.slice(0, 1200);
      if (typeof data.detail === 'string') return data.detail;
      if (Array.isArray(data.detail)) return data.detail.map((item) => item && (item.msg || JSON.stringify(item))).join('; ').slice(0, 1200);
      if (typeof data.message === 'string') return data.message;
      try { return JSON.stringify(data).slice(0, 800); } catch { return ''; }
    }

    async function request(path, options = {}) {
      const headers = new Headers(options.headers || {});
      headers.set('X-Watermark-Client', 'watermark-ai-extension');
      if (options.body && !(options.body instanceof FormData) && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
      let response;
      try {
        response = await fetch(API + path, { cache: 'no-store', ...options, headers });
      } catch (error) {
        const reason = error && error.message ? error.message : String(error);
        const wrapped = new Error('BACKEND_UNREACHABLE: ' + reason);
        wrapped.code = 'BACKEND_UNREACHABLE';
        throw wrapped;
      }
      const type = response.headers.get('content-type') || '';
      let data = null;
      if (type.includes('application/json')) { try { data = await response.json(); } catch { data = null; } }
      else if (!response.ok) { try { data = await response.text(); } catch { /* ignore */ } }
      if (!response.ok) {
        const error = new Error(errorText(data) || `${response.status} ${response.statusText}`);
        error.status = response.status;
        throw error;
      }
      return data;
    }

    function fitStage(width, height) {
      const maxW = 900;
      const maxH = 620;
      const scale = Math.min(1, maxW / width, maxH / height);
      return { w: Math.max(1, Math.round(width * scale)), h: Math.max(1, Math.round(height * scale)) };
    }

    function maskHasPixels(canvas) {
      if (!canvas || !canvas.width || !canvas.height) return false;
      const cw = Math.max(1, Math.min(256, canvas.width));
      const ch = Math.max(1, Math.min(256, canvas.height));
      const small = document.createElement('canvas');
      small.width = cw; small.height = ch;
      const ctx = small.getContext('2d');
      ctx.imageSmoothingEnabled = false;
      ctx.drawImage(canvas, 0, 0, cw, ch);
      try {
        const data = ctx.getImageData(0, 0, cw, ch).data;
        for (let i = 3; i < data.length; i += 4) if (data[i] !== 0) return true;
        return false;
      } catch { return true; }
    }

    function maskExportData(canvas) {
      const out = document.createElement('canvas');
      out.width = canvas.width; out.height = canvas.height;
      const ctx = out.getContext('2d');
      ctx.fillStyle = '#000000';
      ctx.fillRect(0, 0, out.width, out.height);
      ctx.drawImage(canvas, 0, 0);
      return out.toDataURL('image/png');
    }

    function loadImageUrl(url) {
      return new Promise((resolve, reject) => {
        const img = new Image();
        img.onload = () => resolve(img);
        img.onerror = () => reject(new Error('IMAGE_LOAD_FAILED'));
        img.src = url;
      });
    }

    function formatBytes(bytes) {
      const value = Number(bytes) || 0;
      if (value >= 1024 * 1024) return `${(value / 1024 / 1024).toFixed(1)} MB`;
      if (value >= 1024) return `${Math.round(value / 1024)} KB`;
      return `${value} B`;
    }

    function BrandIcon({ size = 38 }) {
      return h('svg', { width: size, height: size, viewBox: '0 0 48 48', 'aria-hidden': true },
        h('rect', { width: 48, height: 48, rx: 11, fill: '#0f766e' }),
        h('rect', { x: 9, y: 12, width: 26, height: 21, rx: 4, fill: '#f6f4f1' }),
        h('rect', { x: 12, y: 15, width: 20, height: 15, rx: 2, fill: '#8ecfe6' }),
        h('circle', { cx: 19, cy: 21, r: 3, fill: '#ffd267' }),
        h('path', { d: 'M12 29 L18 23 L22 27 L26 23 L32 29 Z', fill: '#267c77' }),
        h('g', { transform: 'rotate(32 30 30)' },
          h('rect', { x: 25, y: 21, width: 15, height: 7, rx: 3, fill: '#f4c5ad' }),
          h('rect', { x: 25, y: 21, width: 7, height: 7, rx: 3, fill: '#e56868' }),
          h('rect', { x: 34, y: 22, width: 8, height: 5, rx: 2, fill: '#f6dfc8' }),
        ),
        h('path', { d: 'M37 8 L38.2 11.3 L41.5 12.5 L38.2 13.7 L37 17 L35.8 13.7 L32.5 12.5 L35.8 11.3 Z', fill: '#fff1b8' }),
      );
    }

    function NavIcon({ size = 16 }) {
      return h('svg', { width: size, height: size, viewBox: '0 0 24 24', fill: 'none', 'aria-hidden': true },
        h('rect', { x: 3, y: 5, width: 15, height: 12, rx: 2.5, stroke: 'currentColor', strokeWidth: 1.7 }),
        h('circle', { cx: 8, cy: 9, r: 1.7, fill: 'currentColor' }),
        h('path', { d: 'M4.5 15 L9.5 11 L12.5 13.4 L15 11.3 L17.6 14.1', stroke: 'currentColor', strokeWidth: 1.7, strokeLinecap: 'round', strokeLinejoin: 'round' }),
        h('path', { d: 'M17 16.5 L21 20.5 M20 15.5 L16 19.5', stroke: 'currentColor', strokeWidth: 2, strokeLinecap: 'round' }),
      );
    }

    function UploadIcon() {
      return h('svg', { width: 26, height: 26, viewBox: '0 0 24 24', fill: 'none', 'aria-hidden': true },
        h('path', { d: 'M12 16V5 M7.5 9.5 L12 5 L16.5 9.5 M4 16.5 V19 H20 V16.5', stroke: 'currentColor', strokeWidth: 1.8, strokeLinecap: 'round', strokeLinejoin: 'round' }),
      );
    }

    function ToolButton({ active, disabled, onClick, children, title }) {
      return h('button', { type: 'button', className: `wma-btn small${active ? ' active' : ''}`, disabled, onClick, title, 'aria-pressed': active ? 'true' : 'false' }, children);
    }

    function WatermarkPanel({ t }) {
      const text = (key, params) => {
        let value;
        try { value = t(key); } catch { value = key; }
        if (typeof value !== 'string') value = key;
        if (!params) return value;
        return value.replace(/\{(\w+)\}/g, (match, name) => (params[name] === undefined ? match : String(params[name])));
      };
      const [health, setHealth] = useState(null);
      const [checkingHealth, setCheckingHealth] = useState(true);
      const [healthError, setHealthError] = useState('');
      const [showHealth, setShowHealth] = useState(false);
      const [asset, setAsset] = useState(null);
      const [uploading, setUploading] = useState(false);
      const [dragging, setDragging] = useState(false);
      const [detecting, setDetecting] = useState(false);
      const [detection, setDetection] = useState(null);
      const [notice, setNotice] = useState('');
      const [resultNote, setResultNote] = useState('');
      const [error, setError] = useState('');
      const [hasMask, setHasMask] = useState(false);
      const [history, setHistory] = useState({ undo: 0, redo: 0 });
      const [tool, setTool] = useState('brush');
      const [brushSize, setBrushSize] = useState(28);
      const [dilate, setDilate] = useState(2);
      const [rights, setRights] = useState(false);
      const [manualMode, setManualMode] = useState(false);
      const [reworkCount, setReworkCount] = useState(0);
      const [job, setJob] = useState(null);
      const [jobRunning, setJobRunning] = useState(false);
      const [cancelling, setCancelling] = useState(false);
      const [result, setResult] = useState(null);
      const [downloadBusy, setDownloadBusy] = useState(false);

      const fileInputRef = useRef(null);
      const stageCanvasRef = useRef(null);
      const maskCanvasRef = useRef(null);
      const tintCanvasRef = useRef(null);
      const sourceImageRef = useRef(null);
      const sourceUrlRef = useRef('');
      const historiesRef = useRef({ undo: [], redo: [] });
      const pointerRef = useRef(null);
      const activePointerRef = useRef(null);
      const jobTokenRef = useRef(0);
      const activeJobRef = useRef(null);
      const lastPayloadRef = useRef(null);
      const mountedRef = useRef(true);

      const stageDims = asset ? fitStage(asset.width, asset.height) : null;
      const busy = uploading || detecting || jobRunning;
      const ready = !!(health && health.status === 'ok' && health.model && health.model.ready === true && health.ffmpeg && health.ffmpeg.available !== false);
      const otherCandidates = detection && Array.isArray(detection.candidates) ? detection.candidates.filter((c) => c && c.label !== 'text') : [];

      async function checkHealth() {
        setCheckingHealth(true);
        setHealthError('');
        try {
          const data = await request('/api/health');
          if (!mountedRef.current) return;
          setHealth(data);
          if (!(data && data.status === 'ok' && data.model && data.model.ready)) setHealthError('');
        } catch (err) {
          if (!mountedRef.current) return;
          setHealth(null);
          setHealthError(err.message || String(err));
        } finally {
          if (mountedRef.current) setCheckingHealth(false);
        }
      }

      useEffect(() => {
        mountedRef.current = true;
        void checkHealth();
        return () => {
          mountedRef.current = false;
          jobTokenRef.current += 1;
          const activeId = activeJobRef.current;
          activeJobRef.current = null;
          if (activeId) {
            fetch(`${API}/api/jobs/${encodeURIComponent(activeId)}/cancel`, {
              method: 'POST', headers: { 'X-Watermark-Client': 'watermark-ai-extension' }, cache: 'no-store',
            }).catch(() => {});
          }
          if (sourceUrlRef.current) {
            try { URL.revokeObjectURL(sourceUrlRef.current); } catch { /* ignore */ }
            sourceUrlRef.current = '';
          }
        };
      }, []);

      function drawStage(rect) {
        const canvas = stageCanvasRef.current;
        if (!canvas || !asset || !stageDims) return;
        const ctx = canvas.getContext('2d');
        const W = canvas.width;
        const H = canvas.height;
        ctx.clearRect(0, 0, W, H);
        ctx.fillStyle = '#20303a';
        ctx.fillRect(0, 0, W, H);
        const image = sourceImageRef.current;
        if (image) {
          try { ctx.drawImage(image, 0, 0, W, H); } catch { /* ignore */ }
        }
        const mask = maskCanvasRef.current;
        if (mask && mask.width && mask.height) {
          let tint = tintCanvasRef.current;
          if (!tint) { tint = document.createElement('canvas'); tintCanvasRef.current = tint; }
          if (tint.width !== W) tint.width = W;
          if (tint.height !== H) tint.height = H;
          const tctx = tint.getContext('2d');
          tctx.clearRect(0, 0, W, H);
          tctx.globalCompositeOperation = 'source-over';
          tctx.drawImage(mask, 0, 0, W, H);
          tctx.globalCompositeOperation = 'source-in';
          tctx.fillStyle = '#ef5877';
          tctx.fillRect(0, 0, W, H);
          ctx.save();
          ctx.globalAlpha = 0.55;
          ctx.drawImage(tint, 0, 0, W, H);
          ctx.restore();
        }
        if (rect && rect.a && rect.b) {
          const x = Math.min(rect.a.x, rect.b.x) / asset.width * W;
          const y = Math.min(rect.a.y, rect.b.y) / asset.height * H;
          const w = Math.abs(rect.a.x - rect.b.x) / asset.width * W;
          const hgt = Math.abs(rect.a.y - rect.b.y) / asset.height * H;
          ctx.save();
          ctx.fillStyle = 'rgba(239,88,119,.26)';
          ctx.strokeStyle = 'rgba(255,255,255,.96)';
          ctx.lineWidth = 2;
          ctx.setLineDash([6, 4]);
          ctx.fillRect(x, y, w, hgt);
          ctx.strokeRect(x, y, w, hgt);
          ctx.restore();
        }
      }

      useEffect(() => {
        if (!asset) return;
        const mask = maskCanvasRef.current;
        if (!mask) return;
        mask.width = asset.width;
        mask.height = asset.height;
        const mctx = mask.getContext('2d');
        mctx.clearRect(0, 0, mask.width, mask.height);
        historiesRef.current = { undo: [], redo: [] };
        setHistory({ undo: 0, redo: 0 });
        setHasMask(false);
        drawStage();
      }, [asset]);

      function pushUndo() {
        const mask = maskCanvasRef.current;
        if (!mask) return;
        const stack = historiesRef.current;
        stack.undo.push(mask.toDataURL('image/png'));
        if (stack.undo.length > MAX_UNDO) stack.undo.shift();
        stack.redo.length = 0;
        setHistory({ undo: stack.undo.length, redo: stack.redo.length });
      }

      async function restoreMask(url) {
        const img = await loadImageUrl(url);
        const mask = maskCanvasRef.current;
        const ctx = mask.getContext('2d');
        ctx.clearRect(0, 0, mask.width, mask.height);
        ctx.drawImage(img, 0, 0);
      }

      function markManual() {
        if (!manualMode) setManualMode(true);
      }

      function afterMaskChange(isManual) {
        const mask = maskCanvasRef.current;
        setHasMask(!!mask && maskHasPixels(mask));
        if (isManual) markManual();
        drawStage();
      }

      async function undoMask() {
        if (busy) return;
        const stack = historiesRef.current;
        const mask = maskCanvasRef.current;
        if (!mask || !stack.undo.length) return;
        setError('');
        stack.redo.push(mask.toDataURL('image/png'));
        const previous = stack.undo.pop();
        try { await restoreMask(previous); } catch { setError(text('loadImageFailed')); return; }
        setHistory({ undo: stack.undo.length, redo: stack.redo.length });
        afterMaskChange(true);
      }

      async function redoMask() {
        if (busy) return;
        const stack = historiesRef.current;
        const mask = maskCanvasRef.current;
        if (!mask || !stack.redo.length) return;
        setError('');
        stack.undo.push(mask.toDataURL('image/png'));
        if (stack.undo.length > MAX_UNDO) stack.undo.shift();
        const next = stack.redo.pop();
        try { await restoreMask(next); } catch { setError(text('loadImageFailed')); return; }
        setHistory({ undo: stack.undo.length, redo: stack.redo.length });
        afterMaskChange(true);
      }

      function clearMaskAction() {
        if (busy || !hasMask) return;
        setError('');
        markManual();
        pushUndo();
        const mask = maskCanvasRef.current;
        mask.getContext('2d').clearRect(0, 0, mask.width, mask.height);
        afterMaskChange(false);
      }

      function sourcePoint(event) {
        const canvas = stageCanvasRef.current;
        const rect = canvas.getBoundingClientRect();
        const x = (event.clientX - rect.left) / Math.max(1, rect.width) * asset.width;
        const y = (event.clientY - rect.top) / Math.max(1, rect.height) * asset.height;
        return { x: Math.max(0, Math.min(asset.width, x)), y: Math.max(0, Math.min(asset.height, y)) };
      }

      function strokeMask(from, to, erase) {
        const mask = maskCanvasRef.current;
        const ctx = mask.getContext('2d');
        ctx.save();
        ctx.globalCompositeOperation = erase ? 'destination-out' : 'source-over';
        ctx.strokeStyle = '#ffffff';
        ctx.fillStyle = '#ffffff';
        ctx.lineWidth = brushSize;
        ctx.lineCap = 'round';
        ctx.lineJoin = 'round';
        if (Math.hypot(to.x - from.x, to.y - from.y) < 0.01) {
          ctx.beginPath();
          ctx.arc(to.x, to.y, Math.max(0.5, brushSize / 2), 0, Math.PI * 2);
          ctx.fill();
        } else {
          ctx.beginPath();
          ctx.moveTo(from.x, from.y);
          ctx.lineTo(to.x, to.y);
          ctx.stroke();
        }
        ctx.restore();
      }

      function onPointerDown(event) {
        if (!asset || busy || !maskCanvasRef.current) return;
        if (event.pointerType === 'mouse' && event.button !== 0) return;
        event.preventDefault();
        const p = sourcePoint(event);
        activePointerRef.current = event.pointerId;
        try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* ignore */ }
        if (tool === 'rect') {
          pointerRef.current = { kind: 'rect', a: p, b: p };
          drawStage(pointerRef.current);
        } else {
          markManual();
          pushUndo();
          pointerRef.current = { kind: 'free', last: p, erase: tool === 'eraser' };
          strokeMask(p, p, tool === 'eraser');
          drawStage();
        }
      }

      function onPointerMove(event) {
        const drag = pointerRef.current;
        if (!drag || event.pointerId !== activePointerRef.current) return;
        event.preventDefault();
        const p = sourcePoint(event);
        if (drag.kind === 'rect') {
          drag.b = p;
          drawStage(drag);
        } else {
          strokeMask(drag.last, p, drag.erase);
          drag.last = p;
          drawStage();
        }
      }

      function finishPointer(event, cancelled) {
        const drag = pointerRef.current;
        if (!drag || event.pointerId !== activePointerRef.current) return;
        activePointerRef.current = null;
        pointerRef.current = null;
        try { event.currentTarget.releasePointerCapture(event.pointerId); } catch { /* ignore */ }
        if (drag.kind === 'rect') {
          if (!cancelled) {
            try { drag.b = sourcePoint(event); } catch { /* ignore */ }
            const x = Math.min(drag.a.x, drag.b.x), y = Math.min(drag.a.y, drag.b.y);
            const w = Math.abs(drag.a.x - drag.b.x), hgt = Math.abs(drag.a.y - drag.b.y);
            if (w >= 1 && hgt >= 1) {
              markManual();
              pushUndo();
              const ctx = maskCanvasRef.current.getContext('2d');
              ctx.save();
              ctx.fillStyle = '#ffffff';
              ctx.fillRect(Math.round(x), Math.round(y), Math.max(1, Math.round(w)), Math.max(1, Math.round(hgt)));
              ctx.restore();
              afterMaskChange(false);
              return;
            }
          }
          drawStage();
          return;
        }
        if (!cancelled) {
          try {
            const p = sourcePoint(event);
            strokeMask(drag.last, p, drag.erase);
          } catch { /* ignore */ }
        }
        afterMaskChange(false);
      }

      function onLostPointerCapture(event) {
        if (event.pointerId === activePointerRef.current && pointerRef.current) {
          activePointerRef.current = null;
          pointerRef.current = null;
          afterMaskChange(false);
        }
      }

      async function uploadFile(file) {
        if (!file || uploading || jobRunning || detecting) return;
        setError('');
        setNotice('');
        setResultNote('');
        const name = String(file.name || '').toLowerCase();
        if (!/\.(png|jpe?g|webp)$/.test(name) && !['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) {
          setError(text('noFileType'));
          return;
        }
        if (sourceUrlRef.current) {
          try { URL.revokeObjectURL(sourceUrlRef.current); } catch { /* ignore */ }
          sourceUrlRef.current = '';
        }
        sourceImageRef.current = null;
        jobTokenRef.current += 1;
        activeJobRef.current = null;
        setUploading(true);
        setAsset(null);
        setDetection(null);
        setResult(null);
        setJob(null);
        setJobRunning(false);
        setManualMode(false);
        setReworkCount(0);
        setHasMask(false);
        setRights(false);
        setDilate(2);
        historiesRef.current = { undo: [], redo: [] };
        setHistory({ undo: 0, redo: 0 });
        let objectUrl = '';
        try {
          const form = new FormData();
          form.append('file', file, file.name || 'upload');
          const data = await request('/api/assets', { method: 'POST', body: form });
          const newAsset = data && data.asset ? data.asset : data;
          if (!newAsset || newAsset.kind !== 'image') throw new Error('NOT_IMAGE');
          objectUrl = URL.createObjectURL(file);
          let image;
          try { image = await loadImageUrl(objectUrl); } catch (err) { try { URL.revokeObjectURL(objectUrl); } catch { /* ignore */ } objectUrl = ''; throw err; }
          sourceUrlRef.current = objectUrl;
          sourceImageRef.current = image;
          if (!mountedRef.current) return;
          setAsset(newAsset);
          setNotice('');
        } catch (err) {
          if (objectUrl) { try { URL.revokeObjectURL(objectUrl); } catch { /* ignore */ } }
          const msg = err && err.message === 'IMAGE_LOAD_FAILED' ? text('loadImageFailed') : (err && err.message) || String(err);
          setError(text('uploadFailed', { msg }));
        } finally {
          if (mountedRef.current) setUploading(false);
        }
      }

      async function overlayMask(dataUrl) {
        const image = await loadImageUrl(dataUrl);
        const mask = maskCanvasRef.current;
        mask.getContext('2d').drawImage(image, 0, 0, mask.width, mask.height);
      }

      function addCandidate(candidate) {
        if (!candidate || !candidate.box || busy || !maskCanvasRef.current) return;
        setError('');
        pushUndo();
        markManual();
        const box = candidate.box;
        const x = Math.max(0, Math.round(Number(box.x) || 0));
        const y = Math.max(0, Math.round(Number(box.y) || 0));
        const w = Math.min(asset.width - x, Math.round(Number(box.w) || 0));
        const hgt = Math.min(asset.height - y, Math.round(Number(box.h) || 0));
        if (w < 1 || hgt < 1) return;
        const ctx = maskCanvasRef.current.getContext('2d');
        ctx.save();
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(x, y, w, hgt);
        ctx.restore();
        afterMaskChange(false);
      }

      async function autoDetect() {
        if (!asset || busy || !maskCanvasRef.current) return;
        setDetecting(true);
        setError('');
        setNotice(text('detecting'));
        try {
          const data = await request(`/api/assets/${encodeURIComponent(asset.id)}/detect`, { method: 'POST', body: JSON.stringify({}) });
          if (!mountedRef.current) return;
          setDetection(data);
          const meta = data.autoMaskMeta || {};
          const candidates = Array.isArray(data.candidates) ? data.candidates : [];
          const others = candidates.filter((c) => c && c.label !== 'text');
          if (typeof data.autoMaskDataUrl === 'string' && data.autoMaskDataUrl.startsWith('data:image/')) {
            pushUndo();
            await overlayMask(data.autoMaskDataUrl);
            afterMaskChange(false);
            setNotice(text('detectionSaved', {
              count: data.count === undefined ? candidates.length : data.count,
              applied: meta.appliedText === undefined ? candidates.filter((c) => c && c.label === 'text').length : meta.appliedText,
              refined: meta.strokeRefined || 0,
              others: others.length,
            }));
          } else if (!candidates.length) {
            setNotice(text('noCandidates'));
          } else {
            setNotice(text('detectionNoText', { count: data.count === undefined ? candidates.length : data.count }));
          }
        } catch (err) {
          setError(text('detectFailed', { msg: (err && err.message) || String(err) }));
          setNotice('');
        } finally {
          if (mountedRef.current) setDetecting(false);
        }
      }

      async function cancelJob() {
        const id = activeJobRef.current || (job && job.id);
        if (!id || !jobRunning || cancelling) return;
        setCancelling(true);
        try {
          await request(`/api/jobs/${encodeURIComponent(id)}/cancel`, { method: 'POST' });
          if (mountedRef.current) setJob((previous) => ({ ...(previous || {}), message: text('cancelling') }));
        } catch (err) {
          setError((err && err.message) || String(err));
        } finally {
          if (mountedRef.current) setCancelling(false);
        }
      }

      async function runJob(payload) {
        if (!mountedRef.current) return;
        const token = ++jobTokenRef.current;
        lastPayloadRef.current = payload;
        setError('');
        setResult(null);
        setJob({ status: 'queued', progress: 0.01, message: text('submitting') });
        setJobRunning(true);
        setCancelling(false);
        setResultNote('');
        try {
          const created = await request('/api/jobs', { method: 'POST', body: JSON.stringify(payload) });
          if (token !== jobTokenRef.current) return;
          activeJobRef.current = created.id;
          setJob(created);
          for (;;) {
            await sleep(480);
            if (token !== jobTokenRef.current) return;
            const state = await request(`/api/jobs/${encodeURIComponent(created.id)}`);
            if (token !== jobTokenRef.current) return;
            if (state.status === 'done') {
              activeJobRef.current = null;
              setJob(state);
              setJobRunning(false);
              setResult({
                ...(state.result || {}),
                jobId: created.id,
                resultUrl: `${API}/api/jobs/${encodeURIComponent(created.id)}/result?t=${Date.now()}`,
                downloadUrl: `${API}/api/jobs/${encodeURIComponent(created.id)}/download`,
              });
              setResultNote(text('resultNotice'));
              return;
            }
            if (state.status === 'cancelled') {
              activeJobRef.current = null;
              setJob(state);
              setJobRunning(false);
              setNotice(text('cancelled'));
              return;
            }
            if (state.status === 'error') throw new Error(state.error || text('jobFailed'));
            setJob(state);
          }
        } catch (err) {
          if (token !== jobTokenRef.current) return;
          activeJobRef.current = null;
          setJobRunning(false);
          const msg = (err && err.message) || String(err);
          setError(text('failed', { msg }));
          setJob((previous) => ({ ...(previous || {}), status: 'error', error: msg }));
        }
      }

      function runPrimary() {
        if (!asset || busy || !maskCanvasRef.current) return;
        if (!hasMask) { setError(text('noMaskError')); return; }
        if (!rights) { setError(text('noRights')); return; }
        const dil = Number(dilate);
        if (!Number.isInteger(dil) || dil < 0 || dil > 12) { setError(text('invalidDilate')); return; }
        let maskDataUrl;
        try { maskDataUrl = maskExportData(maskCanvasRef.current); } catch (err) { setError(text('failed', { msg: (err && err.message) || String(err) })); return; }
        setReworkCount(0);
        void runJob({ kind: 'image', assetId: asset.id, attestation: true, maskDataUrl, dilate: dil });
      }

      function autoRework() {
        if (!result || !lastPayloadRef.current || busy || manualMode || reworkCount >= MAX_REWORK) return;
        const base = lastPayloadRef.current;
        const current = Number(base.dilate);
        const next = Math.min(12, (Number.isFinite(current) ? current : 2) + 2);
        setDilate(next);
        setReworkCount((value) => value + 1);
        void runJob({ ...base, dilate: next });
      }

      function retryJob() {
        if (!lastPayloadRef.current || busy) return;
        void runJob(lastPayloadRef.current);
      }

      function enterManual() {
        markManual();
      }

      async function downloadResult() {
        if (!result || !result.downloadUrl || downloadBusy) return;
        setDownloadBusy(true);
        setError('');
        try {
          const response = await fetch(result.downloadUrl, { headers: { 'X-Watermark-Client': 'watermark-ai-extension' }, cache: 'no-store' });
          if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
          const blob = await response.blob();
          const url = URL.createObjectURL(blob);
          const link = document.createElement('a');
          link.href = url;
          link.download = result.filename || 'watermark-removed.png';
          link.style.display = 'none';
          document.body.appendChild(link);
          link.click();
          link.remove();
          setTimeout(() => { try { URL.revokeObjectURL(url); } catch { /* ignore */ } }, 30000);
        } catch (err) {
          setError(text('exportFailed', { msg: (err && err.message) || String(err) }));
        } finally {
          if (mountedRef.current) setDownloadBusy(false);
        }
      }

      function onDrop(event) {
        event.preventDefault();
        setDragging(false);
        const files = event.dataTransfer && event.dataTransfer.files;
        if (files && files[0]) void uploadFile(files[0]);
      }

      function onFileInput(event) {
        const file = event.target.files && event.target.files[0];
        event.target.value = '';
        if (file) void uploadFile(file);
      }

      const isReady = ready;
      let statusClass = 'wma-pill';
      let statusText = checkingHealth ? text('statusChecking') : (ready ? text('statusReady') : (health ? text('statusDegraded') : text('statusOffline')));
      if (checkingHealth) { statusClass += ' warn'; } else if (ready) { statusClass += ' ok'; } else { statusClass += ' err'; }
      const accel = health && health.model && health.model.accelerator ? health.model.accelerator : '';
      if (ready && accel) statusText += ` · ${accel}`;

      const header = h('div', { className: 'wma-header' },
        h('div', { className: 'wma-brand' },
          h('div', { className: 'wma-logo' }, h(BrandIcon, { size: 30 })),
          h('div', null,
            h('h1', { className: 'wma-title' }, text('pageTitle')),
            h('p', { className: 'wma-sub' }, text('pageSubtitle')),
          ),
        ),
        h('div', { className: 'wma-header-right' },
          h('span', { className: 'wma-chip' }, text('imgOnly')),
          h('span', { className: statusClass, title: health && health.message ? health.message : '' }, h('i', { className: 'wma-dot' }), statusText),
          h('button', { type: 'button', className: 'wma-btn small', disabled: checkingHealth, onClick: () => { void checkHealth(); } }, text('refresh')),
          h('button', { type: 'button', className: 'wma-btn small ghost', onClick: () => setShowHealth((value) => !value) }, text('healthDetails')),
        ),
      );

      const healthInfo = showHealth && h('div', { className: 'wma-card' },
        h('div', { className: 'wma-card-body' },
          health
            ? h(React.Fragment, null,
                h('div', { className: 'wma-muted' }, `${health.name || 'Watermark AI'} v${health.version || ''} · ${health.message || ''}`),
                h('div', { className: 'wma-muted', style: { marginTop: 4 } }, `${text('modelLabel')}: ${(health.model && health.model.name) || '—'} · ${text('accelLabel')}: ${accel || 'CPU'}`),
                health.model && health.model.providerWarning ? h('div', { className: 'wma-message' }, health.model.providerWarning) : null,
              )
            : h('div', { className: 'wma-muted' }, `${text('backendOfflineDetail')} ${API} · ${healthError || ''}`),
        ),
      );

      const notReadyAlert = !ready && !checkingHealth ? h('div', { className: 'wma-alert', role: 'alert' },
        h('strong', null, text('backendNotReady')),
        h('div', null, text('backendStartLabel')),
        h('div', { style: { margin: '6px 0' } }, h('code', null, text('backendStartCmd'))),
        health && health.message ? h('div', { className: 'wma-muted' }, `${text('notReadyReason')}: ${health.message}`) : null,
        !health && healthError ? h('div', { className: 'wma-muted' }, `${text('backendOfflineDetail')}: ${healthError.replace('BACKEND_UNREACHABLE: ', '')}`) : null,
        h('div', { className: 'wma-muted', style: { marginTop: 6 } }, text('backendNoVenv')),
      ) : null;

      const hero = h('section', { className: 'wma-hero' },
        h('div', null,
          h('h2', null, text('heroTitle')),
          h('p', null, text('heroBody')),
          h('p', { style: { marginTop: 7 } }, text('privacyLine')),
        ),
        h('div', { className: 'wma-steps', 'aria-label': text('quickTitle') },
          [text('quick1'), text('quick2'), text('quick3'), text('quick4')].map((label, index) =>
            h('span', { className: 'wma-step', key: index }, `${index + 1} ${label}`)),
        ),
      );

      const dropzone = h('div', {
        className: `wma-drop${dragging ? ' over' : ''}`,
        role: 'button', tabIndex: isReady ? 0 : -1,
        'aria-disabled': !isReady || busy,
        onClick: () => { if (isReady && !busy) fileInputRef.current?.click(); },
        onKeyDown: (event) => { if ((event.key === 'Enter' || event.key === ' ') && isReady && !busy) { event.preventDefault(); fileInputRef.current?.click(); } },
        onDragOver: (event) => { event.preventDefault(); if (isReady && !busy) setDragging(true); },
        onDragLeave: () => setDragging(false),
        onDrop: (event) => { if (!isReady || busy) { event.preventDefault(); return; } onDrop(event); },
      },
        uploading ? h('span', { className: 'wma-spin' }) : h('div', { className: 'wma-drop-icon' }, h(UploadIcon)),
        h('h3', null, uploading ? text('uploading') : text('uploadTitle')),
        h('span', { className: 'wma-muted' }, text('uploadHint')),
        !uploading ? h('span', { className: 'wma-btn primary', style: { pointerEvents: 'none', marginTop: 6 } }, text('choose')) : null,
      );

      const hiddenInput = h('input', { ref: fileInputRef, type: 'file', accept: 'image/png,image/jpeg,image/webp', style: { display: 'none' }, onChange: onFileInput, 'aria-hidden': true, tabIndex: -1 });

      let workspace = null;
      if (asset && stageDims) {
        const selectedToolHint = tool === 'rect' ? text('toolRectHint') : (tool === 'eraser' ? text('toolEraserHint') : text('toolBrushHint'));
        const stage = h('canvas', {
          ref: stageCanvasRef, className: 'wma-stage', width: stageDims.w, height: stageDims.h,
          'aria-label': text('canvasAria'), role: 'img',
          onPointerDown, onPointerMove,
          onPointerUp: (event) => finishPointer(event, false),
          onPointerCancel: (event) => finishPointer(event, true),
          onLostPointerCapture,
        });
        const previewCard = h('section', { className: 'wma-card', 'aria-label': text('workspaceOf') },
          h('div', { className: 'wma-card-head' },
            h('h3', { className: 'wma-card-title', style: { padding: 0 } }, asset.filename || 'image'),
            h('div', { className: 'wma-inline-actions' },
              h('span', { className: 'wma-muted' }, `${asset.width}×${asset.height} px · ${formatBytes(asset.sizeBytes)}`),
              h('button', { type: 'button', className: 'wma-btn small ghost', disabled: busy, onClick: () => { if (!busy) fileInputRef.current?.click(); } }, text('changeImage')),
            ),
          ),
          h('div', { className: 'wma-stage-wrap' }, stage),
          h('div', { className: 'wma-card-body', style: { paddingTop: 10 } },
            h('div', { className: 'wma-tool-row', role: 'toolbar', 'aria-label': text('toolbarLabel') },
              h(ToolButton, { active: tool === 'brush', disabled: busy, onClick: () => setTool('brush'), title: text('toolBrushHint') }, text('brush')),
              h(ToolButton, { active: tool === 'rect', disabled: busy, onClick: () => setTool('rect'), title: text('toolRectHint') }, text('rect')),
              h(ToolButton, { active: tool === 'eraser', disabled: busy, onClick: () => setTool('eraser'), title: text('toolEraserHint') }, text('eraser')),
              h('span', { className: 'wma-range' }, text('brushSize'), h('input', { type: 'range', min: 4, max: 160, step: 2, value: brushSize, disabled: busy || tool === 'rect', 'aria-label': text('brushSize'), onChange: (event) => setBrushSize(Number(event.target.value)) }), h('span', { className: 'wma-muted' }, `${brushSize}px`)),
              h('span', { className: 'wma-sep' }),
              h('button', { type: 'button', className: 'wma-btn small', disabled: busy || history.undo === 0, onClick: () => { void undoMask(); } }, text('undo')),
              h('button', { type: 'button', className: 'wma-btn small', disabled: busy || history.redo === 0, onClick: () => { void redoMask(); } }, text('redo')),
              h('button', { type: 'button', className: 'wma-btn small danger', disabled: busy || !hasMask, onClick: clearMaskAction }, text('clearMask')),
            ),
            h('div', { className: 'wma-tool-hint' }, selectedToolHint),
            h('div', { className: 'wma-tool-hint', style: { paddingTop: 0 } },
              h('span', { className: `wma-chip${manualMode ? ' manual' : ''}` }, manualMode ? text('modeManual') : text('modeAuto')),
              ' ',
              h('span', { className: `wma-chip${hasMask ? ' ok' : ''}` }, hasMask ? text('hasMask') : text('noMask')),
              manualMode ? ` · ${text('manualHint')}` : '',
            ),
          ),
        );

        const detectionBlock = h(React.Fragment, null,
          h('h3', { className: 'wma-card-title' }, text('sectionDetect')),
          h('p', { className: 'wma-intro' }, text('detectionIntro')),
          h('button', { type: 'button', className: 'wma-btn secondary block', disabled: busy, onClick: () => { void autoDetect(); }, style: { width: '100%' } },
            detecting ? h('span', { className: 'wma-spin' }) : null, detecting ? text('detecting') : text('autoDetect')),
          notice ? h('div', { className: 'wma-message', role: 'status' }, notice) : null,
          otherCandidates.length ? h('div', { style: { marginTop: 10 } },
            h('div', { className: 'wma-muted', style: { fontWeight: 600 } }, text('candidatesLabel')),
            h('div', { className: 'wma-cands' }, otherCandidates.map((candidate, index) => {
              const label = candidate.label === 'logo' ? text('candidateLogo') : text('candidateOverlay');
              const conf = typeof candidate.confidence === 'number' ? Math.round(candidate.confidence * 100) : 0;
              return h('div', { className: 'wma-cand', key: index },
                h('span', null, `${label} · ${text('candidateConf')} ${conf}%`),
                h('button', { type: 'button', className: 'wma-btn small', disabled: busy, onClick: () => addCandidate(candidate) }, text('addCandidate')),
              );
            })),
          ) : null,
        );

        const jobBlock = jobRunning ? h('div', { style: { marginTop: 10 } },
          h('div', { className: 'wma-progress', role: 'progressbar', 'aria-label': text('progress'), 'aria-valuemin': 0, 'aria-valuemax': 100, 'aria-valuenow': Math.round((Number(job && job.progress) || 0) * 100) }, h('i', { style: { width: `${Math.max(2, Math.round((Number(job && job.progress) || 0) * 100))}%` } })),
          h('div', { className: 'wma-jobrow' },
            h('span', null, (job && job.message) || text('running')),
            h('button', { type: 'button', className: 'wma-btn small danger', disabled: cancelling || !job || !job.id, onClick: () => { void cancelJob(); } }, text('cancel')),
          ),
        ) : null;

        const errorBlock = error ? h('div', { className: 'wma-error', role: 'alert' }, error, !jobRunning && lastPayloadRef.current && job && job.status === 'error' ? h('div', { style: { marginTop: 6 } }, h('button', { type: 'button', className: 'wma-btn small', onClick: retryJob }, text('retry'))) : null) : null;

        const resultBlock = result ? h('div', { className: 'wma-card wma-result', style: { gridColumn: '1 / -1' } },
          h('div', { className: 'wma-card-body' },
            h('div', { className: 'wma-result-bar', style: { marginTop: 0 } },
              h('div', null,
                h('h3', { className: 'wma-card-title', style: { padding: 0 } }, text('resultTitle')),
                h('div', { className: 'wma-muted' }, text('resultSummary', { w: result.width, h: result.height, sec: result.processingSeconds, model: result.model || 'LaMa' })),
              ),
              h('div', { className: 'wma-inline-actions' },
                h('button', { type: 'button', className: 'wma-btn primary', disabled: downloadBusy, onClick: () => { void downloadResult(); } }, downloadBusy ? text('downloading') : text('download')),
              ),
            ),
            h('div', { className: 'wma-result-grid' },
              h('div', { className: 'wma-result-item' }, h('h4', null, text('original')), h('img', { src: sourceUrlRef.current, alt: text('original') })),
              h('div', { className: 'wma-result-item' }, h('h4', null, text('repaired')), h('img', { src: result.resultUrl, alt: text('repaired') })),
            ),
            !manualMode && resultNote ? h('div', { className: 'wma-message', role: 'status' }, resultNote) : null,
            !manualMode && reworkCount < MAX_REWORK ? h('div', { className: 'wma-rework' },
              h('p', null, h('strong', null, text('reworkTitle')), ' ', text('reworkHint')),
              h('div', { className: 'wma-rework-actions' },
                h('button', { type: 'button', className: 'wma-btn secondary small', disabled: busy, onClick: autoRework }, text('rework', { n: MAX_REWORK - reworkCount })),
                h('button', { type: 'button', className: 'wma-btn ghost small', onClick: enterManual }, text('manualBtn')),
              ),
            ) : h('div', { className: 'wma-rework' },
              h('p', null, manualMode ? text('manualResultHint') : text('reworkExhausted')),
              manualMode ? null : h('div', { className: 'wma-rework-actions' }, h('button', { type: 'button', className: 'wma-btn ghost small', onClick: enterManual }, text('manualBtn'))),
            ),
          ),
        ) : null;

        const controlsCard = h('section', { className: 'wma-card' },
          h('div', { className: 'wma-card-body' },
            detectionBlock,
            h('div', { className: 'wma-divider' }),
            h('h3', { className: 'wma-section-title' }, text('sectionRepair')),
            h('div', { className: 'wma-field' },
              h('label', { htmlFor: 'wma-dilate' }, text('dilate')),
              h('input', { id: 'wma-dilate', className: 'wma-input wma-num', type: 'number', min: 0, max: 12, step: 1, value: dilate, disabled: busy, 'aria-label': text('dilate'), onChange: (event) => setDilate(event.target.value === '' ? '' : Number(event.target.value)) }),
              h('span', { className: 'wma-muted' }, text('dilateHint')),
            ),
            h('label', { className: 'wma-check' }, h('input', { type: 'checkbox', checked: rights, onChange: (event) => setRights(event.target.checked) }), h('span', null, text('rights'))),
            h('button', { type: 'button', className: 'wma-btn primary block', disabled: busy || !hasMask || !rights, onClick: runPrimary, style: { width: '100%' } }, jobRunning ? text('running') : text('run')),
            jobBlock,
            errorBlock,
            resultBlock ? null : null,
          ),
        );

        workspace = h(React.Fragment, null,
          h('canvas', { ref: maskCanvasRef, width: asset.width, height: asset.height, style: { display: 'none' }, 'aria-hidden': true }),
          h('div', { className: 'wma-grid' }, previewCard, controlsCard),
          resultBlock,
        );
      }

      return h(React.Fragment, null,
        h('style', null, css),
        h('div', { className: 'wma-page' },
          h('div', { className: 'wma-inner' },
            header,
            healthInfo,
            notReadyAlert,
            !asset ? hero : null,
            hiddenInput,
            uploading || !asset ? dropzone : workspace,
            h('div', { className: 'wma-footer' },
              h('span', null, text('devHint')),
            ),
          ),
        ),
      );
    }

    return {
      inject: ['slots', 'locale'],
      apply(ctx) {
        ctx.effect(() => ctx.locale.register(NS, { zh, en }), 'watermark-ai: locale dictionaries');
        const t = ctx.locale.bind(NS);
        ctx.slots.inject('main', () => ctx.slots.register({
          name: 'main', key: 'dsh-watermark-ai', locale: NS,
        }, () => h(WatermarkPanel, { t })));
        ctx.slots.inject('sidebar.panellist', () => ctx.slots.register({
          name: 'sidebar.panellist', id: 'dsh-watermark-ai', order: 30, label: () => t('nav'), locale: NS,
        }, (owner = {}) => h(NavIcon, { size: owner.size || 16 })));
      },
    };
  },
});
