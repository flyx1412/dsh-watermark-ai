/**
 * 去水印 AI — extension app controller.
 *
 * Vanilla ES module, no external dependencies or network resources.  The
 * extension page edits masks on local canvases and talks only to the backend
 * URL configured by the user (default: http://127.0.0.1:8765).
 */
import {
  ApiClient, ApiError, getBackendUrl, saveBackendUrl, requestBackendPermission,
  normalizeBackendUrl, isLocalBackend, DEFAULT_BACKEND,
} from './js/api.js';

const $ = (id) => document.getElementById(id);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const nextFrame = () => new Promise((resolve) => requestAnimationFrame(() => resolve(null)));

const DEFAULT_LIMITS = {
  imageMaxSide: 4096, videoMaxDurationSeconds: 60, videoMaxSide: 1920,
  videoMaxPixels: 1920 * 1080, videoMaxFrames: 3600,
  maxUploadMb: 512, maxImageUploadMb: 128, retentionHours: 24,
};
const IMAGE_EXT = new Set(['png', 'jpg', 'jpeg', 'webp']);
const VIDEO_EXT = new Set(['mp4', 'webm', 'mov', 'm4v', 'mkv', 'avi', 'wmv', 'flv', 'mpg', 'mpeg', 'ts', 'mts', 'm2ts', '3gp']);
const MAX_UNDO = 24;

const dom = {
  healthBadge: $('healthBadge'), btnRefreshHealth: $('btnRefreshHealth'), btnSettings: $('btnSettings'),
  btnClearCache: $('btnClearCache'), settingsPanel: $('settingsPanel'), backendUrlInput: $('backendUrlInput'),
  btnSaveSettings: $('btnSaveSettings'), btnTestBackend: $('btnTestBackend'), settingsMessage: $('settingsMessage'),
  remoteWarning: $('remoteWarning'), healthAlert: $('healthAlert'), tabs: [...document.querySelectorAll('.tab-btn')],
  uploadCard: $('uploadCard'), dropZone: $('dropZone'), dropTitle: $('dropTitle'), dropHint: $('dropHint'),
  fileInput: $('fileInput'), btnChoose: $('btnChoose'), uploadError: $('uploadError'), sourceVideo: $('sourceVideo'),
  workspace: $('workspace'), fileName: $('fileName'), fileMeta: $('fileMeta'), btnChangeFile: $('btnChangeFile'),
  stageCanvas: $('stageCanvas'), stageWrap: $('stageCanvas').parentElement, stageLoading: $('stageLoading'),
  stageStatus: $('stageStatus'), maskToolbar: $('maskToolbar'), toolBrush: $('toolBrush'), toolRect: $('toolRect'),
  toolEraser: $('toolEraser'), brushSize: $('brushSize'), brushSizeValue: $('brushSizeValue'), btnUndo: $('btnUndo'),
  btnRedo: $('btnRedo'), btnClearMask: $('btnClearMask'), toolHint: $('toolHint'), videoControls: $('videoControls'),
  btnPlay: $('btnPlay'), btnFramePrev: $('btnFramePrev'), btnFrameNext: $('btnFrameNext'), timeline: $('timeline'),
  timeLabel: $('timeLabel'), btnSaveKeyframe: $('btnSaveKeyframe'), keyframeStatus: $('keyframeStatus'),
  maskStateBadge: $('maskStateBadge'), btnAutoDetect: $('btnAutoDetect'), detectionMessage: $('detectionMessage'),
  maskModeBadge: $('maskModeBadge'), btnManualMode: $('btnManualMode'),
  candidateList: $('candidateList'), dilateInput: $('dilateInput'), videoQualityField: $('videoQualityField'), qualityInput: $('qualityInput'),
  rightsCheck: $('rightsCheck'), btnRemove: $('btnRemove'),
  jobPanel: $('jobPanel'), progressBar: $('progressBar'), progressTrack: $('progressBar').parentElement,
  jobMessage: $('jobMessage'), btnCancel: $('btnCancel'), btnRetry: $('btnRetry'), errorBox: $('errorBox'),
  resultPanel: $('resultPanel'), resultSummary: $('resultSummary'), btnDownload: $('btnDownload'),
  reworkBox: $('reworkBox'), reworkHint: $('reworkHint'), btnReworkAuto: $('btnReworkAuto'), btnReworkManual: $('btnReworkManual'),
  exportHint: $('exportHint'), compareSection: $('compareSection'), compareTitle: $('compareTitle'),
  compareBody: $('compareBody'), toast: $('toast'),
};

const state = {
  kind: 'image',
  api: new ApiClient(DEFAULT_BACKEND),
  health: null,
  limits: { ...DEFAULT_LIMITS },
  healthChecking: false,
  file: null,
  originalUrl: null,
  asset: null,
  sourceWidth: 0, sourceHeight: 0,
  image: null,
  videoPlayable: false, fps: 0, frameCount: 0, frameDuration: 0, currentFrame: 0, isPlaying: false,
  playRaf: 0, seeking: false, seekToken: 0, bitmapToken: 0, videoBitmap: null,
  stageW: 0, stageH: 0,
  maskCanvas: document.createElement('canvas'),
  maskTmp: document.createElement('canvas'),
  maskCheck: document.createElement('canvas'),
  hasMask: false,
  tool: 'brush', brushSize: 24,
  drawing: false, dragStart: null, dragCurrent: null, lastPoint: null, activePointerId: null,
  histories: new Map(), // image -> {undo,redo}; video: "f:<frameIndex>" -> {undo,redo}
  videoKeyframes: new Map(), // frame index -> data URL of white opaque mask on transparent
  latestDetection: null, appliedCandidates: new Set(), detecting: false, autoMaskMeta: null,
  manualMode: false, autoReworkCount: 0,
  uploading: false, jobRunning: false, jobToken: 0, activeJobId: null, lastJobPayload: null,
  lastResult: null, retryAvailable: false, cancelling: false,
};
// Automatic rework attempts after an unsatisfying result before we hand the
// task to the user.  Initial attempt + 2 automatic reworks = 3 auto results.
const AUTO_REWORK_LIMIT = 2;
state.maskCtx = state.maskCanvas.getContext('2d');
state.maskTmpCtx = state.maskTmp.getContext('2d');
state.maskCheckCtx = state.maskCheck.getContext('2d', { willReadFrequently: true });
state.stageCtx = dom.stageCanvas.getContext('2d');
let toastTimer = 0;

// ---------------------------------------------------------------------------
// formatting and small helpers

function formatBytes(bytes) {
  const n = Number(bytes) || 0;
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}

function formatSeconds(s) {
  return `${(Number(s) || 0).toFixed(2)} s`;
}

function formatFileMeta(asset) {
  if (asset.kind === 'image') {
    return `${asset.width} × ${asset.height} px · ${String(asset.format || '').toUpperCase()} · ${formatBytes(asset.sizeBytes)}`;
  }
  return `${asset.width} × ${asset.height} px · ${Number(asset.fps).toFixed(2)} fps · ${formatSeconds(asset.durationSeconds)} · ${asset.frameCountEstimate} 帧 · ${asset.hasAudio ? '有音轨' : '无音轨'} · ${formatBytes(asset.sizeBytes)}`;
}

function showToast(message, isError = false) {
  window.clearTimeout(toastTimer);
  dom.toast.textContent = message;
  dom.toast.className = `toast${isError ? ' error' : ''}`;
  dom.toast.hidden = false;
  toastTimer = window.setTimeout(() => { dom.toast.hidden = true; }, isError ? 7000 : 3600);
}

function showUploadError(message) {
  dom.uploadError.textContent = message;
  dom.uploadError.hidden = !message;
}
function hideUploadError() { dom.uploadError.hidden = true; dom.uploadError.textContent = ''; }

function showError(message) {
  dom.errorBox.textContent = message;
  dom.errorBox.hidden = !message;
}
function hideError() { dom.errorBox.textContent = ''; dom.errorBox.hidden = true; }

function setStageLoading(message) {
  dom.stageLoading.textContent = message || '';
  dom.stageLoading.hidden = !message;
}

function setHealthBadge(kind, text) {
  dom.healthBadge.className = `health-badge ${kind}`;
  dom.healthBadge.textContent = text;
}

function isHealthReady() {
  return !!(state.health && state.health.status === 'ok' && state.health.model?.ready === true && state.health.ffmpeg?.available !== false);
}

function acceleratorLabel(health = state.health) {
  const model = health?.model || {};
  if (model.accelerator) return model.accelerator;
  const providers = model.providers || [];
  if (providers.includes('CUDAExecutionProvider')) return 'GPU (CUDA)';
  if (providers.includes('DmlExecutionProvider')) return 'GPU (DirectML)';
  return 'CPU';
}

function el(tag, className = '', text = undefined) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function detectFileKind(file) {
  const ext = (file.name.includes('.') ? file.name.split('.').pop() : '').toLowerCase();
  if (IMAGE_EXT.has(ext)) return 'image';
  if (VIDEO_EXT.has(ext)) return 'video';
  if ((file.type || '').startsWith('image/') && IMAGE_EXT.has((file.type.split('/')[1] || '').replace('jpeg', 'jpeg'))) return 'image';
  return null;
}

// ---------------------------------------------------------------------------
// settings and health

function updateRemoteWarning() {
  let normalized = null;
  try { normalized = normalizeBackendUrl(dom.backendUrlInput.value); } catch { /* incomplete typing */ }
  dom.remoteWarning.hidden = !(normalized && !isLocalBackend(normalized));
}

function applyLimitsToUI() {
  state.limits = { ...DEFAULT_LIMITS, ...(state.limits || {}) };
  updateDropCopy();
}

function updateDropCopy() {
  const limits = state.limits || DEFAULT_LIMITS;
  const image = state.kind === 'image';
  dom.dropTitle.textContent = state.uploading ? '正在检查并上传素材…' : (image ? '拖入图片，或点击选择' : '拖入视频，或点击选择');
  dom.dropHint.textContent = image
    ? `支持 PNG / JPEG / WebP · 单边不超过 ${limits.imageMaxSide} 像素`
    : `支持 MP4 / WebM / MOV · 最长 ${limits.videoMaxDurationSeconds} 秒 · 1080p 以内（单边 ≤ ${limits.videoMaxSide}，总像素 ≤ ${limits.videoMaxPixels}）`;
  dom.btnChoose.textContent = image ? '选择图片' : '选择视频';
  dom.fileInput.accept = image
    ? '.png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp'
    : '.mp4,.webm,.mov,.m4v,.mkv,.avi,video/mp4,video/webm,video/quicktime';
  dom.dropZone.setAttribute('aria-label', image ? '拖入图片或点击选择图片' : '拖入视频或点击选择视频');
}

