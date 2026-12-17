"""Background job queue and image/video processing pipelines."""
from __future__ import annotations

import base64
import binascii
import io
import logging
import math
import os
import queue
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageOps

from .config import Settings
from .errors import JobCancelled, MaskError, MediaError, WatermarkError
from .inpaint import LaMaEngine
from .media import VIDEO_QUALITY_PRESETS, RawVideoReader, RawVideoWriter, ffmpeg_info
from .storage import AssetRecord, AssetStore
from .tracking import MaskTracker

logger = logging.getLogger("watermark_ai.jobs")


def decode_mask_png(data_url: str, width: int, height: int) -> np.ndarray:
    """Decode a data:image/png;base64 mask to a boolean array matching width/height."""
    if not isinstance(data_url, str) or not data_url.strip():
        raise MaskError("缺少蒙版数据。")
    payload = data_url.strip()
    if "," in payload and payload.lower().startswith("data:"):
        header, payload = payload.split(",", 1)
        if "image/png" not in header.lower():
            raise MaskError("蒙版必须是 PNG data URL。")
    try:
        raw = base64.b64decode(payload, validate=False)
    except (binascii.Error, ValueError) as exc:
        raise MaskError(f"蒙版 PNG 的 base64 数据无法解码：{exc}") from exc
    try:
        with Image.open(io.BytesIO(raw)) as img:
            img.load()
            if img.size != (width, height):
                raise MaskError(f"蒙版尺寸 {img.size[0]}×{img.size[1]} 与原素材 {width}×{height} 不一致。")
            gray = img.convert("L")
            arr = np.asarray(gray)
    except MaskError:
        raise
    except Exception as exc:
        raise MaskError(f"无法解析蒙版 PNG：{exc}") from exc
    mask = arr > 127
    if not mask.any():
        raise MaskError("蒙版为空：请先涂抹或框选水印区域。")
    return mask


@dataclass
class JobRecord:
    id: str
    kind: str
    asset_id: str
    dilate: int = 2
    quality: str = "balanced"
    mask: np.ndarray | None = None
    keyframes: dict[int, np.ndarray] = field(default_factory=dict)
    allowed_initial_index_zero: bool = True
    status: str = "queued"
    progress: float = 0.0
    message: str = "排队等待处理"
    error: str | None = None
    result: dict[str, Any] | None = None
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)

    def view(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "status": self.status,
            "progress": round(max(0.0, min(1.0, self.progress)), 4),
            "message": self.message,
            "error": self.error,
            "result": self.result,
            "createdAt": self.created_at,
            "startedAt": self.started_at,
            "finishedAt": self.finished_at,
        }


