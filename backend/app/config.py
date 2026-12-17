"""Runtime configuration for the local Watermark AI backend."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = Path(__file__).resolve().parents[1]

MODEL_FILENAME = "lama_fp32.onnx"
MODEL_REPO = "https://huggingface.co/Carve/LaMa-ONNX"
MODEL_MIRROR = "https://hf-mirror.com/Carve/LaMa-ONNX/resolve/main/lama_fp32.onnx"
MODEL_SHA256 = "1faef5301d78db7dda502fe59966957ec4b79dd64e16f03ed96913c7a4eb68d6"
MODEL_SIZE = 208044816


def _load_dotenv(path: Path) -> None:
    """Load simple KEY=VALUE lines from .env without overriding real env vars."""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except ValueError:
        return default


@dataclass
class Settings:
    root_dir: Path = PROJECT_ROOT
    backend_dir: Path = BACKEND_DIR
    data_dir: Path = field(default_factory=lambda: BACKEND_DIR / "data")
    models_dir: Path = field(default_factory=lambda: BACKEND_DIR / "models")
    host: str = "127.0.0.1"
    port: int = 8765
    device: str = "auto"
    image_max_side: int = 4096
    video_max_duration_seconds: float = 60.0
    video_max_side: int = 1920
    video_max_pixels: int = 1920 * 1080
    video_max_frames: int = 3600
    max_upload_mb: int = 512
    max_image_upload_mb: int = 128
    retention_hours: float = 24.0
    allowed_origins: tuple[str, ...] = ()
    model_path: Path | None = None
    model_sha256: str = MODEL_SHA256
    model_size: int = MODEL_SIZE
    threads: int = 0
    debug: bool = False

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def results_dir(self) -> Path:
        return self.data_dir / "results"

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"

    @property
    def posters_dir(self) -> Path:
        return self.data_dir / "posters"

    @property
    def final_model_path(self) -> Path:
        return self.model_path or (self.models_dir / MODEL_FILENAME)

    def ensure_dirs(self) -> None:
        for directory in (self.data_dir, self.uploads_dir, self.results_dir, self.tmp_dir, self.posters_dir):
            directory.mkdir(parents=True, exist_ok=True)

    def limits(self) -> dict:
        return {
            "imageMaxSide": self.image_max_side,
            "videoMaxDurationSeconds": self.video_max_duration_seconds,
            "videoMaxSide": self.video_max_side,
            "videoMaxPixels": self.video_max_pixels,
            "videoMaxFrames": self.video_max_frames,
            "maxUploadMb": self.max_upload_mb,
            "maxImageUploadMb": self.max_image_upload_mb,
            "retentionHours": self.retention_hours,
        }


def load_settings() -> Settings:
    _load_dotenv(PROJECT_ROOT / ".env")
    settings = Settings()
    settings.host = os.environ.get("WATERMARK_HOST", settings.host)
    settings.port = _int_env("WATERMARK_PORT", settings.port)
    settings.device = os.environ.get("WATERMARK_DEVICE", settings.device).lower()
    settings.data_dir = Path(os.environ.get("WATERMARK_DATA_DIR", str(settings.data_dir))).expanduser().resolve()
    settings.models_dir = Path(os.environ.get("WATERMARK_MODELS_DIR", str(settings.models_dir))).expanduser().resolve()
    model_env = os.environ.get("WATERMARK_MODEL_PATH")
    settings.model_path = Path(model_env).expanduser().resolve() if model_env else None
    settings.image_max_side = _int_env("WATERMARK_IMAGE_MAX_SIDE", settings.image_max_side)
    settings.video_max_duration_seconds = _float_env("WATERMARK_VIDEO_MAX_DURATION", settings.video_max_duration_seconds)
    settings.video_max_side = _int_env("WATERMARK_VIDEO_MAX_SIDE", settings.video_max_side)
    settings.video_max_pixels = _int_env("WATERMARK_VIDEO_MAX_PIXELS", settings.video_max_pixels)
    settings.video_max_frames = _int_env("WATERMARK_VIDEO_MAX_FRAMES", settings.video_max_frames)
    settings.max_upload_mb = _int_env("WATERMARK_MAX_UPLOAD_MB", settings.max_upload_mb)
    settings.max_image_upload_mb = _int_env("WATERMARK_MAX_IMAGE_UPLOAD_MB", settings.max_image_upload_mb)
    settings.retention_hours = _float_env("WATERMARK_RETENTION_HOURS", settings.retention_hours)
    origins = os.environ.get("WATERMARK_ALLOWED_ORIGINS", "").strip()
    settings.allowed_origins = tuple(item.strip() for item in origins.split(",") if item.strip())
    settings.threads = _int_env("WATERMARK_THREADS", settings.threads)
    settings.debug = os.environ.get("WATERMARK_DEBUG", "0").lower() in ("1", "true", "yes")
    return settings