async function checkHealth(manual = false) {
  if (state.healthChecking) return;
  state.healthChecking = true;
  setHealthBadge('checking', '正在检查处理后端…');
  dom.btnRefreshHealth.disabled = true;
  try {
    const base = await getBackendUrl();
    state.api = new ApiClient(base);
    if (!dom.backendUrlInput.value) dom.backendUrlInput.value = base;
    const health = await state.api.health(45000);
    state.health = health;
    state.limits = { ...DEFAULT_LIMITS, ...(health.limits || {}) };
    updateDropCopy();
    if (isHealthReady()) {
      const accel = acceleratorLabel(health);
      setHealthBadge('ok', isLocalBackend(base) ? `后端就绪 · LaMa 已加载 · ${accel} · 本地处理` : `后端就绪 · ${accel} · 远程后端`);
      const providerWarning = health.model?.providerWarning;
      if (providerWarning) {
        dom.healthAlert.className = 'alert';
        dom.healthAlert.textContent = providerWarning;
        dom.healthAlert.hidden = false;
      } else {
        dom.healthAlert.hidden = true;
      }
      if (manual) showToast(`后端连接成功，LaMa 已就绪（${accel}）。`);
    } else {
      setHealthBadge('error', '后端已连接，但尚未就绪');
      dom.healthAlert.className = 'alert';
      dom.healthAlert.textContent = health.message || '后端模型或依赖尚未就绪，请查看 README 的“安装与启动 / 模型配置”。';
      dom.healthAlert.hidden = false;
      if (manual) showToast(health.message || '后端尚未就绪', true);
    }
  } catch (error) {
    state.health = null;
    setHealthBadge('error', '无法连接处理后端');
    dom.healthAlert.className = 'alert error';
    dom.healthAlert.textContent = `${error.message}\n\n首次使用：请先在项目根目录运行 scripts\\setup.ps1 安装依赖并运行 scripts\\fetch-model.ps1 获取模型，然后运行 scripts\\start.ps1 启动后端；详见 README.md「安装、模型与启动」。`;
    dom.healthAlert.hidden = false;
    if (manual) showToast(error.message, true);
  } finally {
    state.healthChecking = false;
    dom.btnRefreshHealth.disabled = false;
    updateActionButtons();
  }
}

async function testBackendFromInput() {
  let normalized;
  try { normalized = normalizeBackendUrl(dom.backendUrlInput.value); }
  catch (error) { dom.settingsMessage.textContent = error.message; return; }
  try {
    await requestBackendPermission(normalized);
    dom.settingsMessage.textContent = `正在测试 ${normalized} …`;
    const health = await new ApiClient(normalized).health(45000);
    if (health.status === 'ok' && health.model?.ready) {
      dom.settingsMessage.textContent = `连接成功：${normalized} · 模型已加载（${acceleratorLabel(health)}：${(health.model.providers || []).join(', ') || 'CPU'}）。`;
    } else {
      dom.settingsMessage.textContent = `已连接 ${normalized}，但尚未就绪：${health.message || '请查看 README。'}`;
    }
  } catch (error) {
    dom.settingsMessage.textContent = `连接失败：${error.message}`;
  }
}

async function saveSettings() {
  if (state.jobRunning) { showToast('任务正在运行，请先等待完成或取消，再切换后端。', true); return; }
  let normalized;
  try { normalized = normalizeBackendUrl(dom.backendUrlInput.value); }
  catch (error) { dom.settingsMessage.textContent = error.message; return; }
  const previous = state.api?.base;
  try {
    dom.settingsMessage.textContent = '正在确认访问权限…';
    await requestBackendPermission(normalized);
    await saveBackendUrl(normalized);
    dom.backendUrlInput.value = normalized;
    state.api = new ApiClient(normalized);
    updateRemoteWarning();
    if (previous && previous !== normalized) {
      state.health = null;
      resetWorkspace();
      showToast('已切换处理后端，请重新选择素材。');
    }
    dom.settingsMessage.textContent = '设置已保存，正在检查后端…';
    await checkHealth(false);
    if (state.health && isHealthReady()) dom.settingsMessage.textContent = `设置已保存，后端就绪：${normalized}`;
    else dom.settingsMessage.textContent = `设置已保存，但后端尚未就绪：${state.health?.message || '无法连接'}`;
  } catch (error) {
    dom.settingsMessage.textContent = error.message;
    showToast(error.message, true);
  }
}

// ---------------------------------------------------------------------------
// workspace reset / tabs / upload

function syncTabs() {
  for (const tab of dom.tabs) {
    const active = tab.dataset.kind === state.kind;
    tab.classList.toggle('active', active);
    tab.setAttribute('aria-selected', active ? 'true' : 'false');
  }
}

function stopPlayback() {
  if (state.playRaf) cancelAnimationFrame(state.playRaf);
  state.playRaf = 0;
  state.isPlaying = false;
  try { dom.sourceVideo.pause(); } catch { /* ignore */ }
}

function clearCompare() {
  dom.compareBody.replaceChildren();
  dom.compareSection.hidden = true;
  dom.compareTitle.textContent = '处理后预览与前后对比';
}

function resetWorkspace() {
  state.jobToken += 1;
  state.jobRunning = false;
  state.uploading = false;
  state.detecting = false;
  state.retryAvailable = false;
  state.cancelling = false;
  state.activeJobId = null;
  state.lastJobPayload = null;
  state.lastResult = null;
  state.seekToken += 1;
  state.bitmapToken += 1;
  state.seeking = false;
  stopPlayback();
  if (state.videoBitmap) { try { state.videoBitmap.close?.(); } catch { /* ignore */ } }
  state.videoBitmap = null;
  try {
    dom.sourceVideo.removeAttribute('src');
    dom.sourceVideo.load();
  } catch { /* ignore */ }
  if (state.originalUrl) {
    try { URL.revokeObjectURL(state.originalUrl); } catch { /* ignore */ }
  }
  state.originalUrl = null;
  state.file = null;
  state.asset = null;
  state.image = null;
  state.sourceWidth = 0; state.sourceHeight = 0;
  state.videoPlayable = false;
  state.fps = 0; state.frameCount = 0; state.frameDuration = 0; state.currentFrame = 0;
  state.stageW = 0; state.stageH = 0;
  state.maskCanvas.width = 0; state.maskCanvas.height = 0;
  state.maskTmp.width = 0; state.maskTmp.height = 0;
  state.maskCheck.width = 0; state.maskCheck.height = 0;
  state.hasMask = false;
  state.tool = 'brush';
  state.drawing = false; state.dragStart = null; state.dragCurrent = null; state.lastPoint = null; state.activePointerId = null;
  state.histories.clear();
  state.videoKeyframes.clear();
  state.latestDetection = null;
  state.appliedCandidates.clear();
  state.autoMaskMeta = null;
  state.manualMode = false;
  state.autoReworkCount = 0;
  dom.stageCanvas.width = 1; dom.stageCanvas.height = 1;
  dom.stageCanvas.style.width = '';
  dom.workspace.hidden = true;
  dom.uploadCard.hidden = false;
  dom.videoControls.hidden = true;
  dom.jobPanel.hidden = true;
  dom.errorBox.hidden = true;
  dom.resultPanel.hidden = true;
  dom.errorBox.textContent = '';
  dom.jobMessage.textContent = '';
  dom.progressBar.style.width = '0%';
  dom.progressTrack.setAttribute('aria-valuenow', '0');
  dom.resultSummary.textContent = '';
  dom.reworkBox.hidden = true;
  dom.reworkHint.textContent = '';
  dom.btnReworkAuto.hidden = false;
  dom.fileName.textContent = '';
  dom.fileMeta.textContent = '';
  dom.stageStatus.textContent = '';
  setStageLoading('');
  dom.timeline.max = '0'; dom.timeline.value = '0';
  dom.timeLabel.textContent = '0.00 / 0.00 s';
  dom.keyframeStatus.textContent = '';
  dom.candidateList.replaceChildren();
  dom.detectionMessage.textContent = '';
  dom.btnRetry.hidden = true;
  dom.btnCancel.hidden = true;
  dom.btnCancel.disabled = true;
  clearCompare();
  setToolUI('brush');
  updateDropCopy();
  updateMaskStateBadge();
  updateMaskModeBadge();
  updateReworkUI();
  updateActionButtons();
}

function setKind(kind) {
  if (state.kind === kind) return;
  if (state.jobRunning || state.detecting) { showToast('当前有任务或检测在进行，请先等待或取消。', true); return; }
  state.kind = kind;
  syncTabs();
  resetWorkspace();
}

function chooseFile() {
  if (state.jobRunning || state.uploading || state.detecting) return;
  dom.fileInput.value = '';
  dom.fileInput.click();
}

function setUploadBusy(busy) {
  state.uploading = busy;
  dom.dropZone.classList.toggle('uploading', busy);
  updateDropCopy();
  updateActionButtons();
}

async function handleFile(file) {
  if (!file) return;
  if (state.jobRunning) { showToast('任务正在运行，请先等待完成或取消。', true); return; }
  if (state.uploading) return;
  hideUploadError();
  const kind = detectFileKind(file);
  if (!kind) {
    showUploadError('不支持的文件类型。图片请选择 PNG / JPEG / WebP；视频请选择 MP4 / WebM / MOV。');
    return;
  }
  if (kind !== state.kind) { state.kind = kind; syncTabs(); updateDropCopy(); }
  resetWorkspace();
  hideUploadError();
  setUploadBusy(true);
  try {
    const base = await getBackendUrl();
    if (!state.api || state.api.base !== base) state.api = new ApiClient(base);
    const asset = await state.api.uploadAsset(file);
    setUploadBusy(false);
    state.file = file;
    if (asset.kind !== state.kind) { state.kind = asset.kind; syncTabs(); updateDropCopy(); }
    await prepareAssetView(asset);
  } catch (error) {
    setUploadBusy(false);
    resetWorkspace();
    const message = error?.message || String(error);
    showUploadError(message);
    showToast(message, true);
    if (error instanceof ApiError && error.status === 0) void checkHealth(false);
  }
}

// ---------------------------------------------------------------------------
// asset preview / stage

