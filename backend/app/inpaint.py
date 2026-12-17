"""LaMa (big-lama) ONNX inpainting engine.

The upstream model is the Apache-2.0 big-lama checkpoint by Samsung Research,
exported to a fixed 512x512 ONNX graph by Carve / LaMa-ONNX.  We run inference
on a square crop around the mask and composite the model's result back into the
original-resolution image only inside the (slightly dilated) mask.
"""
from __future__ import annotations

import hashlib
import logging
import math
import os
import site
import sys
import threading
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .config import MODEL_MIRROR, MODEL_REPO, MODEL_SHA256, MODEL_SIZE, Settings
from .errors import MaskError, ModelNotReadyError

MODEL_INPUT_SIZE = 512
logger = logging.getLogger("watermark_ai.inpaint")
_DLL_DIR_HANDLES: list[Any] = []
_DLL_PATHS_PREPARED = False


def _prepare_gpu_dll_paths() -> None:
    """Expose CUDA/cuDNN DLLs from NVIDIA's pip wheels to ONNX Runtime (Windows).

    onnxruntime-gpu 1.32 needs CUDA 13 / cuDNN 9.  Installing the *pip wheels*
    (nvidia-cublas, nvidia-cuda-runtime, nvidia-cudnn-cu13) does not put their
    DLL directories on PATH, so ORT's provider DLL fails with a missing
    ``cublasLt64_13.dll`` and silently falls back to CPU.  Add every
    site-packages/nvidia/*/bin directory and standard CUDA toolkit dirs before
    importing onnxruntime.  Handles are kept alive for the process lifetime.
    """
    global _DLL_PATHS_PREPARED
    if _DLL_PATHS_PREPARED or os.name != "nt":
        return
    _DLL_PATHS_PREPARED = True
    candidates: list[Path] = []
    roots: list[str] = []
    try:
        roots.extend(site.getsitepackages())
    except Exception:
        pass
    try:
        user_site = site.getusersitepackages()
        if isinstance(user_site, str):
            roots.append(user_site)
    except Exception:
        pass
    roots.extend(str(p) for p in sys.path if p)
    env_roots = [os.environ.get("CUDA_PATH", ""), os.environ.get("CUDNN_HOME", "")]
    for root in env_roots:
        if root:
            candidates += [Path(root) / "bin", Path(root) / "lib" / "x64"]
    seen_roots: set[str] = set()
    for root in roots:
        try:
            key = str(Path(root).resolve()).lower()
        except Exception:
            continue
        if key in seen_roots:
            continue
        seen_roots.add(key)
        nv_root = Path(root) / "nvidia"
        if not nv_root.is_dir():
            continue
        try:
            # NVIDIA pip wheels differ by version: cudnn DLLs live in
            # nvidia/cudnn/bin, while CUDA 13 cublas/runtime wheels use
            # nvidia/cu13/bin/x86_64.  Add the parent directory of every DLL.
            for dll in nv_root.rglob("*.dll"):
                candidates.append(dll.parent)
        except OSError:
            continue
    seen_dirs: set[str] = set()
    for directory in candidates:
        try:
            key = str(directory.resolve()).lower()
        except OSError:
            continue
        if key in seen_dirs or not directory.is_dir():
            continue
        seen_dirs.add(key)
        try:
            _DLL_DIR_HANDLES.append(os.add_dll_directory(str(directory)))
        except (OSError, AttributeError):
            pass
        # Some provider DLLs are loaded with plain LoadLibrary, which still
        # consults PATH; adding the directory there covers that code path too.
        os.environ["PATH"] = str(directory) + os.pathsep + os.environ.get("PATH", "")
    if candidates:
        logger.info("Prepared %d candidate CUDA/cuDNN DLL directories (used %d existing).", len(set(str(p).lower() for p in candidates)), len(seen_dirs))


