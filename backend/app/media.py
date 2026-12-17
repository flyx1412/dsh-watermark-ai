"""FFmpeg/Pillow media probing and raw-frame streaming helpers."""
from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from PIL import Image, ImageOps, UnidentifiedImageError

from .errors import JobCancelled, MediaError

ALLOWED_IMAGE_FORMATS = {"PNG", "JPEG", "WEBP"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_EXTS = {".mp4", ".m4v", ".webm", ".mov", ".mkv", ".avi", ".wmv", ".flv", ".mpg", ".mpeg", ".ts", ".mts", ".m2ts", ".3gp"}
VIDEO_INPUT_EXTS = {".mp4", ".webm", ".mov"}  # highlighted in the UI; others are accepted by FFmpeg too
# H.264 encoding quality presets.  All are MP4/H.264+AAC compatible; "high"
# spends more CPU time on the encoder and produces a larger file.
VIDEO_QUALITY_PRESETS: dict[str, dict[str, str]] = {
    "fast": {"preset": "veryfast", "crf": "22", "label": "快速 / 较小文件"},
    "balanced": {"preset": "medium", "crf": "18", "label": "平衡（默认）"},
    "high": {"preset": "slow", "crf": "14", "label": "高画质（较慢、文件更大）"},
}
# Audio codecs MP4 can normally carry without re-encoding.  Everything else is
# transcoded to AAC per-track; the original codec is recorded in the result.
AUDIO_COPY_CODECS = {"aac", "mp3", "alac", "ac3", "eac3"}
# Text subtitle codecs which FFmpeg can convert to MP4 mov_text.  Bitmap
# subtitle formats (PGS/DVD/DVB) cannot be represented as mov_text and are
# skipped (without failing the whole job).
TEXT_SUBTITLE_CODECS = {
    "subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text", "microdvd", "subviewer", "subviewer1", "jacosub", "sami", "stl",
}
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_FFMPEG_EXE: str | None = None


def ffmpeg_exe() -> str:
    """Return an FFmpeg executable: env override, imageio-ffmpeg, or PATH."""
    global _FFMPEG_EXE
    if _FFMPEG_EXE and Path(_FFMPEG_EXE).is_file():
        return _FFMPEG_EXE
    override = os.environ.get("WATERMARK_FFMPEG")
    if override and Path(override).is_file():
        _FFMPEG_EXE = str(Path(override).resolve())
        return _FFMPEG_EXE
    try:
        import imageio_ffmpeg  # type: ignore

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).is_file():
            _FFMPEG_EXE = str(Path(exe).resolve())
            return _FFMPEG_EXE
    except Exception:
        pass
    found = shutil.which("ffmpeg")
    if found:
        _FFMPEG_EXE = found
        return found
    raise MediaError(
        "FFmpeg 不可用：请重新运行 scripts/start.ps1（会自动补装 imageio-ffmpeg），"
        "或设置环境变量 WATERMARK_FFMPEG 指向 ffmpeg 可执行文件。详见 README「安装与启动」。"
    )


def ffmpeg_version() -> str | None:
    try:
        proc = subprocess.run([ffmpeg_exe(), "-hide_banner", "-version"], capture_output=True, timeout=20, creationflags=_NO_WINDOW)
        text = proc.stdout.decode("utf-8", "replace")
        match = re.search(r"ffmpeg version\s+(\S+)", text)
        return match.group(1) if match else (text.splitlines()[0][:120] if text else None)
    except Exception:
        return None