function computeStageSize() {
  const wrapW = Math.max(260, dom.stageWrap.clientWidth || 900);
  const maxW = Math.min(1000, Math.max(260, wrapW - 2));
  const maxH = 620;
  const scale = Math.min(maxW / state.sourceWidth, maxH / state.sourceHeight);
  state.stageW = Math.max(1, Math.round(state.sourceWidth * scale));
  state.stageH = Math.max(1, Math.round(state.sourceHeight * scale));
  dom.stageCanvas.width = state.stageW;
  dom.stageCanvas.height = state.stageH;
  dom.stageCanvas.style.width = `${state.stageW}px`;
  state.maskTmp.width = state.stageW;
  state.maskTmp.height = state.stageH;
}

function setBrushUI(defaultSize = null) {
  const maxDim = Math.max(state.sourceWidth, state.sourceHeight) || 1000;
  const maxBrush = Math.max(60, Math.round(maxDim * 0.2));
  dom.brushSize.max = String(maxBrush);
  if (defaultSize !== null) {
    const evenSize = Math.round(defaultSize / 2) * 2;
    state.brushSize = Math.max(2, Math.min(maxBrush, evenSize));
    dom.brushSize.value = String(state.brushSize);
  } else if (state.brushSize > maxBrush) {
    state.brushSize = maxBrush;
    dom.brushSize.value = String(state.brushSize);
  }
  dom.brushSizeValue.textContent = String(Math.round(state.brushSize));
}

function setToolUI(tool) {
  state.tool = tool;
  for (const btn of [dom.toolBrush, dom.toolRect, dom.toolEraser]) {
    btn.classList.toggle('active', btn.dataset.tool === tool);
    btn.setAttribute('aria-pressed', btn.dataset.tool === tool ? 'true' : 'false');
  }
  dom.toolHint.textContent = tool === 'rect'
    ? '矩形工具：按住并拖出一个完全包住水印的矩形；松开即加入蒙版。'
    : tool === 'eraser'
      ? '删除 / 橡皮：在红色蒙版上涂抹即可擦除；不会修改原图。'
      : '画刷：用笔刷涂抹水印区域（红色为蒙版）。半透明或旋转水印建议沿笔画细涂，背景保留更好。';
}

function loadImageElement(url) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error('浏览器无法解码该图片预览，请确认文件有效。'));
    img.src = url;
  });
}

function waitMediaEvent(target, eventName, timeoutMs) {
  return new Promise((resolve) => {
    let done = false;
    const finish = (ok) => {
      if (done) return;
      done = true;
      window.clearTimeout(timer);
      target.removeEventListener(eventName, onEvent);
      target.removeEventListener('error', onError);
      resolve(ok);
    };
    const onEvent = () => finish(true);
    const onError = () => finish(false);
    const timer = window.setTimeout(() => finish(false), timeoutMs);
    target.addEventListener(eventName, onEvent, { once: true });
    target.addEventListener('error', onError, { once: true });
  });
}

async function prepareVideoPreview() {
  const video = dom.sourceVideo;
  state.originalUrl = URL.createObjectURL(state.file);
  video.muted = true;
  video.preload = 'auto';
  video.src = state.originalUrl;
  state.videoPlayable = false;
  // Attach the event promises before calling load() so a fast local decode cannot be missed.
  const metaPromise = waitMediaEvent(video, 'loadedmetadata', 15000);
  const dataPromise = waitMediaEvent(video, 'loadeddata', 15000);
  try { video.load(); } catch { /* ignore */ }
  const metaOk = await metaPromise;
  if (!metaOk || !video.videoWidth) return false;
  const dataOk = await dataPromise;
  if (!dataOk && video.readyState < 2) return false;
  state.videoPlayable = true;
  return true;
}

async function prepareAssetView(asset) {
  state.asset = asset;
  state.sourceWidth = asset.width;
  state.sourceHeight = asset.height;
  dom.fileName.textContent = asset.filename || '素材';
  dom.fileMeta.textContent = formatFileMeta(asset);
  dom.workspace.hidden = false;
  dom.uploadCard.hidden = true;
  dom.stageStatus.textContent = asset.kind === 'image'
    ? `原图 ${asset.width}×${asset.height}。使用左侧工具绘制蒙版；灰色棋盘格区域表示透明。`
    : `逐帧编辑模式：先在 0.00 秒处画出初始蒙版。`;
  await nextFrame();
  computeStageSize();
  state.maskCanvas.width = state.sourceWidth;
  state.maskCanvas.height = state.sourceHeight;
  state.maskCtx.clearRect(0, 0, state.sourceWidth, state.sourceHeight);
  state.maskTmp.width = state.stageW;
  state.maskTmp.height = state.stageH;
  state.hasMask = false;
  state.histories.clear();
  state.videoKeyframes.clear();
  state.latestDetection = null;
  state.appliedCandidates.clear();
  state.autoMaskMeta = null;
  state.manualMode = false;
  state.autoReworkCount = 0;
  state.detecting = false;
  state.retryAvailable = false;
  state.lastResult = null;
  state.lastJobPayload = null;
  state.activeJobId = null;
  dom.resultPanel.hidden = true;
  dom.jobPanel.hidden = true;
  dom.reworkBox.hidden = true;
  dom.btnReworkAuto.hidden = false;
  hideError();
  clearCompare();
  updateMaskModeBadge();
  updateReworkUI();
  setToolUI('brush');
  setStageLoading('正在加载预览…');

  if (asset.kind === 'image') {
    dom.videoControls.hidden = true;
    state.fps = 0; state.frameCount = 0; state.currentFrame = 0;
    state.originalUrl = URL.createObjectURL(state.file);
    try {
      state.image = await loadImageElement(state.originalUrl);
    } catch (error) {
      setStageLoading('');
      throw error;
    }
    setBrushUI(Math.round(Math.max(state.sourceWidth, state.sourceHeight) * 0.022));
    setStageLoading('');
    drawStage();
    await refreshMaskState();
    updateMaskStateBadge();
    updateMaskModeBadge();
    updateReworkUI();
    updateActionButtons();
    return;
  }

  dom.videoControls.hidden = false;
  state.fps = Number(asset.fps) || 30;
  state.frameDuration = 1 / state.fps;
  state.frameCount = Math.max(1, Number(asset.frameCountEstimate) || Math.round((Number(asset.durationSeconds) || 1) * state.fps));
  state.currentFrame = 0;
  state.videoKeyframes.clear();
  state.histories.clear();
  dom.timeline.min = '0';
  dom.timeline.max = String(Math.max(0, state.frameCount - 1));
  dom.timeline.step = '1';
  dom.timeline.value = '0';
  setBrushUI(Math.round(Math.max(state.sourceWidth, state.sourceHeight) * 0.022));
  const playable = await prepareVideoPreview();
  state.videoPlayable = playable;
  if (playable) {
    setStageLoading('');
  } else {
    dom.stageStatus.textContent = '浏览器无法直接解码此视频，已启用后端逐帧预览模式；仍可编辑蒙版并处理。';
    showToast('浏览器不能直接播放此视频，已启用后端逐帧预览（可用时间轴/上一帧/下一帧）。');
  }
  await seekToFrame(0, { forceMaskReload: true });
  updateVideoControlsUI();
  updateMaskStateBadge();
  updateMaskModeBadge();
  updateReworkUI();
  updateActionButtons();
}

function drawStage() {
  const ctx = state.stageCtx;
  const W = state.stageW, H = state.stageH;
  if (!ctx || W < 1 || H < 1) return;
  ctx.clearRect(0, 0, W, H);
  let drew = false;
  if (state.kind === 'image' && state.image) {
    try { ctx.drawImage(state.image, 0, 0, W, H); drew = true; } catch { /* ignore */ }
  } else if (state.kind === 'video') {
    if (!state.isPlaying && state.seeking) {
      // keep previous/placeholder until the target frame arrives
    }
    if (state.videoPlayable && dom.sourceVideo && dom.sourceVideo.readyState >= 2 && !(state.seeking && !state.isPlaying)) {
      try { ctx.drawImage(dom.sourceVideo, 0, 0, W, H); drew = true; } catch { /* ignore */ }
    } else if (state.videoBitmap) {
      try { ctx.drawImage(state.videoBitmap, 0, 0, W, H); drew = true; } catch { /* ignore */ }
    }
    if (!drew) {
      ctx.fillStyle = '#12252e';
      ctx.fillRect(0, 0, W, H);
    }
  }
  if (!drew && state.kind === 'image') {
    ctx.fillStyle = '#e8eef0'; ctx.fillRect(0, 0, W, H);
  }
  if (!state.isPlaying) {
    const mctx = state.maskTmpCtx;
    if (state.maskCanvas.width > 0 && state.maskCanvas.height > 0) {
      mctx.clearRect(0, 0, W, H);
      mctx.globalCompositeOperation = 'source-over';
      mctx.drawImage(state.maskCanvas, 0, 0, W, H);
      mctx.globalCompositeOperation = 'source-in';
      mctx.fillStyle = '#ff3f6a';
      mctx.fillRect(0, 0, W, H);
      mctx.globalCompositeOperation = 'source-over';
      ctx.save();
      ctx.globalAlpha = 0.58;
      ctx.drawImage(state.maskTmp, 0, 0);
      ctx.restore();
    }
    if (state.dragStart && state.dragCurrent) {
      const sx = W / state.sourceWidth, sy = H / state.sourceHeight;
      const x = Math.min(state.dragStart.x, state.dragCurrent.x) * sx;
      const y = Math.min(state.dragStart.y, state.dragCurrent.y) * sy;
      const w = Math.abs(state.dragCurrent.x - state.dragStart.x) * sx;
      const h = Math.abs(state.dragCurrent.y - state.dragStart.y) * sy;
      ctx.save();
      ctx.fillStyle = 'rgba(255, 63, 106, 0.22)';
      ctx.fillRect(x, y, w, h);
      ctx.lineWidth = 2;
      ctx.setLineDash([6, 4]);
      ctx.strokeStyle = '#ffe3e9';
      ctx.strokeRect(x, y, w, h);
      ctx.restore();
    }
  }
}

// ---------------------------------------------------------------------------
// mask canvas, undo/redo, pointer editing

function maskDataUrl() { return state.maskCanvas.toDataURL('image/png'); }

