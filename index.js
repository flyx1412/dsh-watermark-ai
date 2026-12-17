/**
 * Host half of the DSH "去水印 AI" bundle.
 *
 * The React panel lives in client.js.  This host plugin makes the shipped
 * local backend convenient to use: if a Python environment, the backend code
 * and the verified LaMa weights are already present beside this package, it
 * starts `backend/run_server.py` when the bundle activates, unless a healthy
 * backend is already answering on 127.0.0.1:8765.  It never downloads or
 * installs Python packages by itself.
 */
import { spawn } from 'node:child_process';
import { existsSync, readdirSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.dirname(fileURLToPath(import.meta.url));
const BACKEND = (process.env.WATERMARK_AI_URL || 'http://127.0.0.1:8765').replace(/\/+$/, '');
let managedChild = null;

function isFile(candidate) {
  try { return !!candidate && existsSync(candidate); } catch { return false; }
}

function findPython() {
  const env = process.env;
  const candidates = [
    env.WATERMARK_PYTHON,
    env.WATERMARK_AI_PYTHON,
    path.join(ROOT, '.venv', 'Scripts', 'python.exe'),
    path.join(ROOT, '.venv', 'bin', 'python'),
    env.DSH_HOME ? path.join(env.DSH_HOME, 'dsh-runtimes', 'dsh-primary-runtime', 'dependencies', 'python', 'python.exe') : null,
    env.DSH_HOME ? path.join(env.DSH_HOME, 'dsh-runtimes', 'dsh-primary-runtime', 'dependencies', 'python', 'bin', 'python3') : null,
  ];
  for (const candidate of candidates) {
    if (isFile(candidate)) return candidate;
  }
  // A DSH installation may use a differently named runtime folder.  Search only
  // the shallow dsh-runtimes directory; never scan arbitrary user folders.
  if (env.DSH_HOME) {
    try {
      const runtimes = path.join(env.DSH_HOME, 'dsh-runtimes');
      for (const name of readdirSync(runtimes).slice(0, 20)) {
        for (const rel of [
          ['dependencies', 'python', 'python.exe'],
          ['dependencies', 'python', 'bin', 'python3'],
        ]) {
          const candidate = path.join(runtimes, name, ...rel);
          if (isFile(candidate)) return candidate;
        }
      }
    } catch { /* optional runtime lookup */ }
  }
  return null;
}

async function backendHealthy() {
  try {
    const response = await fetch(`${BACKEND}/api/health`, { signal: AbortSignal.timeout(2500), cache: 'no-store' });
    if (!response.ok) return false;
    const health = await response.json();
    return health?.status === 'ok' && health?.model?.ready === true;
  } catch {
    return false;
  }
}

export function apply(ctx) {
  if (process.env.WATERMARK_AI_AUTO_START === '0') return;
  let disposed = false;
  let timer = null;
  ctx.effect(() => {
    const start = async () => {
      if (disposed) return;
      const script = path.join(ROOT, 'backend', 'run_server.py');
      const model = path.join(ROOT, 'backend', 'models', 'lama_fp32.onnx');
      if (!isFile(script) || !isFile(model)) return;
      if (managedChild) return;
      if (await backendHealthy()) return;
      const python = findPython();
      if (!python) return;
      if (disposed) return;
      try {
        managedChild = spawn(python, [script], {
          cwd: ROOT,
          env: { ...process.env, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' },
          windowsHide: true,
          stdio: 'ignore',
        });
        managedChild.once('exit', () => { managedChild = null; });
        if (disposed) {
          try { managedChild?.kill(); } catch { /* ignore */ }
        }
      } catch (error) {
        managedChild = null;
        console.warn('[watermark-ai] failed to start local backend:', error instanceof Error ? error.message : String(error));
      }
    };
    timer = setTimeout(() => { void start(); }, 800);
    return () => {
      disposed = true;
      if (timer) clearTimeout(timer);
      const child = managedChild;
      managedChild = null;
      if (child) {
        try { child.kill(); } catch { /* ignore */ }
      }
    };
  }, 'watermark-ai: managed local backend');
}