def image_info(path: Path) -> dict[str, Any]:
    """Validate and inspect a still image. Returns oriented (EXIF-transposed) dimensions."""
    try:
        with Image.open(path) as im:
            fmt = (im.format or "").upper()
            if fmt not in ALLOWED_IMAGE_FORMATS:
                raise MediaError(f"仅支持 PNG / JPEG / WebP 静态图片，识别到 {fmt or '未知格式'}。")
            if int(getattr(im, "n_frames", 1) or 1) > 1:
                raise MediaError("不支持动图 / 多帧图片；请改用视频功能，或先导出一张静态帧。")
            im.load()
            oriented = ImageOps.exif_transpose(im)
            width, height = oriented.size
            mode = oriented.mode
    except MediaError:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise MediaError(f"无法读取图片（文件可能损坏或不是图片）：{exc}") from exc
    except Image.DecompressionBombError as exc:
        raise MediaError("图片像素过多，超过安全上限；本机首版仅支持单边不超过 4096 像素的图片。") from exc
    mime = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}[fmt]
    return {"width": width, "height": height, "format": fmt.lower(), "mime": mime, "mode": mode}


def _parse_ffmpeg_info(text: str) -> dict[str, Any]:
    lines = text.splitlines()
    video_line = next((line for line in lines if "Stream #" in line and "Video:" in line), None)
    if video_line is None:
        detail = next((line.strip() for line in lines if line.strip()), "无法识别的视频流")
        raise MediaError(f"无法解码视频或不支持的容器：{detail[:300]}")
    duration = None
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if match:
        hh, mm, ss = match.groups()
        duration = int(hh) * 3600 + int(mm) * 60 + float(ss)
    fps = None
    fm = re.search(r"(\d+(?:\.\d+)?)\s+fps\b", video_line) or re.search(r"(\d+(?:\.\d+)?)\s+tbr\b", video_line)
    if fm:
        val = float(fm.group(1))
        if val > 0 and math.isfinite(val):
            fps = val
    codec_match = re.search(r"Video:\s*([A-Za-z0-9_]+)", video_line)
    dim_match = re.search(r"(?<![\w])(\d{1,5})x(\d{1,5})(?![\w])", video_line.split("Video:", 1)[-1])
    width, height = (int(dim_match.group(1)), int(dim_match.group(2))) if dim_match else (None, None)
    # Enumerate audio / subtitle streams from the input summary.  We keep the
    # absolute input index and relative ordinal so the muxer can map all tracks
    # without relying on guesswork.  Object-based streams (MKV) may not expose
    # each subtitle here, but those are not muxable into MP4 as mov_text anyway.
    audio_streams: list[dict[str, Any]] = []
    subtitle_streams: list[dict[str, Any]] = []
    stream_re = re.compile(
        r"^\s*Stream #0:(\d+)(?:\[[^\]]*\])?(?:\(([^)]*)\))?:\s*(Video|Audio|Subtitle):\s*([A-Za-z0-9_]+)(.*)$"
    )
    audio_ordinal = 0
    subtitle_ordinal = 0
    for line in lines:
        match = stream_re.match(line)
        if not match:
            continue
        idx_s, language, kind, codec, rest = match.groups()
        stream_info = {
            "index": int(idx_s),
            "codec": codec.lower(),
            "language": language or None,
            "default": "(default)" in rest,
        }
        if kind == "Audio":
            stream_info["ordinal"] = audio_ordinal
            audio_ordinal += 1
            audio_streams.append(stream_info)
        elif kind == "Subtitle":
            stream_info["ordinal"] = subtitle_ordinal
            subtitle_ordinal += 1
            subtitle_streams.append(stream_info)
    chapter_count = sum(1 for line in lines if re.match(r"^\s*Chapter #\d+:\d+", line))
    return {
        "width": width,
        "height": height,
        "durationSeconds": duration,
        "fps": fps,
        "videoCodec": codec_match.group(1) if codec_match else None,
        "hasAudio": bool(audio_streams),
        "audioStreams": audio_streams,
        "audioCount": len(audio_streams),
        "subtitleStreams": subtitle_streams,
        "subtitleCount": len(subtitle_streams),
        "chapterCount": chapter_count,
        "hasChapters": chapter_count > 0,
        "hasSubtitles": bool(subtitle_streams),
    }


def ffmpeg_info(path: Path) -> dict[str, Any]:
    proc = subprocess.run(
        [ffmpeg_exe(), "-hide_banner", "-nostdin", "-i", str(path)],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=_NO_WINDOW,
    )
    return _parse_ffmpeg_info(proc.stderr.decode("utf-8", "replace"))