async function loadMaskDataUrl(dataUrl) {
  state.maskCtx.clearRect(0, 0, state.maskCanvas.width, state.maskCanvas.height);
  if (!dataUrl) return;
  await new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => {
      try { state.maskCtx.drawImage(img, 0, 0); resolve(); } catch (error) { reject(error); }
    };
    img.onerror = () => reject(new Error('蒙版快照加载失败。'));
    img.src = dataUrl;
  });
}

async function overlayMaskDataUrl(dataUrl) {
  // Like loadMaskDataUrl, but keeps the existing mask: transparent pixels of
  // the incoming PNG are ignored, white opaque pixels are added.
  await new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => {
      try {
        state.maskCtx.drawImage(img, 0, 0, state.sourceWidth, state.sourceHeight);
        resolve();
      } catch (error) { reject(error); }
    };
    img.onerror = () => reject(new Error('自动精修蒙版加载失败。'));
    img.src = dataUrl;
  });
}

function historyKey() { return state.kind === 'image' ? 'image' : `f:${state.currentFrame}`; }
function getHistory() {
  let h = state.histories.get(historyKey());
  if (!h) { h = { undo: [], redo: [] }; state.histories.set(historyKey(), h); }
  return h;
}

function pushUndoSnapshot() {
  const h = getHistory();
  h.undo.push(maskDataUrl());
  if (h.undo.length > MAX_UNDO) h.undo.shift();
  h.redo.length = 0;
}

async function refreshMaskState() {
  if (!state.sourceWidth || !state.sourceHeight) { state.hasMask = false; updateActionButtons(); return; }
  const w = Math.max(1, Math.min(512, state.sourceWidth));
  const h = Math.max(1, Math.min(512, state.sourceHeight));
  if (state.maskCheck.width !== w) state.maskCheck.width = w;
  if (state.maskCheck.height !== h) state.maskCheck.height = h;
  const ctx = state.maskCheckCtx;
  ctx.clearRect(0, 0, w, h);
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(state.maskCanvas, 0, 0, w, h);
  let any = false;
  try {
    const data = ctx.getImageData(0, 0, w, h).data;
    for (let i = 3; i < data.length; i += 4) { if (data[i] !== 0) { any = true; break; } }
  } catch { any = true; }
  state.hasMask = any;
  updateMaskStateBadge();
  updateActionButtons();
}

let persistQueued = false;
function persistCurrentKeyframe() {
  if (state.kind !== 'video' || !state.asset) return;
  if (state.hasMask) state.videoKeyframes.set(state.currentFrame, maskDataUrl());
  else state.videoKeyframes.delete(state.currentFrame);
  updateVideoControlsUI();
  updateMaskStateBadge();
  updateActionButtons();
}

async function afterMaskChanged() {
  await refreshMaskState();
  persistCurrentKeyframe();
  drawStage();
}

function noteManualEdit() {
  if (!state.asset || state.manualMode) return;
  state.manualMode = true;
  updateMaskModeBadge();
  updateReworkUI();
}

async function undoMask() {
  if (!state.asset || state.jobRunning || state.isPlaying) return;
  const h = getHistory();
  if (!h.undo.length) return;
  noteManualEdit();
  h.redo.push(maskDataUrl());
  const previous = h.undo.pop();
  await loadMaskDataUrl(previous);
  await afterMaskChanged();
}

async function redoMask() {
  if (!state.asset || state.jobRunning || state.isPlaying) return;
  const h = getHistory();
  if (!h.redo.length) return;
  noteManualEdit();
  h.undo.push(maskDataUrl());
  const next = h.redo.pop();
  await loadMaskDataUrl(next);
  await afterMaskChanged();
}

async function clearMaskAction() {
  if (!state.asset || state.jobRunning || state.isPlaying || !state.hasMask) return;
  noteManualEdit();
  pushUndoSnapshot();
  state.maskCtx.clearRect(0, 0, state.sourceWidth, state.sourceHeight);
  await afterMaskChanged();
}

function pointToSource(event) {
  const rect = dom.stageCanvas.getBoundingClientRect();
  const x = (event.clientX - rect.left) / Math.max(1, rect.width) * state.sourceWidth;
  const y = (event.clientY - rect.top) / Math.max(1, rect.height) * state.sourceHeight;
  return { x: Math.max(0, Math.min(state.sourceWidth, x)), y: Math.max(0, Math.min(state.sourceHeight, y)) };
}

function drawMaskSegment(from, to, erase) {
  const ctx = state.maskCtx;
  ctx.save();
  ctx.globalCompositeOperation = erase ? 'destination-out' : 'source-over';
  ctx.strokeStyle = '#ffffff';
  ctx.fillStyle = '#ffffff';
  ctx.lineWidth = state.brushSize;
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  if (Math.hypot(to.x - from.x, to.y - from.y) < 0.01) {
    ctx.beginPath();
    ctx.arc(to.x, to.y, Math.max(0.5, state.brushSize / 2), 0, Math.PI * 2);
    ctx.fill();
  } else {
    ctx.beginPath();
    ctx.moveTo(from.x, from.y);
    ctx.lineTo(to.x, to.y);
    ctx.stroke();
  }
  ctx.restore();
}

function onStagePointerDown(event) {
  if (!state.asset || state.jobRunning || state.isPlaying || state.seeking || state.detecting) return;
  if (event.pointerType === 'mouse' && event.button !== 0) return;
  event.preventDefault();
  const p = pointToSource(event);
  state.activePointerId = event.pointerId;
  try { dom.stageCanvas.setPointerCapture(event.pointerId); } catch { /* not fatal */ }
  if (state.tool === 'rect') {
    state.drawing = true;
    state.dragStart = p;
    state.dragCurrent = p;
    state.lastPoint = null;
    drawStage();
  } else {
    noteManualEdit();
    pushUndoSnapshot();
    state.drawing = true;
    state.dragStart = null;
    state.dragCurrent = null;
    state.lastPoint = p;
    drawMaskSegment(p, p, state.tool === 'eraser');
    updateActionButtons();
    drawStage();
  }
}

function onStagePointerMove(event) {
  if (!state.drawing || event.pointerId !== state.activePointerId) return;
  event.preventDefault();
  const p = pointToSource(event);
  if (state.tool === 'rect') {
    state.dragCurrent = p;
  } else if (state.lastPoint) {
    drawMaskSegment(state.lastPoint, p, state.tool === 'eraser');
    state.lastPoint = p;
  }
  drawStage();
}

function finishPointer(event, cancelled = false) {
  if (!state.drawing || event.pointerId !== state.activePointerId) return;
  const pointerId = event.pointerId;
  if (!cancelled) {
    try { const p = pointToSource(event); if (state.tool === 'rect') state.dragCurrent = p; else if (state.lastPoint) { drawMaskSegment(state.lastPoint, p, state.tool === 'eraser'); state.lastPoint = p; } } catch { /* ignore */ }
  }
  // Clear the pointer identity before releasing capture: `lostpointercapture`
  // may fire synchronously, and its listener must not call finishPointer twice.
  state.activePointerId = null;
  try { dom.stageCanvas.releasePointerCapture(pointerId); } catch { /* ignore */ }
  if (state.tool === 'rect') {
    const a = state.dragStart, b = state.dragCurrent;
    state.drawing = false;
    state.dragStart = null; state.dragCurrent = null; state.lastPoint = null;
    if (!cancelled && a && b) {
      const x = Math.min(a.x, b.x), y = Math.min(a.y, b.y);
      const w = Math.abs(a.x - b.x), h = Math.abs(a.y - b.y);
      if (w >= 1 && h >= 1) {
        noteManualEdit();
        pushUndoSnapshot();
        state.maskCtx.save();
        state.maskCtx.fillStyle = '#ffffff';
        state.maskCtx.fillRect(Math.round(x), Math.round(y), Math.max(1, Math.round(w)), Math.max(1, Math.round(h)));
        state.maskCtx.restore();
        void afterMaskChanged();
      } else {
        drawStage();
      }
    } else drawStage();
  } else {
    state.drawing = false;
    state.lastPoint = null;
    state.dragStart = null; state.dragCurrent = null;
    void afterMaskChanged();
  }
}

// ---------------------------------------------------------------------------
// automatic detection

function clearDetectionUI() {
  state.latestDetection = null;
  state.appliedCandidates.clear();
  state.autoMaskMeta = null;
  dom.candidateList.replaceChildren();
  dom.detectionMessage.textContent = '';
  updateMaskModeBadge();
}

function drawBoxToMask(box) {
  const x = Math.max(0, Math.round(Number(box.x) || 0));
  const y = Math.max(0, Math.round(Number(box.y) || 0));
  const w = Math.min(state.sourceWidth - x, Math.round(Number(box.w) || 0));
  const h = Math.min(state.sourceHeight - y, Math.round(Number(box.h) || 0));
  if (w < 1 || h < 1) return;
  state.maskCtx.save();
  state.maskCtx.fillStyle = '#ffffff';
  state.maskCtx.fillRect(x, y, w, h);
  state.maskCtx.restore();
}

function renderCandidateList() {
  dom.candidateList.replaceChildren();
  const candidates = state.latestDetection || [];
  candidates.forEach((candidate, index) => {
    const box = candidate.box || {};
    const isText = candidate.label === 'text';
    const item = el('div', 'candidate-item');
    const textCol = el('div', 'candidate-text');
    const label = isText
      ? `文字「${candidate.text || '（未识别文本）'}」`
      : candidate.label === 'logo' ? 'Logo / 图标候选' : '叠加层 / 半透明候选';
    textCol.append(el('div', '', label));
    const conf = typeof candidate.confidence === 'number' ? `${Math.round(candidate.confidence * 100)}%` : '';
    textCol.append(el('small', '', `${Math.round(box.x)} , ${Math.round(box.y)} · ${Math.round(box.w)}×${Math.round(box.h)} px · ${conf}`));
    item.append(textCol);
    if (isText) {
      const autoIncluded = candidate.confidence === undefined || candidate.confidence >= 0.45;
      const stateLabel = candidate.refined === true
        ? '笔画精修 · 已加入'
        : autoIncluded
          ? (candidate.refineMode === 'opaque-box' ? '紧贴文字框 · 已加入' : '已自动加入')
          : '置信度低 · 未加入';
      item.append(el('span', 'small muted', stateLabel));
    } else {
      const btn = el('button', 'btn btn-small btn-secondary', state.appliedCandidates.has(index) ? '已加入' : '加入蒙版');
      btn.type = 'button';
      btn.dataset.applied = state.appliedCandidates.has(index) ? '1' : '0';
      btn.disabled = state.appliedCandidates.has(index) || state.jobRunning || state.detecting;
      btn.addEventListener('click', async () => {
        if (state.appliedCandidates.has(index) || !state.latestDetection) return;
        pushUndoSnapshot();
        drawBoxToMask(candidate.box);
        state.appliedCandidates.add(index);
        await afterMaskChanged();
        renderCandidateList();
        updateActionButtons();
      });
      item.append(btn);
    }
    dom.candidateList.append(item);
  });
}

