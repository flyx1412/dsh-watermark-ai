"""FastAPI application for the local Watermark AI backend.

Run from the backend directory:
    python -m uvicorn app.main:app --host 127.0.0.1 --port 8765
Or simply: scripts/start.ps1  (Windows) / scripts/start.sh (macOS, Linux)
"""
from __future__ import annotations

import asyncio
import logging
import math
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import cv2
import numpy as np
from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, Field

from .config import Settings, load_settings
from .detection import attach_auto_mask, detect_candidates
from .errors import MaskError, MediaError, ModelNotReadyError, WatermarkError
from .inpaint import LaMaEngine
from .jobs import JobManager, decode_mask_png
from .media import IMAGE_EXTS, VIDEO_EXTS, VIDEO_QUALITY_PRESETS, ffmpeg_exe, ffmpeg_version, frame_as_jpeg, image_info, probe_video
from .storage import AssetRecord, AssetStore

APP_NAME = "Watermark AI local backend"
APP_VERSION = "0.2.0"
logger = logging.getLogger("watermark_ai")
if not logging.getLogger().handlers:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger.setLevel(logging.INFO)


class DetectBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    time: float | None = Field(default=None, ge=0)


class KeyframeBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    time: float = Field(ge=0)
    maskDataUrl: str


class JobBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    kind: str
    assetId: str
    attestation: bool = False
    dilate: int = 2
    quality: str = "balanced"
    maskDataUrl: str | None = None
    keyframes: list[KeyframeBody] | None = None