class JobManager:
    def __init__(self, settings: Settings, store: AssetStore, engine: LaMaEngine):
        self.settings = settings
        self.store = store
        self.engine = engine
        self._jobs: dict[str, JobRecord] = {}
        self._lock = threading.RLock()
        self._queue: "queue.Queue[str | None]" = queue.Queue()
        self._worker: threading.Thread | None = None
        self._stopping = False

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self._stopping = False
        self._worker = threading.Thread(target=self._loop, name="watermark-ai-worker", daemon=True)
        self._worker.start()

    def stop(self) -> None:
        self._stopping = True
        self._queue.put(None)
        if self._worker is not None:
            self._worker.join(timeout=8)

    def submit_image(self, asset: AssetRecord, mask: np.ndarray, dilate: int) -> JobRecord:
        job = JobRecord(id=self.store.new_id("j"), kind="image", asset_id=asset.id, dilate=dilate, mask=mask)
        with self._lock:
            self._jobs[job.id] = job
        self._queue.put(job.id)
        return job

    def submit_video(self, asset: AssetRecord, keyframes: dict[int, np.ndarray], dilate: int, quality: str = "balanced") -> JobRecord:
        if quality not in VIDEO_QUALITY_PRESETS:
            quality = "balanced"
        job = JobRecord(id=self.store.new_id("j"), kind="video", asset_id=asset.id, dilate=dilate, quality=quality, keyframes=keyframes)
        with self._lock:
            self._jobs[job.id] = job
        self._queue.put(job.id)
        return job

    def get(self, job_id: str) -> JobRecord | None:
        with self._lock:
            return self._jobs.get(job_id)

    def cancel(self, job_id: str) -> JobRecord | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if job.status in ("queued", "running"):
                job.cancel_event.set()
                if job.status == "queued":
                    job.status = "cancelled"
                    job.message = "已取消（尚未开始处理）"
                    job.finished_at = time.time()
                    job.progress = 0.0
                else:
                    job.message = "正在取消…（若当前帧正在推理，会等它结束）"
            return job

    def has_active_jobs(self) -> bool:
        with self._lock:
            return any(job.status in ("queued", "running") for job in self._jobs.values())

    def clear_finished_jobs(self) -> None:
        with self._lock:
            for job_id in [key for key, job in self._jobs.items() if job.status not in ("queued", "running")]:
                self._jobs.pop(job_id, None)

    def files_for_job(self, job_id: str) -> list[Path]:
        results: list[Path] = []
        if not self.settings.results_dir.exists():
            return results
        for path in self.settings.results_dir.iterdir():
            if path.name in (f"result-{job_id}.png", f"result-{job_id}.mp4", f".partial-{job_id}.mp4"):
                results.append(path)
        return results

    def cleanup_job_files(self, job_id: str) -> None:
        for path in self.files_for_job(job_id):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    # ------------------------------------------------------------------ worker
    def _loop(self) -> None:
        while True:
            job_id = self._queue.get()
            if job_id is None:
                return
            with self._lock:
                job = self._jobs.get(job_id)
            if job is None or job.status == "cancelled" or job.cancel_event.is_set():
                continue
            try:
                with self._lock:
                    job.status = "running"
                    job.started_at = time.time()
                    job.progress = 0.01
                    job.message = "开始处理…"
                if job.kind == "image":
                    result = self._run_image(job)
                else:
                    result = self._run_video(job)
                if job.cancel_event.is_set():
                    raise JobCancelled()
                with self._lock:
                    job.status = "done"
                    job.progress = 1.0
                    job.message = "处理完成"
                    job.result = result
                    job.finished_at = time.time()
                    job.mask = None
                    job.keyframes = {}
            except JobCancelled:
                self.cleanup_job_files(job.id)
                with self._lock:
                    job.status = "cancelled"
                    job.message = "已取消"
                    job.finished_at = time.time()
                    job.mask = None
                    job.keyframes = {}
            except WatermarkError as exc:
                self.cleanup_job_files(job.id)
                with self._lock:
                    job.status = "error"
                    job.error = str(exc)
                    job.message = "处理失败"
                    job.finished_at = time.time()
                    job.mask = None
                    job.keyframes = {}
            except Exception as exc:  # unexpected bug: log details server side, concise UI error
                logger.exception("Unexpected error in job %s", job.id)
                self.cleanup_job_files(job.id)
                with self._lock:
                    job.status = "error"
                    job.error = f"后端内部错误：{type(exc).__name__}: {exc}"
                    job.message = "处理失败"
                    job.finished_at = time.time()
                    job.mask = None
                    job.keyframes = {}

    def _set_progress(self, job: JobRecord, value: float, message: str) -> None:
        with self._lock:
            job.progress = max(0.0, min(0.995, value))
            job.message = message

    # ------------------------------------------------------------------ image
    def _run_image(self, job: JobRecord) -> dict[str, Any]:
        started = time.perf_counter()
        asset = self.store.get(job.asset_id)
        if asset is None or asset.kind != "image":
            raise WatermarkError("上传的图片已过期或后端已重启，请重新选择文件再试。")
        if job.mask is None:
            raise MaskError("缺少图片蒙版。")
        self._set_progress(job, 0.08, "正在加载 LaMa 模型…")
        self.engine.ensure_loaded()
        with Image.open(asset.path) as opened:
            oriented = ImageOps.exif_transpose(opened)
            if oriented.size != (asset.width, asset.height):
                raise MediaError("图片尺寸与上传时的检测结果不一致，请重新上传。")
            has_alpha = oriented.mode in ("RGBA", "LA") or "transparency" in oriented.info
            icc = oriented.info.get("icc_profile")
            if has_alpha:
                rgba = np.asarray(oriented.convert("RGBA"), dtype=np.uint8)
                rgb = np.ascontiguousarray(rgba[:, :, :3])
                alpha = np.ascontiguousarray(rgba[:, :, 3])
            else:
                rgb = np.ascontiguousarray(np.asarray(oriented.convert("RGB"), dtype=np.uint8))
                alpha = None
        if job.cancel_event.is_set():
            raise JobCancelled()
        self._set_progress(job, 0.22, "AI 正在修复水印区域…")
        result_rgb, info = self.engine.inpaint(rgb, job.mask, dilate=job.dilate)
        if job.cancel_event.is_set():
            raise JobCancelled()
        self._set_progress(job, 0.92, "正在写出原分辨率 PNG…")
        if alpha is not None:
            out_arr = np.dstack([result_rgb, alpha])
            out_img = Image.fromarray(out_arr, "RGBA")
        else:
            out_img = Image.fromarray(result_rgb, "RGB")
        out_path = self.store.result_path(job.id, ".png")
        tmp_path = self.store.result_path(job.id, ".tmp.png")
        try:
            save_kwargs: dict[str, Any] = {"format": "PNG", "compress_level": 6}
            if icc:
                save_kwargs["icc_profile"] = icc
            out_img.save(tmp_path, **save_kwargs)
            os.replace(tmp_path, out_path)
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        elapsed = time.perf_counter() - started
        return {
            "kind": "image",
            "width": asset.width,
            "height": asset.height,
            "mime": "image/png",
            "filename": f"{Path(asset.filename).stem}-no-watermark.png",
            "outputUrl": f"/api/jobs/{job.id}/result",
            "maskCoveragePixels": int(info.get("maskPixels", 0)),
            "processingSeconds": round(elapsed, 3),
            "model": "LaMa big-lama ONNX fp32 (512×512, Apache-2.0)",
            "note": "已按原分辨率输出 PNG；原图未修改。请检查大面积/复杂纹理区域是否有涂抹感。",
        }

    # ------------------------------------------------------------------ video
    def _run_video(self, job: JobRecord) -> dict[str, Any]:
        started = time.perf_counter()
        asset = self.store.get(job.asset_id)
        if asset is None or asset.kind != "video":
            raise WatermarkError("上传的视频已过期或后端已重启，请重新选择文件再试。")
        if not job.keyframes or 0 not in job.keyframes:
            raise MaskError("视频至少需要片头（0 秒）的初始蒙版。")
        if asset.fps is None or asset.fps <= 0:
            raise MediaError("视频帧率无效，无法处理。")
        self._set_progress(job, 0.02, "正在加载 LaMa 模型…")
        self.engine.ensure_loaded()
        temp_output = self.store.result_path(job.id, ".partial.mp4")
        final_output = self.store.result_path(job.id, ".mp4")
        for path in (temp_output, final_output):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

        reader = RawVideoReader(asset.path, asset.width, asset.height)
        writer = RawVideoWriter(asset.path, temp_output, asset.width, asset.height, float(asset.fps), bool(asset.has_audio), quality=job.quality)
        total_estimate = int(asset.frame_count_estimate or round((asset.duration_seconds or 1.0) * asset.fps))
        total_estimate = max(1, total_estimate)
        tracker: MaskTracker | None = None
        crop_side: int | None = None
        frame_count = 0
        scores: list[float] = []
        strategies: dict[str, int] = {}
        low_confidence: list[int] = []
        keyframe_indices = sorted(job.keyframes.keys())
        try:
            writer.start()
            reader.start()
            for buf in reader.frames():
                if job.cancel_event.is_set():
                    raise JobCancelled()
                rgb = np.frombuffer(buf, dtype=np.uint8).reshape((asset.height, asset.width, 3)).copy()
                gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
                if frame_count == 0:
                    mask = job.keyframes[0].copy()
                    tracker = MaskTracker(gray, mask)
                    crop_side = self.engine.suggested_crop_side(mask)
                    score = 1.0
                    strategy = "keyframe"
                elif frame_count in job.keyframes:
                    mask = job.keyframes[frame_count].copy()
                    assert tracker is not None
                    tracker.reset(gray, mask)
                    crop_side = max(int(crop_side or 0), self.engine.suggested_crop_side(mask))
                    score = 1.0
                    strategy = "keyframe"
                else:
                    assert tracker is not None
                    step = tracker.update(gray)
                    mask = step.mask
                    score = float(step.score)
                    strategy = step.strategy
                strategies[strategy] = strategies.get(strategy, 0) + 1
                scores.append(score)
                if score < 0.30:
                    low_confidence.append(frame_count)
                processed, _info = self.engine.inpaint(
                    rgb, mask, dilate=job.dilate, crop_side=crop_side,
                )
                if job.cancel_event.is_set():
                    raise JobCancelled()
                writer.write(processed.tobytes())
                frame_count += 1
                progress = 0.04 + 0.93 * min(1.0, frame_count / float(total_estimate))
                self._set_progress(
                    job, progress,
                    f"逐帧跟踪并修复：{frame_count}/{total_estimate} 帧（{strategy}，置信度 {score:.2f}）",
                )
            reader.finish()
            writer.finish()
            if job.cancel_event.is_set():
                raise JobCancelled()
            if frame_count == 0:
                raise MediaError("视频没有可处理的帧。")
            self._set_progress(job, 0.98, "正在整理并校验输出视频…")
            out_info = ffmpeg_info(temp_output)
            if out_info.get("width") not in (None, asset.width) or out_info.get("height") not in (None, asset.height):
                logger.warning("Output size mismatch for job %s: %s", job.id, out_info)
            os.replace(temp_output, final_output)
            out_duration = out_info.get("durationSeconds")
            elapsed = time.perf_counter() - started
            tracked_frames = max(0, frame_count - len([i for i in keyframe_indices if i < frame_count]))
            mean_score = round(float(sum(scores) / len(scores)), 3) if scores else 0.0
            min_score = round(float(min(scores)), 3) if scores else 0.0
            mux_report = writer.report
            audio_tracks = mux_report.get("audioTracks", [])
            subtitle_tracks = mux_report.get("subtitleTracks", [])
            out_audio_streams = out_info.get("audioStreams") or []
            out_subtitle_streams = out_info.get("subtitleStreams") or []
            return {
                "kind": "video",
                "width": asset.width,
                "height": asset.height,
                "fps": float(asset.fps),
                "durationSeconds": float(out_duration) if out_duration is not None else asset.duration_seconds,
                "hasAudio": bool(out_info.get("hasAudio", asset.has_audio)),
                "mime": "video/mp4",
                "filename": f"{Path(asset.filename).stem}-no-watermark.mp4",
                "outputUrl": f"/api/jobs/{job.id}/result",
                "framesProcessed": frame_count,
                "processingSeconds": round(elapsed, 3),
                "quality": job.quality,
                "videoEncoder": {
                    "codec": "libx264",
                    "preset": VIDEO_QUALITY_PRESETS[job.quality]["preset"],
                    "crf": int(VIDEO_QUALITY_PRESETS[job.quality]["crf"]),
                    "pixelFormat": "yuv420p",
                },
                "audioTracks": audio_tracks,
                "audioTrackCount": len(out_audio_streams),
                "audioCopiedTracks": sum(1 for item in audio_tracks if item.get("copied")),
                "audioTranscodedTracks": sum(1 for item in audio_tracks if not item.get("copied")),
                "subtitleTracks": subtitle_tracks,
                "subtitleTrackCount": len(out_subtitle_streams),
                "subtitlesSkipped": mux_report.get("subtitlesSkipped", []),
                "chapterCount": int(out_info.get("chapterCount") or 0),
                "sourceChapterCount": int(mux_report.get("chaptersInput") or 0),
                "metadataCopied": bool(mux_report.get("metadataCopied")),
                "tracking": {
                    "trackedFrames": tracked_frames,
                    "keyframes": len(keyframe_indices),
                    "meanConfidence": mean_score,
                    "minConfidence": min_score,
                    "lowConfidenceFrames": low_confidence[:30],
                    "strategies": strategies,
                },
                "model": "LaMa big-lama ONNX fp32 (512×512, Apache-2.0) + screen-space mask tracker",
                "note": (
                    "已逐帧跟踪蒙版并用 LaMa 修复，输出 H.264 MP4，保留原分辨率与帧率；"
                    "所有音轨已映射（MP4 兼容编码直接复制，其余按轨转 AAC），文本字幕转为 mov_text、章节与全局元数据尝试保留。"
                    "位图字幕等不能放入 MP4 的额外轨道会跳过并记录在结果中。"
                    "如某段跟踪不准，可在该时间点添加修正关键帧后重新处理。"
                ),
            }
        except JobCancelled:
            raise
        except WatermarkError:
            raise
        except Exception as exc:
            raise WatermarkError(f"视频处理失败：{type(exc).__name__}: {exc}") from exc
        finally:
            try:
                reader.abort()
            except Exception:
                pass
            try:
                writer.abort()
            except Exception:
                pass
            for path in (temp_output,):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
