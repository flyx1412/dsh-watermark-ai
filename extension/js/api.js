/**
 * Extension-side API client for the local Watermark AI backend.
 * No analytics, no third-party network calls: only the user-configured backend.
 */
export const DEFAULT_BACKEND = 'http://127.0.0.1:8765';
const STORAGE_KEY = 'watermarkAi.backendUrl';
const DEFAULTS = new Set([DEFAULT_BACKEND, 'http://localhost:8765']);

export class ApiError extends Error {
  constructor(message, status = 0, detail = undefined) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

export function normalizeBackendUrl(value) {
  const text = String(value ?? '').trim();
  if (!text) throw new ApiError('后端地址不能为空，请填写例如 http://127.0.0.1:8765');
  let url;
  try { url = new URL(text); } catch { throw new ApiError('后端地址不是有效的 URL，例如 http://127.0.0.1:8765'); }
  if (!['http:', 'https:'].includes(url.protocol)) throw new ApiError('后端地址必须使用 http:// 或 https://');
  if (!url.hostname) throw new ApiError('后端地址缺少主机名。');
  // Keep any path prefix but drop trailing slashes and hash/query.
  url.hash = '';
  url.search = '';
  return url.toString().replace(/\/+$/, '');
}

export function isLocalBackend(baseUrl) {
  try {
    const url = new URL(baseUrl);
    return ['127.0.0.1', 'localhost', '::1', '[::1]'].includes(url.hostname);
  } catch { return false; }
}

export async function getBackendUrl() {
  try {
    if (globalThis.chrome?.storage?.local) {
      const stored = await chrome.storage.local.get(STORAGE_KEY);
      const value = stored?.[STORAGE_KEY];
      if (typeof value === 'string' && value) {
        try { return normalizeBackendUrl(value); } catch { return DEFAULT_BACKEND; }
      }
    }
  } catch { /* storage can be unavailable in a plain web preview */ }
  try {
    const raw = globalThis.localStorage?.getItem(STORAGE_KEY);
    if (raw) return normalizeBackendUrl(raw);
  } catch { /* ignore */ }
  return DEFAULT_BACKEND;
}

export async function saveBackendUrl(baseUrl) {
  const normalized = normalizeBackendUrl(baseUrl);
  if (globalThis.chrome?.storage?.local) {
    await chrome.storage.local.set({ [STORAGE_KEY]: normalized });
  } else {
    try { globalThis.localStorage?.setItem(STORAGE_KEY, normalized); } catch { /* ignore */ }
  }
  return normalized;
}

/**
 * Request Chrome's optional host permission for a non-default backend origin.
 * Must be called from a user gesture (e.g. the Save button click handler).
 */
export async function requestBackendPermission(baseUrl) {
  const normalized = normalizeBackendUrl(baseUrl);
  if (DEFAULTS.has(normalized)) return true;
  const url = new URL(normalized);
  if (!globalThis.chrome?.permissions?.request) return true; // plain preview/tests
  const originPattern = `${url.protocol}//${url.host}/*`;
  try {
    const already = await chrome.permissions.contains({ origins: [originPattern] });
    if (already) return true;
  } catch { /* fall through to request */ }
  try {
    const granted = await chrome.permissions.request({ origins: [originPattern] });
    if (!granted) throw new ApiError(`没有获得访问 ${url.origin} 的权限，后端设置未保存。请在扩展权限提示中允许，或继续使用本机默认后端。`);
    return true;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    throw new ApiError(`请求访问 ${url.origin} 的权限失败：${error.message}`);
  }
}

function detailText(data) {
  if (!data) return '';
  if (typeof data === 'string') return data.slice(0, 1200);
  if (typeof data.detail === 'string') return data.detail;
  if (Array.isArray(data.detail)) {
    return data.detail.map((item) => item?.msg || JSON.stringify(item)).join('；').slice(0, 1200);
  }
  if (typeof data.message === 'string') return data.message;
  try { return JSON.stringify(data).slice(0, 800); } catch { return ''; }
}

export class ApiClient {
  constructor(baseUrl = DEFAULT_BACKEND) {
    this.base = normalizeBackendUrl(baseUrl);
  }

  url(path) { return this.base + path; }

  async _fetch(path, options = {}, timeoutMs = 30000) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    const headers = new Headers(options.headers || {});
    headers.set('X-Watermark-Client', 'watermark-ai-extension');
    if (options.body && !(options.body instanceof FormData) && !headers.has('Content-Type')) {
      headers.set('Content-Type', 'application/json');
    }
    let response;
    try {
      response = await fetch(this.url(path), { ...options, headers, signal: controller.signal });
    } catch (error) {
      if (error?.name === 'AbortError') {
        throw new ApiError(`请求 ${this.base} 超时。请确认本地后端已启动（scripts\\start.ps1），或稍后重试。`, 0);
      }
      const hint = isLocalBackend(this.base)
        ? '请确认本地后端正在运行：在项目根目录执行 powershell -ExecutionPolicy Bypass -File scripts\\start.ps1（Windows）或 bash scripts/start.sh。'
        : '请确认远程后端可访问、地址正确，并且已在后端白名单中允许本扩展来源。';
      throw new ApiError(`无法连接处理后端 ${this.base}。${hint}`, 0, error?.message);
    } finally {
      clearTimeout(timer);
    }
    let data = null;
    const contentType = response.headers.get('content-type') || '';
    if (contentType.includes('application/json')) {
      try { data = await response.json(); } catch { data = null; }
    } else if (options.wantText) {
      data = await response.text();
    } else if (!response.ok) {
      try { data = await response.text(); } catch { /* ignore */ }
    }
    if (!response.ok) {
      const detail = detailText(data) || `${response.status} ${response.statusText}`;
      throw new ApiError(detail, response.status, data);
    }
    return data;
  }

  health(timeoutMs = 30000) { return this._fetch('/api/health', { method: 'GET' }, timeoutMs); }

  async uploadAsset(file) {
    // Local uploads are fast; allow more time for a large 1080p video.
    const form = new FormData();
    form.append('file', file, file.name || 'upload');
    const data = await this._fetch('/api/assets', { method: 'POST', body: form }, 180000);
    return data.asset;
  }

  detect(assetId, time = null) {
    const body = time === null || time === undefined ? {} : { time };
    return this._fetch(`/api/assets/${encodeURIComponent(assetId)}/detect`, { method: 'POST', body: JSON.stringify(body) }, 120000);
  }

  createJob(payload) {
    return this._fetch('/api/jobs', { method: 'POST', body: JSON.stringify(payload) }, 60000);
  }

  getJob(jobId) {
    return this._fetch(`/api/jobs/${encodeURIComponent(jobId)}`, { method: 'GET' }, 20000);
  }

  cancelJob(jobId) {
    return this._fetch(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST' }, 20000);
  }

  clearCache() {
    return this._fetch('/api/cache', { method: 'DELETE' }, 30000);
  }

  frameUrl(assetId, time) {
    return this.url(`/api/assets/${encodeURIComponent(assetId)}/frame?time=${encodeURIComponent(time)}`);
  }

  resultUrl(jobId) { return this.url(`/api/jobs/${encodeURIComponent(jobId)}/result`); }

  downloadUrl(jobId) { return this.url(`/api/jobs/${encodeURIComponent(jobId)}/download`); }
}