async function autoDetect() {
  if (!state.asset || state.jobRunning || state.isPlaying || state.detecting) return;
  state.detecting = true;
  hideError();
  dom.detectionMessage.textContent = '正在检测文字、Logo 与半透明叠加层候选…（首次加载 OCR 模型可能需要几秒）';
  updateActionButtons();
  const assetId = state.asset.id;
  const frameAtRequest = state.currentFrame;
  try {
    const time = state.kind === 'video' ? frameAtRequest / state.fps : null;
    const result = await state.api.detect(assetId, time);
    if (!state.asset || state.asset.id !== assetId) return;
    if (state.kind === 'video' && state.currentFrame !== frameAtRequest) return;
    const candidates = Array.isArray(result.candidates) ? result.candidates : [];
    state.latestDetection = candidates;
    state.appliedCandidates = new Set();
    state.autoMaskMeta = result.autoMaskMeta || null;
    const textCandidates = candidates.filter((c) => c.label === 'text' && (c.confidence === undefined || c.confidence >= 0.45));
    const others = candidates.filter((c) => c.label !== 'text');
    const autoMask = typeof result.autoMaskDataUrl === 'string' && result.autoMaskDataUrl.startsWith('data:image/') ? result.autoMaskDataUrl : null;
    if (autoMask) {
      // Preferred path: backend already produced a pixel-level editable mask
      // (stroke-refined for semi-transparent/rotated text; tight OCR boxes for
      // very opaque text). Composite it over any existing manual edits.
      pushUndoSnapshot();
      await overlayMaskDataUrl(autoMask);
      await afterMaskChanged();
    } else if (textCandidates.length) {
      // Backward-compatible fallback for an older backend.
      pushUndoSnapshot();
      for (const candidate of textCandidates) drawBoxToMask(candidate.box);
      await afterMaskChanged();
    }
    renderCandidateList();
    if (!candidates.length) {
      dom.detectionMessage.textContent = '没有找到明显的文字 / Logo / 叠加层候选。这很常见：请直接使用画刷或矩形手动绘制蒙版（仍然可以完整修复）。';
    } else if (autoMask) {
      const meta = state.autoMaskMeta || {};
      const refinedCount = Number(meta.strokeRefined) || 0;
      const boxCount = Number(meta.boxFallback) || 0;
      dom.detectionMessage.textContent = `检测到 ${candidates.length} 个候选：已自动加入 ${Number(meta.appliedText) || textCandidates.length} 个文字蒙版，其中 ${refinedCount} 个做过笔画级精修${boxCount ? `，${boxCount} 个使用紧贴文字框` : ''}；${others.length} 个 Logo / 叠加层候选需在下方点击“加入蒙版”确认。请检查蒙版，必要时用画笔/橡皮修正。`;
    } else {
      dom.detectionMessage.textContent = `检测到 ${candidates.length} 个候选：已自动将 ${textCandidates.length} 个文字区域加入蒙版；${others.length} 个 Logo / 叠加层候选需在下方点击“加入蒙版”确认。自动候选可能误检，请务必检查并用橡皮 / 撤销修正。`;
    }
    updateMaskStateBadge();
    updateMaskModeBadge();
    updateActionButtons();
    const refinedShot = state.autoMaskMeta && Number(state.autoMaskMeta.strokeRefined) > 0;
    showToast(refinedShot ? '自动检测并精修完成：请检查笔画蒙版。' : '自动检测完成：请检查并修正蒙版。');
  } catch (error) {
    dom.detectionMessage.textContent = `自动检测失败：${error.message}。这不影响手动编辑：可直接用画刷、矩形或橡皮。`;
    showToast(`自动检测失败：${error.message}`, true);
  } finally {
    state.detecting = false;
    updateActionButtons();
  }
}

// ---------------------------------------------------------------------------
// video timeline / tracking-mask editing

function clearVideoFrameBitmap() {
  if (state.videoBitmap) { try { state.videoBitmap.close?.(); } catch { /* ignore */ } }
  state.videoBitmap = null;
}

async function loadFrameBitmap(index) {
  const token = ++state.bitmapToken;
  const t = Math.min((Number(state.asset.durationSeconds) || 0) - 0.001, index / state.fps);
  const response = await fetch(state.api.frameUrl(state.asset.id, Math.max(0, t)), { cache: 'no-store' });
  if (!response.ok) throw new Error(`无法读取第 ${index + 1} 帧（HTTP ${response.status}），请重新选择文件。`);
  const blob = await response.blob();
  const bitmap = await createImageBitmap(blob);
  if (token !== state.bitmapToken) { try { bitmap.close?.(); } catch { /* ignore */ } return false; }
  clearVideoFrameBitmap();
  state.videoBitmap = bitmap;
  return true;
}

function waitSeeked(video, target) {
  return new Promise((resolve) => {
    if (Math.abs(video.currentTime - target) < 0.0005 && video.readyState >= 2) { resolve(true); return; }
    let done = false;
    const finish = (ok) => {
      if (done) return;
      done = true;
      window.clearTimeout(timer);
      video.removeEventListener('seeked', onSeeked);
      resolve(ok);
    };
    const onSeeked = () => finish(true);
    const timer = window.setTimeout(() => finish(false), 6000);
    video.addEventListener('seeked', onSeeked, { once: true });
    try { video.currentTime = Math.max(0, target); } catch { finish(false); }
  });
}

async function loadMaskForFrame(index) {
  const url = state.videoKeyframes.get(index);
  state.maskCtx.clearRect(0, 0, state.sourceWidth, state.sourceHeight);
  if (url) await loadMaskDataUrl(url);
  await refreshMaskState();
}

async function seekToFrame(index, options = {}) {
  if (state.kind !== 'video' || !state.asset) return;
  const total = state.frameCount;
  const targetIndex = Math.max(0, Math.min(total - 1, Math.round(index)));
  const previousFrame = state.currentFrame;
  if (previousFrame !== targetIndex) clearDetectionUI();
  // Persist the mask edits already made on the previous frame (normally saved
  // at pointerup) before leaving it.
  if (state.drawing) { state.drawing = false; state.dragStart = null; state.dragCurrent = null; state.lastPoint = null; state.activePointerId = null; }
  if (state.isPlaying) {
    stopPlayback();
  }
  state.currentFrame = targetIndex;
  const token = ++state.seekToken;
  state.seeking = true;
  if (state.videoPlayable && dom.sourceVideo) {
    setStageLoading('');
    try {
      await waitSeeked(dom.sourceVideo, targetIndex / state.fps);
      await nextFrame();
    } catch { /* fall back to current frame */ }
    if (token !== state.seekToken) return;
    state.seeking = false;
  } else {
    setStageLoading(`正在读取第 ${targetIndex + 1} / ${total} 帧…`);
    try {
      await loadFrameBitmap(targetIndex);
    } catch (error) {
      if (token === state.seekToken) { setStageLoading(''); state.seeking = false; showError(error.message); }
      return;
    }
    if (token !== state.seekToken) return;
    state.seeking = false;
    setStageLoading('');
  }
  await loadMaskForFrame(targetIndex);
  if (token !== state.seekToken) return;
  updateVideoControlsUI();
  updateMaskStateBadge();
  updateMaskModeBadge();
  updateActionButtons();
  drawStage();
}

function updateVideoControlsUI() {
  if (state.kind !== 'video' || !state.asset) return;
  const total = state.frameCount || 1;
  const idx = Math.max(0, Math.min(total - 1, state.currentFrame));
  dom.timeline.max = String(Math.max(0, total - 1));
  dom.timeline.value = String(idx);
  const current = idx / (state.fps || 1);
  const dur = Number(state.asset.durationSeconds) || total / (state.fps || 1);
  dom.timeLabel.textContent = `${current.toFixed(2)} / ${dur.toFixed(2)} s · 第 ${idx + 1}/${total} 帧`;
  dom.btnPlay.textContent = state.isPlaying ? '暂停' : '播放';
  const times = [...state.videoKeyframes.keys()].sort((a, b) => a - b).map((i) => `${(i / state.fps).toFixed(2)}s`);
  dom.keyframeStatus.textContent = times.length
    ? `关键帧：${times.slice(0, 8).join('、')}${times.length > 8 ? ` …（共 ${times.length} 个）` : ''}${state.videoKeyframes.has(idx) ? ' · 当前帧已有独立蒙版' : ' · 当前帧无独立蒙版'}`
    : '尚无关键帧蒙版（请在 0.00 秒处绘制初始蒙版）';
}

function playTick() {
  if (!state.isPlaying) return;
  if (!dom.sourceVideo) { stopPlayback(); return; }
  const total = state.frameCount || 1;
  const idx = Math.max(0, Math.min(total - 1, Math.floor(dom.sourceVideo.currentTime * state.fps + 1e-4)));
  if (idx !== state.currentFrame) {
    state.currentFrame = idx;
    dom.timeline.value = String(idx);
    const current = idx / (state.fps || 1);
    const dur = Number(state.asset?.durationSeconds) || total / (state.fps || 1);
    dom.timeLabel.textContent = `${current.toFixed(2)} / ${dur.toFixed(2)} s · 第 ${idx + 1}/${total} 帧`;
  }
  drawStage();
  if (dom.sourceVideo.ended || dom.sourceVideo.paused) {
    finishPlayback();
    return;
  }
  state.playRaf = requestAnimationFrame(playTick);
}

async function finishPlayback() {
  if (!state.isPlaying) return;
  if (state.playRaf) cancelAnimationFrame(state.playRaf);
  state.playRaf = 0;
  state.isPlaying = false;
  try { dom.sourceVideo.pause(); } catch { /* ignore */ }
  const total = state.frameCount || 1;
  const idx = Math.max(0, Math.min(total - 1, Math.round(dom.sourceVideo.currentTime * state.fps)));
  await seekToFrame(idx);
}