class LaMaEngine:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.model_path: Path = settings.final_model_path
        self._session: Any = None
        self._input_names: list[str] = []
        self._output_names: list[str] = []
        self._lock = threading.RLock()
        self._error: str | None = None
        self._loaded_at: float | None = None
        self._providers: list[str] = []
        self._requested_providers: list[str] = []
        self._available_providers: list[str] = []
        self._verified = False
        self._version = "unknown"
        self._provider_warning: str | None = None

    # ------------------------------------------------------------------ status
    def suggested_command(self) -> str:
        return "powershell -ExecutionPolicy Bypass -File scripts\\fetch-model.ps1"

    def _missing_message(self, reason: str) -> str:
        return (
            f"LaMa 修复模型权重未就绪：{reason} "
            f"请在项目根目录运行 `{self.suggested_command()}` 下载并校验权重，"
            "然后重新运行 scripts\\start.ps1。详见 README.md「模型配置」。"
            f" 权重来源：{MODEL_REPO}（Apache-2.0），期望 SHA-256：{MODEL_SHA256[:16]}…"
        )

    def _check_file(self) -> str | None:
        path = self.model_path
        if not path.exists():
            return f"未找到 {path}"
        size = path.stat().st_size
        if size != self.settings.model_size:
            return f"{path} 大小 {size} 字节，与期望的 {self.settings.model_size} 字节不一致（下载可能未完成或已损坏）"
        return None

    def _compute_sha256(self) -> str:
        digest = hashlib.sha256()
        with self.model_path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def load(self) -> None:
        with self._lock:
            if self._session is not None:
                return
            problem = self._check_file()
            if problem:
                self._error = self._missing_message(problem)
                raise ModelNotReadyError(self._error)
            try:
                if not self._verified:
                    actual = self._compute_sha256()
                    if actual != self.settings.model_sha256:
                        self._error = self._missing_message(
                            f"SHA-256 校验失败（实际 {actual[:16]}…）。文件可能被下载工具截断或被替换"
                        )
                        raise ModelNotReadyError(self._error)
                    self._verified = True
            except ModelNotReadyError:
                raise
            except OSError as exc:
                self._error = self._missing_message(f"读取失败：{exc}")
                raise ModelNotReadyError(self._error) from exc

            _prepare_gpu_dll_paths()
            try:
                import onnxruntime as ort  # type: ignore
            except Exception as exc:  # pragma: no cover
                self._error = self._missing_message(f"onnxruntime 导入失败（{exc}）。请重新运行 scripts\\setup.ps1")
                raise ModelNotReadyError(self._error) from exc

            available = list(ort.get_available_providers())
            self._available_providers = available
            device = (self.settings.device or "auto").lower()
            if device == "cpu":
                providers = ["CPUExecutionProvider"]
            else:
                preferred = ["CUDAExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider"]
                providers = [name for name in preferred if name in available]
                if device in ("cuda", "gpu") and "CUDAExecutionProvider" not in providers:
                    # still fall back to CPU; the status payload reports the actual providers.
                    pass
                if not providers:
                    providers = ["CPUExecutionProvider"]
            so = ort.SessionOptions()
            so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            if self.settings.threads and self.settings.threads > 0:
                so.intra_op_num_threads = self.settings.threads
                so.inter_op_num_threads = 1
            try:
                session = ort.InferenceSession(str(self.model_path), sess_options=so, providers=providers)
            except Exception as exc:
                self._error = self._missing_message(f"ONNX Runtime 加载失败：{exc}")
                raise ModelNotReadyError(self._error) from exc
            inputs = session.get_inputs()
            outputs = session.get_outputs()
            if len(inputs) < 2:
                self._error = self._missing_message("模型输入不符合 LaMa 图像+蒙版接口")
                raise ModelNotReadyError(self._error)
            self._session = session
            self._input_names = [item.name for item in inputs]
            self._output_names = [item.name for item in outputs]
            self._providers = list(session.get_providers())
            self._requested_providers = list(providers)
            gpu_requested = any(p in ("CUDAExecutionProvider", "DmlExecutionProvider") for p in providers)
            gpu_active = any(p in ("CUDAExecutionProvider", "DmlExecutionProvider") for p in self._providers)
            self._provider_warning = None
            if gpu_requested and not gpu_active:
                self._provider_warning = (
                    "已请求 GPU 推理，但 ONNX Runtime 实际回退到 CPU。常见原因是 CUDA/cuDNN 动态库缺失或版本不匹配；"
                    "请运行 scripts\\setup.ps1 -Gpu（或检查驱动），也可以设置 WATERMARK_DEVICE=cpu 明确使用 CPU。"
                )
                logger.warning("GPU provider requested (%s) but actual providers are %s", providers, self._providers)
            self._loaded_at = time.time()
            self._error = None
            try:
                import onnxruntime

                self._version = str(onnxruntime.__version__)
            except Exception:
                pass

    def ensure_loaded(self) -> None:
        if self._session is None:
            self.load()

    # ------------------------------------------------------------------ status
    def status(self) -> dict[str, Any]:
        """Cheap status for /api/health; does not hash the full weights every request."""
        problem = self._check_file()
        ready = problem is None and self._error is None or self._session is not None
        if self._session is not None:
            ready = True
        message = self._error or (self._missing_message(problem) if problem else "LaMa 权重已找到；首次处理时会校验并加载模型。")
        return {
            "ready": bool(ready),
            "name": "LaMa big-lama (ONNX fp32, 512x512)",
            "source": MODEL_REPO,
            "mirror": MODEL_MIRROR,
            "license": "Apache-2.0",
            "expectedSha256": MODEL_SHA256,
            "expectedBytes": MODEL_SIZE,
            "path": str(self.model_path),
            "present": problem is None,
            "problem": problem,
            "loaded": self._session is not None,
            "loadedAt": self._loaded_at,
            "providers": self._providers,
            "requestedProviders": self._requested_providers,
            "availableProviders": self._available_providers,
            "accelerator": (
                "GPU (CUDA)" if "CUDAExecutionProvider" in self._providers else
                "GPU (DirectML)" if "DmlExecutionProvider" in self._providers else
                "CPU"
            ),
            "providerWarning": self._provider_warning,
            "onnxruntime": self._version,
            "message": message,
        }

    # ------------------------------------------------------------------ inpaint
    @staticmethod
    def _round_side(side: int) -> int:
        return max(16, int(math.ceil(side / 8.0) * 8))

    def suggested_crop_side(self, mask: np.ndarray) -> int:
        ys, xs = np.nonzero(mask)
        if len(xs) == 0:
            raise MaskError("蒙版为空：请至少画一笔或框选水印区域。")
        bw = int(xs.max() - xs.min() + 1)
        bh = int(ys.max() - ys.min() + 1)
        height, width = mask.shape[:2]
        side = max(128, int(math.ceil(max(bw, bh) * 1.8 + 16)))
        return self._round_side(min(max(width, height), side))

    def inpaint(
        self,
        image_rgb: np.ndarray,
        mask: np.ndarray,
        dilate: int = 2,
        crop_side: int | None = None,
    ) -> tuple[np.ndarray, dict[str, Any]]:
        """Inpaint a uint8 RGB image at its original resolution.

        Parameters
        ----------
        image_rgb: HxWx3 uint8 RGB.
        mask: HxW bool/uint8, non-zero means remove.
        dilate: pixels of mask expansion (0-12) to cover anti-aliased edges.
        crop_side: optional fixed square crop side (used for temporal stability).
        """
        self.ensure_loaded()
        assert self._session is not None
        if image_rgb.dtype != np.uint8 or image_rgb.ndim != 3 or image_rgb.shape[2] != 3:
            raise MaskError("内部图像格式应为 RGB uint8。")
        height, width = image_rgb.shape[:2]
        if mask.shape[:2] != (height, width):
            raise MaskError(f"蒙版尺寸 {mask.shape[1]}x{mask.shape[0]} 与原图 {width}x{height} 不一致。")
        mask_u8 = (mask > 0).astype(np.uint8)
        if not mask_u8.any():
            raise MaskError("蒙版为空：请先在水印上涂抹或框选。")
        if dilate is None:
            dilate = 2
        if not isinstance(dilate, int) or dilate < 0 or dilate > 32:
            raise MaskError("dilate 必须是 0–32 的整数。")
        if dilate > 0:
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
            mask_u8 = cv2.dilate(mask_u8, kernel, iterations=dilate)
        ys, xs = np.nonzero(mask_u8)
        x0, x1 = int(xs.min()), int(xs.max()) + 1
        y0, y1 = int(ys.min()), int(ys.max()) + 1
        bw, bh = x1 - x0, y1 - y0

        need = max(128, int(math.ceil(max(bw, bh) * 1.8 + 16)))
        side = max(need, int(crop_side or 0))
        side = self._round_side(min(max(width, height), side))
        # If the chosen side is smaller than the mask bounding box (e.g. a bad
        # caller-supplied crop_side), grow it to fit the mask.
        if side < max(bw, bh):
            side = self._round_side(max(bw, bh))
        cx = (x0 + x1) // 2
        cy = (y0 + y1) // 2
        crop_x0 = cx - side // 2
        crop_y0 = cy - side // 2
        left_pad = max(0, -crop_x0)
        top_pad = max(0, -crop_y0)
        right_pad = max(0, crop_x0 + side - width)
        bottom_pad = max(0, crop_y0 + side - height)

        if left_pad or top_pad or right_pad or bottom_pad:
            img_for_crop = cv2.copyMakeBorder(image_rgb, top_pad, bottom_pad, left_pad, right_pad, cv2.BORDER_REFLECT_101)
            mask_for_crop = cv2.copyMakeBorder(mask_u8, top_pad, bottom_pad, left_pad, right_pad, cv2.BORDER_CONSTANT, value=0)
        else:
            img_for_crop = image_rgb
            mask_for_crop = mask_u8
        nx = crop_x0 + left_pad
        ny = crop_y0 + top_pad
        crop = img_for_crop[ny:ny + side, nx:nx + side]
        crop_mask = mask_for_crop[ny:ny + side, nx:nx + side]

        interp = cv2.INTER_AREA if side >= MODEL_INPUT_SIZE else cv2.INTER_CUBIC
        model_img = cv2.resize(crop, (MODEL_INPUT_SIZE, MODEL_INPUT_SIZE), interpolation=interp)
        model_mask = cv2.resize(crop_mask, (MODEL_INPUT_SIZE, MODEL_INPUT_SIZE), interpolation=cv2.INTER_NEAREST)
        # LaMa-ONNX expects float32 image [0,1] and a binary mask (1 = hole).
        image_tensor = np.transpose(model_img.astype(np.float32) / 255.0, (2, 0, 1))[None]
        mask_tensor = (model_mask > 0).astype(np.float32)[None, None]
        feeds = {
            self._input_names[0]: image_tensor,
            self._input_names[1]: mask_tensor,
        }
        try:
            with self._lock:
                outputs = self._session.run(self._output_names[:1], feeds)
            out = outputs[0]
        except Exception as exc:
            raise ModelNotReadyError(f"LaMa 模型推理失败：{exc}") from exc
        out = np.asarray(out)
        if out.ndim == 4:
            out = out[0]
        if out.ndim != 3:
            raise ModelNotReadyError(f"LaMa 输出形状异常：{out.shape}")
        if out.shape[0] == 3:
            out = np.transpose(out, (1, 2, 0))
        if out.dtype != np.uint8:
            out = out.astype(np.float32)
            if float(np.nanmax(out)) <= 1.5:
                out *= 255.0
            out = np.clip(out, 0, 255).astype(np.uint8)
        if out.shape[:2] != (MODEL_INPUT_SIZE, MODEL_INPUT_SIZE):
            out = cv2.resize(out, (MODEL_INPUT_SIZE, MODEL_INPUT_SIZE), interpolation=cv2.INTER_LINEAR)
        filled = cv2.resize(out, (side, side), interpolation=cv2.INTER_LANCZOS4 if side > MODEL_INPUT_SIZE else cv2.INTER_CUBIC)

        ox0, oy0 = max(0, crop_x0), max(0, crop_y0)
        ox1, oy1 = min(width, crop_x0 + side), min(height, crop_y0 + side)
        sx0, sy0 = ox0 - crop_x0, oy0 - crop_y0
        sx1, sy1 = sx0 + (ox1 - ox0), sy0 + (oy1 - oy0)
        filled_roi = filled[sy0:sy1, sx0:sx1]
        mask_roi = mask_u8[oy0:oy1, ox0:ox1] > 0
        result = image_rgb.copy()
        region = result[oy0:oy1, ox0:ox1]
        region[mask_roi] = filled_roi[mask_roi]
        return result, {
            "cropSide": int(side),
            "maskPixels": int(mask_u8.sum()),
            "inputSize": MODEL_INPUT_SIZE,
        }