def extract_frame(path: Path, time_seconds: float, output_png: Path | None = None) -> Image.Image:
    """Extract one frame as an oriented RGB Pillow image (via a temp PNG)."""
    tmp_path: Path | None = None
    if output_png is None:
        fd, name = tempfile.mkstemp(prefix="wm-frame-", suffix=".png")
        os.close(fd)
        tmp_path = Path(name)
        output_png = tmp_path
    output_png.parent.mkdir(parents=True, exist_ok=True)
    try:
        if output_png.exists():
            output_png.unlink()
        proc = subprocess.run(
            [ffmpeg_exe(), "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
             "-ss", f"{max(0.0, time_seconds):.3f}", "-i", str(path), "-frames:v", "1",
             "-an", "-sn", "-c:v", "png", "-f", "image2", str(output_png)],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=_NO_WINDOW,
        )
        if proc.returncode != 0 or not output_png.exists() or output_png.stat().st_size == 0:
            # Retry at t=0 when a seek beyond the final keyframe produced nothing.
            if time_seconds > 0:
                return extract_frame(path, 0.0, output_png)
            detail = proc.stderr.decode("utf-8", "replace").strip().splitlines()
            raise MediaError("无法从视频提取预览帧" + (f"：{detail[-1][:250]}" if detail else "。"))
        with Image.open(output_png) as im:
            im.load()
            return ImageOps.exif_transpose(im).convert("RGB")
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except OSError:
                pass