async function togglePlay() {
  if (state.kind !== 'video' || !state.asset || !state.videoPlayable || state.jobRunning || state.detecting) return;
  if (state.isPlaying) { finishPlayback(); return; }
  if (dom.sourceVideo.readyState < 2) { showToast('视频尚未加载完成，请稍候。'); return; }
  if (state.currentFrame >= state.frameCount - 1) await seekToFrame(0);
  state.isPlaying = true;
  updateVideoControlsUI();
  updateActionButtons();
  try {
    await dom.sourceVideo.play();
  } catch (error) {
    state.isPlaying = false;
    updateVideoControlsUI();
    updateActionButtons();
    showToast(`无法播放预览：${error.message}`, true);
    return;
  }
  state.playRaf = requestAnimationFrame(playTick);
}

function saveKeyframeExplicit() {
  if (state.kind !== 'video' || !state.asset) return;
  if (!state.hasMask) { showToast('当前帧没有蒙版。请先涂出水印区域。', true); return; }
  state.videoKeyframes.set(state.currentFrame, maskDataUrl());
  updateVideoControlsUI();
  updateMaskStateBadge();
  updateActionButtons();
  showToast(`已保存 ${(state.currentFrame / state.fps).toFixed(2)} 秒的修正关键帧。`);
}

// ---------------------------------------------------------------------------
// mask export, jobs, results, comparison

async function exportImageMaskDataUrl() {
  // The editing canvas is white opaque strokes on transparent black. Draw it
  // onto a black PNG canvas so the backend receives a standard grayscale mask.
  const tmp = document.createElement('canvas');
  tmp.width = state.sourceWidth;
  tmp.height = state.sourceHeight;
  const ctx = tmp.getContext('2d');
  ctx.fillStyle = '#000000';
  ctx.fillRect(0, 0, tmp.width, tmp.height);
  ctx.drawImage(state.maskCanvas, 0, 0);
  return tmp.toDataURL('image/png');
}

function getDilateValue() {
  const raw = Number(dom.dilateInput.value);
  if (!Number.isFinite(raw) || !Number.isInteger(raw) || raw < 0 || raw > 12) {
    throw new Error('蒙版外扩必须是 0–12 的整数。');
  }
  return raw;
}

function setProgress(progress, message) {
  const pct = Math.max(0, Math.min(100, Math.round(Number(progress) * 100)));
  dom.progressBar.style.width = `${pct}%`;
  dom.progressTrack.setAttribute('aria-valuenow', String(pct));
  if (message !== undefined) dom.jobMessage.textContent = message;
}

function hideJobPanel() {
  dom.jobPanel.hidden = true;
  dom.btnRetry.hidden = true;
  dom.btnCancel.hidden = true;
}

function updateMaskStateBadge() {
  if (!state.asset) {
    dom.maskStateBadge.textContent = '尚未绘制蒙版';
    dom.maskStateBadge.className = 'pill';
    return;
  }
  if (state.kind === 'image') {
    dom.maskStateBadge.textContent = state.hasMask ? '蒙版已就绪' : '尚未绘制蒙版';
    dom.maskStateBadge.className = `pill${state.hasMask ? ' ok' : ''}`;
    return;
  }
  if (state.videoKeyframes.size > 0 && state.videoKeyframes.has(0)) {
    dom.maskStateBadge.textContent = `已设 ${state.videoKeyframes.size} 个关键帧`;
    dom.maskStateBadge.className = 'pill ok';
  } else {
    dom.maskStateBadge.textContent = '缺少 0 秒处初始蒙版';
    dom.maskStateBadge.className = 'pill warn';
  }
}

function updateMaskModeBadge() {
  if (!state.asset) {
    dom.maskModeBadge.textContent = '自动优先';
    dom.maskModeBadge.className = 'pill';
    return;
  }
  if (state.manualMode) {
    dom.maskModeBadge.textContent = '手动精修中';
    dom.maskModeBadge.className = 'pill warn';
  } else if (state.autoMaskMeta && Number(state.autoMaskMeta.strokeRefined) > 0) {
    dom.maskModeBadge.textContent = '自动 · 笔画精修';
    dom.maskModeBadge.className = 'pill ok';
  } else {
    dom.maskModeBadge.textContent = '自动优先';
    dom.maskModeBadge.className = 'pill ok';
  }
}

function updateReworkUI() {
  const hasResult = !!state.lastResult && !state.jobRunning;
  dom.reworkBox.hidden = !hasResult;
  if (!hasResult) return;
  const remaining = Math.max(0, AUTO_REWORK_LIMIT - state.autoReworkCount);
  dom.btnReworkAuto.disabled = state.jobRunning || !state.lastJobPayload;
  dom.btnReworkManual.disabled = state.jobRunning;
  if (state.manualMode) {
    dom.btnReworkAuto.hidden = true;
    dom.btnReworkManual.hidden = false;
    dom.btnReworkManual.textContent = '回到画布继续手动精修';
    dom.reworkHint.textContent = state.autoReworkCount >= AUTO_REWORK_LIMIT
      ? `自动返工已用完（${AUTO_REWORK_LIMIT} 次）。当前是手动精修模式：请用画刷 / 矩形 / 橡皮修改蒙版，改好后再次点击“AI 去水印”。`
      : '当前是手动精修模式：请用画刷 / 矩形 / 橡皮修改蒙版，改好后再次点击“AI 去水印”。';
  } else if (remaining <= 0) {
    dom.btnReworkAuto.hidden = true;
    dom.btnReworkManual.hidden = false;
    dom.btnReworkManual.textContent = '手动精修蒙版';
    dom.reworkHint.textContent = '自动返工次数已用完。请切换到手动精修：修改蒙版后再次点击“AI 去水印”。';
  } else {
    dom.btnReworkAuto.hidden = false;
    dom.btnReworkManual.hidden = false;
    dom.btnReworkAuto.textContent = `自动返工（剩 ${remaining} 次）`;
    dom.btnReworkManual.textContent = '手动精修蒙版';
    dom.reworkHint.textContent = `结果不满意？可让 AI 自动返工（增大蒙版外扩以清理残留；已用 ${state.autoReworkCount}/${AUTO_REWORK_LIMIT} 次），也可直接手动精修蒙版。`;
  }
}

async function enterManualMode(reason = 'user') {
  if (!state.asset) return;
  const wasManual = state.manualMode;
  state.manualMode = true;
  updateMaskModeBadge();
  updateReworkUI();
  updateActionButtons();
  if (reason === 'limit') {
    const message = `自动返工已达 ${AUTO_REWORK_LIMIT} 次上限，结果仍不满意的话请手动精修：用画刷 / 矩形 / 橡皮修改蒙版，再点“AI 去水印”。自动模式到此停止，避免反复得到相同结果。`;
    dom.detectionMessage.textContent = message;
    showToast(`自动返工已 ${AUTO_REWORK_LIMIT} 次，已切换到手动精修模式。`, true);
    return;
  }
  if (wasManual) {
    showToast('已切回画布：用画刷 / 矩形 / 橡皮修改蒙版后再处理。');
  } else {
    showToast('已进入手动精修：用画刷 / 矩形 / 橡皮修改蒙版后再处理。');
  }
  if (state.kind === 'video') {
    dom.stageStatus.textContent = '手动精修模式：在关键帧上修改蒙版会自动保存为修正关键帧；改好后再次点击“AI 去水印”。';
  } else {
    dom.stageStatus.textContent = '手动精修模式：用画刷 / 矩形 / 橡皮修改蒙版；改好后再次点击“AI 去水印”。';
  }
  try { dom.stageCanvas.scrollIntoView({ behavior: 'smooth', block: 'center' }); } catch { /* ignore */ }
  if (!state.jobRunning && state.asset) setToolUI('brush');
}

function updateActionButtons() {
  const hasAsset = !!state.asset;
  const ready = isHealthReady();
  const locked = state.jobRunning || state.uploading || state.detecting;
  const playing = state.isPlaying;
  const canEdit = hasAsset && !locked && !playing && !state.seeking;
  const h = hasAsset ? getHistory() : { undo: [], redo: [] };
  const maskReady = hasAsset && (state.kind === 'image' ? state.hasMask : state.videoKeyframes.has(0));

  dom.btnChoose.disabled = state.uploading || state.jobRunning || state.detecting;
  dom.btnChangeFile.disabled = locked || playing;
  for (const tab of dom.tabs) tab.disabled = locked || playing;
  dom.btnSettings.disabled = state.jobRunning || state.uploading || state.detecting;
  dom.btnRefreshHealth.disabled = state.healthChecking || state.jobRunning;
  dom.btnClearCache.disabled = state.jobRunning || state.uploading || state.detecting;

  dom.toolBrush.disabled = !canEdit;
  dom.toolRect.disabled = !canEdit;
  dom.toolEraser.disabled = !canEdit;
  dom.brushSize.disabled = !canEdit;
  dom.btnUndo.disabled = !canEdit || h.undo.length === 0;
  dom.btnRedo.disabled = !canEdit || h.redo.length === 0;
  dom.btnClearMask.disabled = !canEdit || !state.hasMask;
  dom.btnAutoDetect.disabled = !canEdit || state.detecting;
  dom.btnAutoDetect.textContent = state.detecting ? '检测并精修中，请稍候…' : '自动检测并精修水印蒙版';
  dom.btnManualMode.disabled = !canEdit || state.manualMode;
  dom.btnManualMode.textContent = state.manualMode ? '手动精修中' : '手动画 / 精修蒙版';
  for (const btn of dom.candidateList.querySelectorAll('button')) btn.disabled = !canEdit || btn.dataset.applied === '1';

  if (hasAsset && state.kind === 'video') {
    const total = state.frameCount || 1;
    dom.btnPlay.disabled = !state.videoPlayable || locked || state.seeking;
    dom.btnFramePrev.disabled = locked || playing || state.seeking || state.currentFrame <= 0;
    dom.btnFrameNext.disabled = locked || playing || state.seeking || state.currentFrame >= total - 1;
    dom.timeline.disabled = locked || playing || state.seeking;
    dom.btnSaveKeyframe.disabled = !canEdit || !state.hasMask;
  } else {
    dom.btnPlay.disabled = true;
    dom.btnFramePrev.disabled = true;
    dom.btnFrameNext.disabled = true;
    dom.timeline.disabled = true;
    dom.btnSaveKeyframe.disabled = true;
  }
  dom.dilateInput.disabled = !hasAsset || state.jobRunning || state.uploading;
  dom.videoQualityField.hidden = !(hasAsset && state.kind === 'video');
  dom.qualityInput.disabled = !hasAsset || state.jobRunning || state.uploading || state.detecting;

  const canRemove = hasAsset && maskReady && dom.rightsCheck.checked && ready && !locked && !playing && !state.seeking;
  dom.btnRemove.disabled = !canRemove;
  dom.btnRemove.textContent = state.jobRunning ? '正在修复…' : (state.kind === 'video' ? 'AI 去水印（逐帧跟踪修复）' : 'AI 去水印');

  dom.btnCancel.hidden = !state.jobRunning;
  dom.btnCancel.disabled = !state.jobRunning || state.cancelling || !state.activeJobId;
  dom.btnRetry.hidden = state.jobRunning || !state.retryAvailable;
  dom.btnDownload.disabled = !state.lastResult || state.jobRunning || !dom.rightsCheck.checked;
  dom.exportHint.hidden = !state.lastResult;
  updateReworkUI();
  updateBrushLabel();
}

