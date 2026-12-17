"""Local temporary asset/result storage with a simple retention policy."""
from __future__ import annotations

import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import Settings
from .errors import MediaError


@dataclass
class AssetRecord:
    id: str
    kind: str
    filename: str
    path: Path
    size_bytes: int
    mime: str
    width: int
    height: int
    format: str
    created_at: float = field(default_factory=time.time)
    duration_seconds: float | None = None
    fps: float | None = None
    video_codec: str | None = None
    has_audio: bool | None = None
    frame_count_estimate: int | None = None
    poster_path: Path | None = None

    def public(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "filename": self.filename,
            "sizeBytes": self.size_bytes,
            "mime": self.mime,
            "width": self.width,
            "height": self.height,
            "format": self.format,
            "createdAt": self.created_at,
        }
        if self.kind == "video":
            data.update({
                "durationSeconds": self.duration_seconds,
                "fps": self.fps,
                "videoCodec": self.video_codec,
                "hasAudio": self.has_audio,
                "frameCountEstimate": self.frame_count_estimate,
            })
        return data


class AssetStore:
    def __init__(self, settings: Settings):
        self.settings = settings
        settings.ensure_dirs()
        self.assets: dict[str, AssetRecord] = {}

    def new_id(self, prefix: str = "") -> str:
        return (prefix + uuid.uuid4().hex[:16])

    def upload_path(self, suffix: str) -> Path:
        return self.settings.uploads_dir / f"{self.new_id('u')}{suffix}"

    def poster_path(self, asset_id: str) -> Path:
        return self.settings.posters_dir / f"{asset_id}.png"

    def result_path(self, job_id: str, suffix: str) -> Path:
        return self.settings.results_dir / f"result-{job_id}{suffix}"

    def add(self, record: AssetRecord) -> None:
        self.assets[record.id] = record

    def get(self, asset_id: str) -> AssetRecord | None:
        return self.assets.get(asset_id)

    def remove(self, asset_id: str) -> bool:
        record = self.assets.pop(asset_id, None)
        if record is None:
            return False
        for path in (record.path, record.poster_path):
            if path is not None:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
        return True

    def cleanup_expired(self) -> int:
        """Remove files older than the configured retention window."""
        cutoff = time.time() - self.settings.retention_hours * 3600.0
        removed = 0
        for directory in (self.settings.uploads_dir, self.settings.results_dir, self.settings.posters_dir, self.settings.tmp_dir):
            if not directory.exists():
                continue
            for path in directory.iterdir():
                if not path.is_file():
                    continue
                try:
                    if path.stat().st_mtime < cutoff:
                        path.unlink(missing_ok=True)
                        removed += 1
                except OSError:
                    continue
        for asset_id, record in list(self.assets.items()):
            if record.created_at < cutoff:
                self.assets.pop(asset_id, None)
        return removed

    def clear_cache(self) -> dict[str, int]:
        removed_files = 0
        for directory in (self.settings.uploads_dir, self.settings.results_dir, self.settings.posters_dir, self.settings.tmp_dir):
            if not directory.exists():
                continue
            for path in directory.iterdir():
                try:
                    if path.is_file():
                        path.unlink()
                        removed_files += 1
                    elif path.is_dir():
                        shutil.rmtree(path, ignore_errors=True)
                except OSError:
                    pass
        removed_assets = len(self.assets)
        self.assets.clear()
        return {"removedFiles": removed_files, "removedAssets": removed_assets}