def frame_as_jpeg(path: Path, time_seconds: float) -> bytes:
    """Return a JPEG frame for canvas editing when the browser cannot decode the video."""
    proc = subprocess.run(
        [ffmpeg_exe(), "-hide_banner", "-nostdin", "-loglevel", "error", "-ss", f"{max(0.0, time_seconds):.3f}",
         "-i", str(path), "-frames:v", "1", "-an", "-sn", "-c:v", "mjpeg", "-q:v", "2", "-f", "image2pipe", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_NO_WINDOW,
    )
    if proc.returncode != 0 or not proc.stdout:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        raise MediaError("无法读取该视频帧" + (f"：{detail[-300:]}" if detail else "。"))
    return proc.stdout


def probe_video(path: Path, poster_path: Path) -> dict[str, Any]:
    """Probe a video and write its first frame as PNG. Dimensions come from the decoded frame."""
    info = ffmpeg_info(path)
    if info.get("durationSeconds") is None:
        raise MediaError("无法读取视频时长；文件可能已损坏或不是受支持的视频。")
    if not info.get("fps"):
        raise MediaError("无法读取视频帧率；文件可能已损坏或不是受支持的视频。")
    try:
        if not poster_path.exists():
            extract_frame(path, 0.0, poster_path)
        with Image.open(poster_path) as frame:
            frame.load()
            width, height = frame.size
    except MediaError:
        raise
    except Exception as exc:
        raise MediaError(f"无法为视频生成首帧预览：{exc}") from exc
    fps = float(info["fps"])
    duration = float(info["durationSeconds"])
    info.update({
        "width": int(width), "height": int(height),
        "frameCountEstimate": int(round(duration * fps)),
        "format": path.suffix.lstrip(".").lower(), "mime": "video/mp4",
    })
    return info


# ---------------------------------------------------------------------------
# Raw-frame streaming used by the video inpainting job


class RawVideoReader:
    """Decode all video frames to RGB24 bytes through an FFmpeg stdout pipe."""

    def __init__(self, path: Path, width: int, height: int):
        self.path = path
        self.width = width
        self.height = height
        self.frame_bytes = width * height * 3
        self._proc: subprocess.Popen[bytes] | None = None
        self._stderr_file = tempfile.TemporaryFile()

    def start(self) -> None:
        self._proc = subprocess.Popen(
            [ffmpeg_exe(), "-hide_banner", "-nostdin", "-loglevel", "error",
             "-i", str(self.path), "-map", "0:v:0", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            stdout=subprocess.PIPE, stderr=self._stderr_file, creationflags=_NO_WINDOW,
        )

    def frames(self) -> Iterator[bytes]:
        if self._proc is None:
            self.start()
        assert self._proc is not None and self._proc.stdout is not None
        while True:
            buf = self._proc.stdout.read(self.frame_bytes)
            if not buf:
                break
            if len(buf) != self.frame_bytes:
                raise MediaError("视频解码返回了不完整的帧，文件可能已损坏。")
            yield buf

    def finish(self) -> None:
        if self._proc is not None:
            code = self._proc.wait()
            if code != 0:
                self._stderr_file.seek(0)
                detail = self._stderr_file.read().decode("utf-8", "replace").strip()
                raise MediaError("视频解码失败：" + detail[-500:])
            self._proc = None

    def abort(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            try:
                self._proc.kill()
            except OSError:
                pass
        self.close()

    def error_detail(self) -> str:
        try:
            self._stderr_file.seek(0)
            return self._stderr_file.read().decode("utf-8", "replace").strip()
        except Exception:
            return ""

    def close(self) -> None:
        try:
            self._stderr_file.close()
        except Exception:
            pass


class RawVideoWriter:
    """Encode raw RGB24 frames and mux remaining tracks from the original asset.

    Video is re-encoded to H.264 (required because every frame is inpainted);
    everything else is preserved where the MP4 container allows it: all audio
    tracks (codecs already MP4-compatible are stream-copied, others are
    transcoded to AAC), text subtitles (converted to mov_text), chapters and
    global metadata.  Bitmap subtitles and unsupported auxiliary tracks are
    reported as skipped rather than failing the job.
    """

    def __init__(
        self,
        source: Path,
        output: Path,
        width: int,
        height: int,
        fps: float,
        has_audio: bool,
        quality: str = "balanced",
    ):
        self.source = source
        self.output = output
        self.width = width
        self.height = height
        self.fps = fps
        self.has_audio = has_audio
        self.quality = quality if quality in VIDEO_QUALITY_PRESETS else "balanced"
        self._proc: subprocess.Popen[bytes] | None = None
        self._stderr_file = tempfile.TemporaryFile()
        self.report: dict[str, Any] = {
            "quality": self.quality,
            "preset": VIDEO_QUALITY_PRESETS[self.quality]["preset"],
            "crf": int(VIDEO_QUALITY_PRESETS[self.quality]["crf"]),
            "audioTracks": [],
            "subtitleTracks": [],
            "subtitlesSkipped": [],
            "chaptersInput": 0,
            "metadataCopied": False,
        }

    def start(self) -> None:
        # ffmpeg -i summarizes all streams; parse it once so each mapped track
        # can get the right codec option.  ffmpeg_info never raises here for a
        # previously uploaded/probed file, but tolerate missing optional data.
        info = ffmpeg_info(self.source)
        audio_streams = sorted(info.get("audioStreams") or [], key=lambda item: int(item.get("ordinal", 0)))
        all_subtitles = list(info.get("subtitleStreams") or [])
        text_subtitles = [item for item in all_subtitles if str(item.get("codec", "")).lower() in TEXT_SUBTITLE_CODECS]
        skipped_subtitles = [item for item in all_subtitles if item not in text_subtitles]

        preset = VIDEO_QUALITY_PRESETS[self.quality]
        cmd: list[str] = [
            ffmpeg_exe(), "-y", "-hide_banner", "-nostdin", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{self.width}x{self.height}",
            "-r", f"{self.fps:.6f}", "-i", "-", "-i", str(self.source),
            "-map", "0:v:0",
        ]
        report_audio: list[dict[str, Any]] = []
        if audio_streams:
            for stream in audio_streams:
                cmd += ["-map", f"1:a:{int(stream['ordinal'])}"]
        elif info.get("hasAudio") or self.has_audio:
            # Fallback for an unexpected ffmpeg -i formatting difference.  The
            # output still carries the track(s); we just cannot choose codecs
            # per track in this defensive path.
            cmd += ["-map", "1:a?"]
            report_audio.append({"ordinal": 0, "sourceCodec": "unknown", "outputCodec": "aac", "copied": False, "default": True})

        for out_index, stream in enumerate(text_subtitles):
            cmd += ["-map", f"1:s:{int(stream.get('ordinal', 0))}"]

        # Global metadata + chapters come from the original media input (input 1),
        # not from the rawvideo stdin input 0.
        cmd += ["-map_metadata", "1", "-map_chapters", "1"]
        cmd += ["-c:v", "libx264", "-preset", preset["preset"], "-crf", preset["crf"], "-pix_fmt", "yuv420p"]

        # Per-track audio codec choice.  FFmpeg's :a:N stream specifier uses the
        # ordinal among output audio streams, which matches our mapping order.
        if audio_streams:
            for out_index, stream in enumerate(audio_streams):
                source_codec = str(stream.get("codec", "")).lower()
                copied = source_codec in AUDIO_COPY_CODECS
                if copied:
                    cmd += [f"-c:a:{out_index}", "copy"]
                else:
                    cmd += [f"-c:a:{out_index}", "aac", f"-b:a:{out_index}", "192k"]
                cmd += [f"-disposition:a:{out_index}", "default" if stream.get("default") else "0"]
                report_audio.append({
                    "ordinal": out_index,
                    "sourceCodec": source_codec or "unknown",
                    "outputCodec": source_codec if copied else "aac",
                    "copied": copied,
                    "default": bool(stream.get("default")),
                    "language": stream.get("language"),
                })
        elif report_audio:
            # Defensive fallback path: transcode whatever audio the source has.
            cmd += ["-c:a", "aac", "-b:a", "192k"]

        report_subtitles: list[dict[str, Any]] = []
        for out_index, stream in enumerate(text_subtitles):
            source_codec = str(stream.get("codec", "")).lower()
            if source_codec == "mov_text":
                cmd += [f"-c:s:{out_index}", "copy"]
            else:
                cmd += [f"-c:s:{out_index}", "mov_text"]
            cmd += [f"-disposition:s:{out_index}", "default" if stream.get("default") else "0"]
            report_subtitles.append({
                "ordinal": out_index,
                "sourceCodec": source_codec,
                "outputCodec": "mov_text",
                "language": stream.get("language"),
                "default": bool(stream.get("default")),
            })
        cmd += ["-movflags", "+faststart", str(self.output)]

        self.report.update({
            "audioTracks": report_audio,
            "subtitleTracks": report_subtitles,
            "subtitlesSkipped": [
                {"codec": str(item.get("codec", "")), "language": item.get("language")} for item in skipped_subtitles
            ],
            "chaptersInput": int(info.get("chapterCount") or 0),
            "metadataCopied": True,
        })
        self._proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self._stderr_file, creationflags=_NO_WINDOW)

    def write(self, rgb_frame: bytes) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise MediaError("视频编码器尚未启动。")
        try:
            self._proc.stdin.write(rgb_frame)
        except (BrokenPipeError, OSError) as exc:
            detail = self.error_detail()
            raise MediaError("视频编码器提前退出：" + (detail[-500:] or str(exc))) from exc

    def finish(self) -> None:
        if self._proc is None:
            raise MediaError("视频编码器尚未启动。")
        try:
            if self._proc.stdin is not None:
                self._proc.stdin.close()
        except OSError:
            pass
        code = self._proc.wait()
        if code != 0:
            detail = self.error_detail()
            raise MediaError("视频编码失败：" + (detail[-500:] or f"ffmpeg exit code {code}"))
        self._proc = None

    def error_detail(self) -> str:
        try:
            self._stderr_file.seek(0)
            return self._stderr_file.read().decode("utf-8", "replace").strip()
        except Exception:
            return ""

    def abort(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            try:
                self._proc.kill()
            except OSError:
                pass
        self.close()

    def close(self) -> None:
        try:
            self._stderr_file.close()
        except Exception:
            pass