def _origin_allowed(origin: str, settings: Settings) -> bool:
    if origin.startswith("chrome-extension://") or origin.startswith("moz-extension://") or origin.startswith("safari-web-extension://"):
        return True
    # DSH Desktop renders its UI in an Electron custom-scheme origin.  The
    # bundled DSH client plugin talks to this loopback backend from that page.
    if origin == "dsh-app://app":
        return True
    if origin in settings.allowed_origins:
        return True
    # The DSH (DeepSeek Harness) web UI is a loopback HTTP page.  Allow local
    # loopback pages by default so the bundled DSH client plugin can talk to
    # the user's own 127.0.0.1 backend without weakening access for remote
    # websites.  Non-loopback origins still need an explicit allowlist entry.
    try:
        parsed = urlsplit(origin)
        if parsed.scheme == "http" and (parsed.hostname in ("127.0.0.1", "localhost", "::1") or parsed.hostname == "::ffff:127.0.0.1"):
            return True
    except ValueError:
        pass
    # Explicit allowlist entries may also contain the opt-in wildcard '*'.
    for allowed in settings.allowed_origins:
        if allowed == "*":
            return True
    return False


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    settings.ensure_dirs()
    store = AssetStore(settings)
    engine = LaMaEngine(settings)
    jobs = JobManager(settings, store, engine)
    stop_event = asyncio.Event()

    async def retention_loop() -> None:
        while not stop_event.is_set():
            try:
                removed = await asyncio.to_thread(store.cleanup_expired)
                if removed:
                    logger.info("Retention cleanup removed %s expired files", removed)
            except Exception as exc:  # cleanup must never take the API down
                logger.warning("Retention cleanup failed: %s", exc)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=600.0)
            except asyncio.TimeoutError:
                pass

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        settings.ensure_dirs()
        try:
            store.cleanup_expired()
        except Exception as exc:
            logger.warning("Startup cleanup failed: %s", exc)
        jobs.start()
        task = asyncio.create_task(retention_loop())
        logger.info("Watermark AI backend listening. Data dir: %s; model: %s", settings.data_dir, settings.final_model_path)
        try:
            yield
        finally:
            stop_event.set()
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
            jobs.stop()

    app = FastAPI(
        title=APP_NAME,
        version=APP_VERSION,
        description="Local-only image/video watermark removal backend using LaMa ONNX.",
        lifespan=lifespan,
    )

    # Origin guard: a random web page must not be able to drive the local API.
    @app.middleware("http")
    async def origin_guard(request: Request, call_next):
        origin = request.headers.get("origin")
        if request.method != "OPTIONS" and origin:
            if not _origin_allowed(origin, settings):
                logger.warning("Rejected browser Origin %r (path %s)", origin, request.url.path)
                return JSONResponse(status_code=403, content={"detail": f"不允许的来源（Origin={origin!r}）。请在扩展中配置后端地址，或查看 README 的 WATERMARK_ALLOWED_ORIGINS。"})
            if request.url.path.startswith("/api/") and request.method in ("POST", "PUT", "PATCH", "DELETE"):
                if request.headers.get("x-watermark-client") != "watermark-ai-extension":
                    return JSONResponse(status_code=403, content={"detail": "缺少扩展请求标记 X-Watermark-Client。请使用去水印 AI 扩展或后端测试脚本调用。"})
        return await call_next(request)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["Content-Disposition", "Content-Length", "Accept-Ranges", "Content-Range"],
    )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(_request: Request, exc: RequestValidationError):
        parts = []
        for error in exc.errors()[:6]:
            location = ".".join(str(item) for item in error.get("loc", []) if item != "body")
            parts.append(f"{location}: {error.get('msg', 'invalid value')}" if location else str(error.get("msg", "invalid value")))
        return JSONResponse(status_code=422, content={"detail": "请求参数格式错误：" + "；".join(parts)})

    def require_asset(asset_id: str) -> AssetRecord:
        record = store.get(asset_id)
        if record is None:
            raise HTTPException(status_code=404, detail="上传的素材已过期或后端已重启，请重新选择文件。")
        return record

    def http_watermark_error(exc: WatermarkError) -> HTTPException:
        return HTTPException(status_code=400, detail=str(exc))

    def model_payload() -> dict[str, Any]:
        state = engine.status()
        if state.get("present") and not state.get("loaded"):
            try:
                engine.load()
            except ModelNotReadyError as exc:
                state = engine.status()
                state["ready"] = False
                state["message"] = str(exc)
            else:
                state = engine.status()
        return state

    # ------------------------------------------------------------------ meta
    @app.get("/api/health")
    def health() -> dict[str, Any]:
        model = model_payload()
        try:
            ff = {"available": True, "version": ffmpeg_version(), "executable": ffmpeg_exe()}
        except WatermarkError as exc:
            ff = {"available": False, "version": None, "executable": None, "message": str(exc)}
        if not model.get("ready"):
            message = model.get("message") or "LaMa 模型尚未就绪。"
        elif not ff["available"]:
            message = ff.get("message") or "FFmpeg 不可用。"
        else:
            accelerator = model.get("accelerator") or "CPU"
            message = f"本地后端就绪：LaMa 修复模型已加载（{accelerator}）；媒体处理不会上传到任何第三方。"
            if model.get("providerWarning"):
                message += f" 注意：{model['providerWarning']}"
        return {
            "status": "ok" if model.get("ready") and ff["available"] else "degraded",
            "name": APP_NAME,
            "version": APP_VERSION,
            "message": message,
            "model": model,
            "ffmpeg": ff,
            "limits": settings.limits(),
            "retentionHours": settings.retention_hours,
            "dataDir": str(settings.data_dir),
            "capabilities": {
                "images": ["image/png", "image/jpeg", "image/webp"],
                "videos": ["video/mp4", "video/webm", "video/quicktime"],
                "autoDetection": {"text": "RapidOCR (PP-OCR ONNX)", "overlay": "morphological high-pass heuristic"},
                "autoMaskRefinement": "stroke-level high-pass masks for low-contrast / semi-transparent text; tight boxes for opaque text",
                "inpaintModel": "LaMa big-lama ONNX fp32 (512×512)",
                "maskTools": ["brush", "rectangle", "eraser", "undo", "redo"],
                "videoTracking": "multi-scale masked template matching + LK affine fallback + manual keyframes",
                "videoOutput": {
                    "qualities": ["fast", "balanced", "high"],
                    "audio": "all tracks; MP4-compatible codecs copied, others transcoded to AAC",
                    "subtitles": "text subtitles converted to mov_text; bitmap subtitles skipped",
                    "chapters": True, "metadata": True,
                },
                "cancel": True,
                "retry": True,
            },
            "apiDocs": "/docs",
        }

    # ------------------------------------------------------------------ assets
    @app.post("/api/assets")
    async def upload_asset(file: UploadFile = File(...)):
        submitted_name = os.path.basename((file.filename or "upload").replace("\\", "/")) or "upload"
        suffix = Path(submitted_name).suffix.lower()
        is_image = suffix in IMAGE_EXTS
        is_video = suffix in VIDEO_EXTS
        if not is_image and not is_video:
            await file.close()
            raise HTTPException(
                status_code=415,
                detail="不支持的素材类型。图片支持 PNG/JPG/JPEG/WebP；视频支持 MP4/WebM/MOV（以及 FFmpeg 可解码的常见视频容器）。",
            )
        asset_id = store.new_id("a")
        saved_path = settings.uploads_dir / f"{asset_id}{suffix}"
        poster_path = store.poster_path(asset_id) if is_video else None
        size_limit_mb = settings.max_image_upload_mb if is_image else settings.max_upload_mb
        max_bytes = size_limit_mb * 1024 * 1024
        size = 0
        try:
            with saved_path.open("wb") as out:
                while True:
                    chunk = await file.read(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > max_bytes:
                        raise HTTPException(status_code=413, detail=f"文件超过 {size_limit_mb} MiB 上限，未上传处理。")
                    out.write(chunk)
            if size == 0:
                raise HTTPException(status_code=400, detail="上传的文件为空。")
            if is_image:
                info = image_info(saved_path)
                width, height = int(info["width"]), int(info["height"])
                if width > settings.image_max_side or height > settings.image_max_side:
                    raise HTTPException(
                        status_code=400,
                        detail=(
                            f"图片尺寸 {width}×{height} 超过首版上限 {settings.image_max_side}×{settings.image_max_side}；"
                            "未处理，也不会静默缩小分辨率。请先裁剪/缩放后重试。"
                        ),
                    )
                record = AssetRecord(
                    id=asset_id, kind="image", filename=submitted_name, path=saved_path, size_bytes=size,
                    mime=str(info["mime"]), width=width, height=height, format=str(info["format"]),
                )
            else:
                if poster_path is None:
                    raise HTTPException(status_code=500, detail="内部路径错误")
                info = probe_video(saved_path, poster_path)
                width, height = int(info["width"]), int(info["height"])
                duration = float(info["durationSeconds"])
                fps = float(info["fps"])
                frames = int(info.get("frameCountEstimate") or round(duration * fps))
                if duration > settings.video_max_duration_seconds + 0.05:
                    raise HTTPException(
                        status_code=400,
                        detail=(
                            f"视频时长 {duration:.2f} 秒超过首版上限 {settings.video_max_duration_seconds:g} 秒；"
                            "未开始处理，也未静默降低帧率。请先剪辑成不超过上限的片段后重试。"
                        ),
                    )
                if width > settings.video_max_side or height > settings.video_max_side or width * height > settings.video_max_pixels:
                    raise HTTPException(
                        status_code=400,
                        detail=(
                            f"视频分辨率 {width}×{height} 超过首版 1080p 上限（单边≤{settings.video_max_side}，总像素≤{settings.video_max_pixels}）；"
                            "未开始处理，也未静默降采样。请先缩放/转码后重试。"
                        ),
                    )
                if frames > settings.video_max_frames:
                    raise HTTPException(
                        status_code=400,
                        detail=f"视频预计 {frames} 帧，超过首版 {settings.video_max_frames} 帧上限；请先剪辑或降低帧率后重试。",
                    )
                mime_map = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime", ".mkv": "video/x-matroska"}
                record = AssetRecord(
                    id=asset_id, kind="video", filename=submitted_name, path=saved_path, size_bytes=size,
                    mime=mime_map.get(suffix, "application/octet-stream"), width=width, height=height, format=str(info["format"]),
                    duration_seconds=duration, fps=fps, video_codec=info.get("videoCodec"), has_audio=bool(info.get("hasAudio")),
                    frame_count_estimate=frames, poster_path=poster_path,
                )
            store.add(record)
            return {"asset": record.public(), "limits": settings.limits()}
        except HTTPException:
            raise
        except WatermarkError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Upload inspection failed")
            raise HTTPException(status_code=400, detail=f"无法检查上传的文件：{type(exc).__name__}: {exc}") from exc
        finally:
            await file.close()
            # Only keep the upload if it was successfully recorded.
            if asset_id not in store.assets:
                try:
                    saved_path.unlink(missing_ok=True)
                except OSError:
                    pass
                if poster_path is not None:
                    try:
                        poster_path.unlink(missing_ok=True)
                    except OSError:
                        pass

    @app.get("/api/assets/{asset_id}/frame")
    def asset_frame(asset_id: str, time: float = Query(default=0.0, ge=0)):
        record = require_asset(asset_id)
        if record.kind == "image":
            return FileResponse(record.path)
        duration = float(record.duration_seconds or 0.0)
        t = min(time, max(0.0, duration - 0.001))
        try:
            data = frame_as_jpeg(record.path, t)
        except WatermarkError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/api/assets/{asset_id}/poster")
    def asset_poster(asset_id: str):
        record = require_asset(asset_id)
        if record.kind == "video" and record.poster_path is not None and record.poster_path.exists():
            return FileResponse(record.poster_path, media_type="image/png")
        if record.kind == "image":
            return FileResponse(record.path)
        raise HTTPException(status_code=404, detail="该素材没有海报帧。")

    # ------------------------------------------------------------------ detection
    @app.post("/api/assets/{asset_id}/detect")
    def detect_asset(asset_id: str, body: DetectBody | None = None):
        record = require_asset(asset_id)
        time_seconds = float(body.time or 0.0) if body is not None else 0.0
        try:
            if record.kind == "image":
                with Image.open(record.path) as opened:
                    rgb = np.asarray(ImageOps.exif_transpose(opened).convert("RGB"))
            else:
                from .media import extract_frame

                duration = float(record.duration_seconds or 0.0)
                t = min(max(0.0, time_seconds), max(0.0, duration - 0.001))
                time_seconds = t
                frame_img = extract_frame(record.path, t)
                rgb = np.asarray(frame_img.convert("RGB"))
            candidates = detect_candidates(np.ascontiguousarray(rgb))
            auto = attach_auto_mask(rgb, candidates)
            return {
                "kind": record.kind,
                "time": time_seconds if record.kind == "video" else None,
                "candidates": candidates,
                "method": "RapidOCR PP-OCR ONNX 文字候选 + 高频/半透明叠加层启发式候选；文字候选自动生成像素级编辑蒙版（半透明/旋转文字走笔画精修），仅为建议，可能漏检或误报，请用蒙版工具增删。",
                "count": len(candidates),
                "autoMaskDataUrl": auto.get("autoMaskDataUrl"),
                "autoMaskMeta": auto.get("autoMaskMeta"),
            }
        except WatermarkError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Automatic detection failed")
            raise HTTPException(status_code=500, detail=f"自动检测失败（不影响手动蒙版）：{type(exc).__name__}: {exc}") from exc

    # ------------------------------------------------------------------ jobs
    @app.post("/api/jobs")
    def submit_job(body: JobBody):
        if not body.attestation:
            raise HTTPException(
                status_code=403,
                detail="提交前必须确认：素材为本人所有或已获授权，且不用于绕过 DRM、付费墙或访问控制。",
            )
        if body.kind not in ("image", "video"):
            raise HTTPException(status_code=400, detail="kind 必须是 image 或 video。")
        record = require_asset(body.assetId)
        if record.kind != body.kind:
            raise HTTPException(status_code=400, detail=f"素材类型是 {record.kind}，与请求的 {body.kind} 不一致。")
        if not isinstance(body.dilate, int) or body.dilate < 0 or body.dilate > 12:
            raise HTTPException(status_code=400, detail="dilate（蒙版外扩像素）必须是 0–12 的整数。")
        model = model_payload()
        if not model.get("ready"):
            raise HTTPException(status_code=503, detail=model.get("message") or "LaMa 模型尚未就绪，请查看 README。")
        try:
            if record.kind == "image":
                if not body.maskDataUrl:
                    raise MaskError("缺少图片蒙版 maskDataUrl，请先在图片上涂抹或框选水印区域。")
                mask = decode_mask_png(body.maskDataUrl, record.width, record.height)
                job = jobs.submit_image(record, mask, body.dilate)
            else:
                if not body.keyframes:
                    raise MaskError("视频需要至少一个片头（0 秒）的初始蒙版。请在时间轴回到 0 秒处绘制。")
                if len(body.keyframes) > 16:
                    raise MaskError("最多支持 16 个视频关键帧。")
                fps = float(record.fps or 0.0)
                if fps <= 0:
                    raise MediaError("视频帧率无效。")
                total = max(1, int(record.frame_count_estimate or round((record.duration_seconds or 0.0) * fps)))
                keyframes: dict[int, np.ndarray] = {}
                for item in body.keyframes:
                    if not math.isfinite(item.time) or item.time < 0:
                        raise MaskError("关键帧时间必须是非负秒数。")
                    if item.time > (record.duration_seconds or 0.0) + 0.5:
                        raise MaskError(f"关键帧时间 {item.time:.2f}s 超出视频时长。")
                    idx = min(total - 1, max(0, int(round(item.time * fps))))
                    keyframes[idx] = decode_mask_png(item.maskDataUrl, record.width, record.height)
                if 0 not in keyframes:
                    raise MaskError("视频需要 0 秒处的初始蒙版才能开始跟踪。请在时间轴回到开头，画出第一帧的水印蒙版。")
                if body.quality not in VIDEO_QUALITY_PRESETS:
                    raise HTTPException(status_code=400, detail="视频输出质量参数必须是 fast、balanced 或 high。")
                job = jobs.submit_video(record, keyframes, body.dilate, body.quality)
        except WatermarkError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return job.view()

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str):
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="任务不存在或已随本地缓存清理。")
        return job.view()

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str):
        job = jobs.cancel(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="任务不存在。")
        return job.view()

    @app.get("/api/jobs/{job_id}/result")
    def job_result(job_id: str):
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="任务不存在。")
        if job.status != "done" or job.result is None:
            raise HTTPException(status_code=409, detail="任务尚未完成，没有可下载的结果。")
        suffix = ".png" if job.kind == "image" else ".mp4"
        path = store.result_path(job.id, suffix)
        if not path.exists():
            raise HTTPException(status_code=404, detail="结果文件已过期或被清理，请重新处理。")
        media_type = "image/png" if job.kind == "image" else "video/mp4"
        return FileResponse(path, media_type=media_type, headers={"Cache-Control": "no-store"})

    @app.get("/api/jobs/{job_id}/download")
    def job_download(job_id: str):
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="任务不存在。")
        if job.status != "done" or job.result is None:
            raise HTTPException(status_code=409, detail="任务尚未完成，没有可下载的结果。")
        suffix = ".png" if job.kind == "image" else ".mp4"
        path = store.result_path(job.id, suffix)
        if not path.exists():
            raise HTTPException(status_code=404, detail="结果文件已过期或被清理，请重新处理。")
        filename = str(job.result.get("filename") or f"watermark-ai-{job.id}{suffix}")
        media_type = "image/png" if job.kind == "image" else "video/mp4"
        return FileResponse(path, media_type=media_type, filename=filename, headers={"Cache-Control": "no-store"})

    # ------------------------------------------------------------------ cache/cleanup
    @app.delete("/api/cache")
    def clear_cache():
        if jobs.has_active_jobs():
            raise HTTPException(status_code=409, detail="还有任务在排队或处理中，请先等待完成或取消，再清理本地缓存。")
        result = store.clear_cache()
        jobs.clear_finished_jobs()
        return {"ok": True, **result, "message": "本地上传、蒙版、任务结果和预览缓存已清除。"}

    @app.get("/api/cache/status")
    def cache_status():
        def dir_stats(directory: Path) -> dict[str, Any]:
            if not directory.exists():
                return {"files": 0, "bytes": 0}
            files = [p for p in directory.iterdir() if p.is_file()]
            return {"files": len(files), "bytes": sum(p.stat().st_size for p in files)}
        return {
            "assets": len(store.assets),
            "uploads": dir_stats(settings.uploads_dir),
            "results": dir_stats(settings.results_dir),
            "posters": dir_stats(settings.posters_dir),
            "retentionHours": settings.retention_hours,
            "dataDir": str(settings.data_dir),
        }

    @app.get("/")
    def root():
        return {
            "name": APP_NAME,
            "version": APP_VERSION,
            "message": "这是去水印 AI 的本地后端。请在 Chrome/Edge 扩展中操作，或访问 /docs 查看 API。",
            "health": "/api/health",
            "docs": "/docs",
        }

    return app


app = create_app()