function updateBrushLabel() { dom.brushSizeValue.textContent = String(Math.round(state.brushSize)); }

async function onRemoveClick() {
  if (!state.asset || state.jobRunning) return;
  if (!dom.rightsCheck.checked) { showToast('请先勾选授权确认。', true); return; }
  if (!isHealthReady()) { showToast('后端尚未就绪，请检查顶部提示。', true); return; }
  hideError();
  let payload;
  try {
    const dilate = getDilateValue();
    if (state.kind === 'image') {
      if (!state.hasMask) { showToast('请先绘制蒙版。', true); return; }
      const maskDataUrl = await exportImageMaskDataUrl();
      payload = { kind: 'image', assetId: state.asset.id, attestation: true, maskDataUrl, dilate };
    } else {
      if (state.isPlaying) await finishPlayback();
      if (!state.videoKeyframes.has(0)) {
        showError('视频需要 0.00 秒处的初始蒙版才能开始逐帧跟踪。请把时间轴拖到 0，画出第一帧的水印蒙版，再点击 AI 去水印。');
        return;
      }
      const keyframes = [...state.videoKeyframes.entries()].sort((a, b) => a[0] - b[0]).map(([idx, dataUrl]) => ({ time: idx / state.fps, maskDataUrl: dataUrl }));
      const quality = ['fast', 'balanced', 'high'].includes(dom.qualityInput.value) ? dom.qualityInput.value : 'balanced';
      payload = { kind: 'video', assetId: state.asset.id, attestation: true, keyframes, dilate, quality };
    }
  } catch (error) {
    showError(error.message);
    return;
  }
  state.lastJobPayload = payload;
  await startJob(payload);
}

function stopJobPresentation() {
  state.retryAvailable = false;
  dom.btnRetry.hidden = true;
  dom.btnCancel.hidden = true;
  dom.btnCancel.disabled = true;
  state.cancelling = false;
}

async function startJob(payload) {
  if (state.jobRunning) return;
  state.jobRunning = true;
  state.activeJobId = null;
  state.lastResult = null;
  state.retryAvailable = false;
  state.cancelling = false;
  hideError();
  dom.resultPanel.hidden = true;
  clearCompare();
  dom.jobPanel.hidden = false;
  setProgress(0.01, '正在提交任务…');
  dom.btnRetry.hidden = true;
  updateActionButtons();
  const token = ++state.jobToken;
  try {
    const job = await state.api.createJob(payload);
    if (token !== state.jobToken) return;
    state.activeJobId = job.id;
    handleJobState(job);
    updateActionButtons();
    await pollJob(token, job.id);
  } catch (error) {
    if (token !== state.jobToken) return;
    jobFailed(error.message);
  }
}

function handleJobState(job) {
  if (job.status === 'queued') {
    setProgress(Math.max(0.01, job.progress || 0), job.message || '排队等待处理…');
  } else if (job.status === 'running') {
    setProgress(job.progress || 0, job.message || '处理中…');
  }
}

async function pollJob(token, jobId) {
  let failures = 0;
  while (token === state.jobToken && state.jobRunning) {
    await sleep(420);
    let job;
    try {
      job = await state.api.getJob(jobId);
      failures = 0;
    } catch (error) {
      failures += 1;
      if (failures >= 4) throw error;
      continue;
    }
    if (token !== state.jobToken) return;
    if (job.status === 'done') { jobDone(job); return; }
    if (job.status === 'cancelled') { jobCancelled(job); return; }
    if (job.status === 'error') { jobFailed(job.error || '处理失败'); return; }
    handleJobState(job);
  }
}

function jobDone(job) {
  state.jobRunning = false;
  state.cancelling = false;
  state.lastResult = job.result;
  state.activeJobId = job.id;
  state.retryAvailable = false;
  setProgress(1, '处理完成');
  stopJobPresentation();
  dom.jobPanel.hidden = false;
  dom.btnCancel.hidden = true;
  dom.btnRetry.hidden = true;
  dom.resultPanel.hidden = false;
  dom.errorBox.hidden = true;
  const result = job.result || {};
  if (job.kind === 'image') {
    dom.resultSummary.textContent = `输出 ${result.width}×${result.height} 原尺寸 PNG · 用时 ${result.processingSeconds ?? '—'} s · LaMa ${result.model || ''}`;
  } else {
    const tr = result.tracking || {};
    const qLabel = { fast: '快速', balanced: '平衡', high: '高画质' }[result.quality] || result.quality || '默认';
    const audioCount = Number(result.audioTrackCount ?? (result.hasAudio ? 1 : 0)) || 0;
    const copied = Number(result.audioCopiedTracks) || 0;
    const transcoded = Number(result.audioTranscodedTracks) || 0;
    const audioDetail = audioCount ? `音轨 ${audioCount} 条${(copied || transcoded) ? `（原编码复制 ${copied}，转 AAC ${transcoded}）` : ''}` : '无音轨';
    const subtitleCount = Number(result.subtitleTrackCount) || 0;
    const skipped = Array.isArray(result.subtitlesSkipped) ? result.subtitlesSkipped.length : 0;
    const chapterCount = Number(result.chapterCount) || 0;
    const extraTracks = `${audioDetail} · 文本字幕 ${subtitleCount} 条${skipped ? `（跳过不兼容字幕 ${skipped} 条）` : ''}${chapterCount ? ` · 章节 ${chapterCount}` : ''}`;
    dom.resultSummary.textContent = `输出 ${result.width}×${result.height} · ${Number(result.fps).toFixed(2)} fps · ${formatSeconds(result.durationSeconds)} · ${result.framesProcessed} 帧 · 画质 ${qLabel}（CRF ${result.videoEncoder?.crf ?? '—'}）· ${extraTracks} · 跟踪平均置信度 ${tr.meanConfidence ?? '—'}（最低 ${tr.minConfidence ?? '—'}）· 用时 ${result.processingSeconds ?? '—'} s`;
  }
  renderCompare(job);
  updateMaskStateBadge();
  const autoExhausted = !state.manualMode && state.autoReworkCount >= AUTO_REWORK_LIMIT;
  if (autoExhausted) {
    state.manualMode = true;
    dom.detectionMessage.textContent = `自动返工已用完（${AUTO_REWORK_LIMIT} 次），自动模式到此停止。如果结果仍不满意，请用左侧画刷 / 矩形 / 橡皮手动修改蒙版，然后再次点击“AI 去水印”。`;
    updateMaskModeBadge();
  }
  updateActionButtons();
  if (autoExhausted) {
    showToast(`自动返工已 ${AUTO_REWORK_LIMIT} 次，已切换到手动精修模式。`, true);
  } else {
    showToast(job.kind === 'image' ? '修复完成，可拖动滑块对比并导出；不满意可自动返工或手动精修。' : '视频修复完成，可在下方对比原视频与结果并导出；不满意可自动返工或手动精修。');
  }
  dom.compareSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function jobCancelled() {
  state.jobRunning = false;
  state.cancelling = false;
  state.activeJobId = null;
  state.lastResult = null;
  state.retryAvailable = true;
  dom.btnCancel.hidden = true;
  dom.btnCancel.disabled = true;
  dom.btnRetry.hidden = false;
  setProgress(0, '已取消');
  dom.jobMessage.textContent = '已取消。可修改蒙版或直接点击“重试”。';
  updateActionButtons();
  showToast('已取消处理。');
}

function jobFailed(message) {
  state.jobRunning = false;
  state.cancelling = false;
  state.activeJobId = null;
  state.lastResult = null;
  state.retryAvailable = true;
  dom.btnCancel.hidden = true;
  dom.btnCancel.disabled = true;
  dom.btnRetry.hidden = false;
  showError(message);
  setProgress(0, '处理失败');
  updateActionButtons();
  showToast(`处理失败：${message}`, true);
}

function reworkAutomatically() {
  if (!state.asset || !state.lastResult || state.jobRunning) return;
  if (state.manualMode) { void enterManualMode('user'); return; }
  if (state.autoReworkCount >= AUTO_REWORK_LIMIT) { void enterManualMode('limit'); return; }
  const base = state.lastJobPayload;
  if (!base) { showToast('没有可返工的任务参数。', true); return; }
  const oldDilate = Number(base.dilate);
  const current = Number.isFinite(oldDilate) ? oldDilate : 2;
  const nextDilate = Math.min(12, Math.max(0, Math.round(current)) + 2);
  state.autoReworkCount += 1;
  const nextPayload = { ...base, dilate: nextDilate };
  state.lastJobPayload = nextPayload;
  dom.dilateInput.value = String(nextDilate);
  dom.detectionMessage.textContent = `自动返工 ${state.autoReworkCount}/${AUTO_REWORK_LIMIT}：把蒙版外扩调到 ${nextDilate}px 后重新处理，以清理残留边缘。`;
  showToast(`自动返工 ${state.autoReworkCount}/${AUTO_REWORK_LIMIT}：蒙版外扩 ${current} → ${nextDilate}px，重新处理中…`);
  void startJob(nextPayload);
}

async function clearCacheAction() {
  if (state.jobRunning) { showToast('任务正在进行，请先等待完成或取消。', true); return; }
  if (!window.confirm('将清除本地后端 data/ 目录中的上传素材、蒙版、结果视频/图片和预览缓存；当前编辑内容也会关闭。确定清理吗？')) return;
  try {
    dom.btnClearCache.disabled = true;
    const result = await state.api.clearCache();
    resetWorkspace();
    showToast(result.message || '本地缓存已清理。');
    await checkHealth(false);
  } catch (error) {
    showToast(`清理缓存失败：${error.message}`, true);
    updateActionButtons();
  }
}

function renderCompare(job) {
  dom.compareBody.replaceChildren();
  dom.compareSection.hidden = false;
  const result = job.result || {};
  if (job.kind === 'image') {
    dom.compareTitle.textContent = '图片前后对比（拖动滑块）';
    const frame = el('div', 'compare-frame');
    const before = document.createElement('img');
    before.src = state.originalUrl;
    before.alt = '原图（含水印）';
    before.draggable = false;
    const after = document.createElement('img');
    after.className = 'compare-after';
    after.src = `${state.api.resultUrl(job.id)}?t=${Date.now()}`;
    after.alt = '去水印后的结果';
    after.draggable = false;
    const tagL = el('span', 'compare-tag left', '原图');
    const tagR = el('span', 'compare-tag right', '处理后');
    const divider = el('div', 'compare-divider');
    frame.append(before, after, divider, tagL, tagR);
    const row = el('div', 'compare-slider-row');
    const range = document.createElement('input');
    range.type = 'range'; range.min = '0'; range.max = '100'; range.value = '50';
    range.setAttribute('aria-label', '拖动滑块对比原图与处理后');
    const setSplit = (value) => frame.style.setProperty('--split', `${Math.max(0, Math.min(100, Number(value)))}%`);
    range.addEventListener('input', () => setSplit(range.value));
    setSplit(50);
    row.append(el('span', '', '原图'), range, el('span', '', '处理后'));
    dom.compareBody.append(frame, row);
  } else {
    dom.compareTitle.textContent = '视频前后对比（可分别播放）';
    const grid = el('div', 'video-compare-grid');
    const itemBefore = el('div', 'video-compare-item');
    itemBefore.append(el('h3', '', '原视频（含水印）'));
    const vBefore = document.createElement('video');
    vBefore.controls = true; vBefore.playsInline = true; vBefore.preload = 'auto'; vBefore.src = state.originalUrl;
    itemBefore.append(vBefore);
    const itemAfter = el('div', 'video-compare-item');
    itemAfter.append(el('h3', '', '去水印结果'));
    const vAfter = document.createElement('video');
    vAfter.controls = true; vAfter.playsInline = true; vAfter.preload = 'auto'; vAfter.src = `${state.api.resultUrl(job.id)}?t=${Date.now()}`;
    itemAfter.append(vAfter);
    grid.append(itemBefore, itemAfter);
    dom.compareBody.append(grid);
    const tracking = result.tracking || {};
    const note = el('p', 'small muted');
    note.textContent = `处理 ${result.framesProcessed ?? '—'} 帧，输出 ${result.width}×${result.height} @ ${Number(result.fps).toFixed(2)} fps，时长 ${formatSeconds(result.durationSeconds)}；跟踪策略：${Object.entries(tracking.strategies || {}).map(([k, v]) => `${k}×${v}`).join('，') || '—'}${tracking.lowConfidenceFrames?.length ? `；低置信度帧：${tracking.lowConfidenceFrames.join(', ')}（建议添加修正关键帧后重试）` : ''}。`;
    dom.compareBody.append(note);
  }
}

function downloadResult() {
  if (!state.lastResult || !state.activeJobId) return;
  if (!dom.rightsCheck.checked) { showToast('导出前请先勾选授权确认。', true); return; }
  const a = document.createElement('a');
  a.href = state.api.downloadUrl(state.activeJobId);
  a.rel = 'noopener';
  a.style.display = 'none';
  document.body.append(a);
  a.click();
  a.remove();
  showToast('已请求导出，浏览器将按服务端返回的文件名下载到默认下载目录。');
}

async function cancelCurrentJob() {
  if (!state.jobRunning || !state.activeJobId || state.cancelling) return;
  state.cancelling = true;
  dom.jobMessage.textContent = '正在请求取消…';
  updateActionButtons();
  try {
    const job = await state.api.cancelJob(state.activeJobId);
    if (job?.status === 'cancelled') {
      // Polling will pick it up, but handle queued cancellation immediately.
      jobCancelled(job);
      return;
    }
    if (job?.message) dom.jobMessage.textContent = job.message;
  } catch (error) {
    showToast(`取消失败：${error.message}`, true);
  } finally {
    state.cancelling = false;
    updateActionButtons();
  }
}

// ---------------------------------------------------------------------------
// event wiring & init

function bindEvents() {
  dom.btnRefreshHealth.addEventListener('click', () => void checkHealth(true));
  dom.btnSettings.addEventListener('click', async () => {
    if (state.jobRunning) { showToast('任务进行中，请先等待或取消。', true); return; }
    const willShow = dom.settingsPanel.hidden;
    if (willShow) {
      dom.backendUrlInput.value = state.api?.base || await getBackendUrl();
      dom.settingsMessage.textContent = '';
      updateRemoteWarning();
    }
    dom.settingsPanel.hidden = !willShow;
  });
  dom.backendUrlInput.addEventListener('input', updateRemoteWarning);
  dom.btnSaveSettings.addEventListener('click', () => void saveSettings());
  dom.btnTestBackend.addEventListener('click', () => void testBackendFromInput());
  dom.btnClearCache.addEventListener('click', () => void clearCacheAction());

  for (const tab of dom.tabs) tab.addEventListener('click', () => setKind(tab.dataset.kind));

  dom.btnChoose.addEventListener('click', (event) => { event.stopPropagation(); chooseFile(); });
  dom.fileInput.addEventListener('change', () => {
    const file = dom.fileInput.files && dom.fileInput.files[0];
    dom.fileInput.value = '';
    if (file) void handleFile(file);
  });
  dom.btnChangeFile.addEventListener('click', () => {
    if (state.jobRunning) return;
    resetWorkspace();
  });
  dom.dropZone.addEventListener('click', (event) => { if (event.target !== dom.btnChoose) chooseFile(); });
  dom.dropZone.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); chooseFile(); }
  });
  let dragDepth = 0;
  dom.dropZone.addEventListener('dragenter', (event) => { event.preventDefault(); dragDepth += 1; dom.dropZone.classList.add('drag-over'); });
  dom.dropZone.addEventListener('dragover', (event) => { event.preventDefault(); if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy'; });
  dom.dropZone.addEventListener('dragleave', (event) => { event.preventDefault(); dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) dom.dropZone.classList.remove('drag-over'); });
  dom.dropZone.addEventListener('drop', (event) => {
    event.preventDefault(); dragDepth = 0; dom.dropZone.classList.remove('drag-over');
    const file = event.dataTransfer?.files?.[0];
    if (file) void handleFile(file);
  });
  window.addEventListener('dragover', (event) => event.preventDefault());
  window.addEventListener('drop', (event) => event.preventDefault());

  dom.toolBrush.addEventListener('click', () => setToolUI('brush'));
  dom.toolRect.addEventListener('click', () => setToolUI('rect'));
  dom.toolEraser.addEventListener('click', () => setToolUI('eraser'));
  dom.brushSize.addEventListener('input', () => {
    state.brushSize = Number(dom.brushSize.value);
    updateBrushLabel();
  });
  dom.btnUndo.addEventListener('click', () => void undoMask());
  dom.btnRedo.addEventListener('click', () => void redoMask());
  dom.btnClearMask.addEventListener('click', () => void clearMaskAction());
  dom.btnAutoDetect.addEventListener('click', () => void autoDetect());
  dom.btnManualMode.addEventListener('click', () => void enterManualMode('user'));
  dom.btnReworkManual.addEventListener('click', () => void enterManualMode('user'));
  dom.btnReworkAuto.addEventListener('click', reworkAutomatically);

  dom.stageCanvas.addEventListener('pointerdown', onStagePointerDown);
  dom.stageCanvas.addEventListener('pointermove', onStagePointerMove);
  dom.stageCanvas.addEventListener('pointerup', (event) => finishPointer(event, false));
  dom.stageCanvas.addEventListener('pointercancel', (event) => finishPointer(event, true));
  dom.stageCanvas.addEventListener('lostpointercapture', (event) => {
    if (state.drawing && event.pointerId === state.activePointerId) finishPointer(event, false);
  });

  dom.btnPlay.addEventListener('click', () => void togglePlay());
  dom.timeline.addEventListener('input', () => { if (!state.jobRunning && !state.isPlaying) void seekToFrame(Number(dom.timeline.value)); });
  dom.btnFramePrev.addEventListener('click', () => { if (state.currentFrame > 0) void seekToFrame(state.currentFrame - 1); });
  dom.btnFrameNext.addEventListener('click', () => { if (state.currentFrame < state.frameCount - 1) void seekToFrame(state.currentFrame + 1); });
  dom.btnSaveKeyframe.addEventListener('click', saveKeyframeExplicit);

  dom.rightsCheck.addEventListener('change', () => { updateActionButtons(); if (!dom.rightsCheck.checked) dom.exportHint.textContent = '导出前请保持勾选上方授权确认。'; else dom.exportHint.textContent = '导出前请保持勾选上方授权确认。导出文件为原尺寸；视频保持原分辨率、帧率与音轨。处理结果只保存在本地后端缓存中（默认 24 小时）。'; });
  dom.btnRemove.addEventListener('click', () => void onRemoveClick());
  dom.btnCancel.addEventListener('click', () => void cancelCurrentJob());
  dom.btnRetry.addEventListener('click', () => { if (state.lastJobPayload && !state.jobRunning) { hideError(); void startJob(state.lastJobPayload); } });
  dom.btnDownload.addEventListener('click', downloadResult);

  window.addEventListener('resize', () => {
    if (!state.asset || !state.sourceWidth) return;
    // The CSS max-width already scales down narrow windows; only recompute when
    // the canvas column becomes wider than the current canvas drawing size.
    const wrapW = dom.stageWrap.clientWidth || 0;
    if (wrapW > 20 && state.stageW > wrapW) {
      computeStageSize();
      drawStage();
    }
  });
}

async function init() {
  bindEvents();
  syncTabs();
  updateDropCopy();
  updateBrushLabel();
  setToolUI('brush');
  resetWorkspace();
  const base = await getBackendUrl();
  dom.backendUrlInput.value = base;
  state.api = new ApiClient(base);
  updateRemoteWarning();
  updateActionButtons();
  await checkHealth(false);
}

// Test-only hook: enabled only on app.html?test=1 so the Playwright smoke
// script can assert internal mask/canvas state without changing production behavior.
if (new URLSearchParams(location.search).has('test')) {
  window.__watermarkAiTest = { state, exportImageMaskDataUrl, seekToFrame };
}

void init();
