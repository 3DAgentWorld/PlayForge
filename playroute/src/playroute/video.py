"""Video probing, dense frame extraction, and lossless zoom cropping."""
from __future__ import annotations

import hashlib
import json
import math
import subprocess
from pathlib import Path
from typing import Any

from PIL import Image

from .config import VALID_VIEWS


def sha256_file(path: str | Path) -> str:
    """Compute the SHA-256 hex digest of a file."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def dense_timestamps(
    start: float,
    end: float,
    view: str,
    *,
    max_frames: int = 240,
    fps: float = 4.0,
) -> list[float]:
    """Generate dense sampling timestamps for an inspection window.

    Uses a 0.25s dense step (4 fps) across detail, transition, and overview views,
    capped at ``max_frames`` frames per query window.
    """
    if view not in VALID_VIEWS:
        raise ValueError(f"view must be one of {VALID_VIEWS}")
    if not all(math.isfinite(x) for x in (start, end)) or start < 0.0 or end <= start:
        raise ValueError(f"invalid interval [{start}, {end}]")
    if not math.isfinite(fps) or fps <= 0.0:
        raise ValueError(f"invalid fps: {fps}")
    rate = float(fps)
    count = min(max_frames, max(1, math.ceil((end - start) * rate)))
    step = max(1.0 / rate, (end - start) / count)
    return [start + i * step for i in range(count)]


class VideoReader:
    """Thin ffmpeg/ffprobe wrapper for probing and decoding video frames."""

    def __init__(self, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe") -> None:
        self.ffmpeg = ffmpeg
        self.ffprobe = ffprobe

    def probe(self, video_path: str | Path) -> float:
        """Return the video duration in seconds."""
        proc = subprocess.run(
            [
                self.ffprobe,
                "-v",
                "error",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                str(video_path),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
        meta = json.loads(proc.stdout)
        if not any(s.get("codec_type") == "video" for s in meta.get("streams", [])):
            raise ValueError(f"source has no video stream: {video_path}")
        duration = float(meta["format"]["duration"])
        if not math.isfinite(duration) or duration <= 0.0:
            raise ValueError(f"invalid video duration: {duration}")
        return duration

    def decode_frame(self, video_path: str | Path, seconds: float, out_path: str | Path) -> Path:
        """Decode a single frame at ``seconds`` to ``out_path`` as a PNG."""
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                self.ffmpeg,
                "-v",
                "error",
                "-nostdin",
                "-y",
                "-threads",
                "2",
                "-i",
                str(video_path),
                "-ss",
                format(float(seconds), ".9f"),
                "-frames:v",
                "1",
                "-threads",
                "1",
                str(out),
            ],
            check=True,
            capture_output=True,
            timeout=120,
        )
        if not out.is_file():
            raise ValueError(f"failed to decode frame at {seconds:.3f}s from {video_path}")
        return out


def crop_zoom_frame(
    src_path: str | Path,
    box: list[float] | tuple[float, float, float, float],
    out_path: str | Path,
    *,
    max_scale: float = 3.0,
    max_dimension: float = 1536.0,
) -> dict[str, Any]:
    """Crop a normalized [left, top, right, bottom] box and save a lossless magnified PNG."""
    if (
        len(box) != 4
        or any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) for v in box)
        or not (0.0 <= box[0] < box[2] <= 1.0 and 0.0 <= box[1] < box[3] <= 1.0)
    ):
        raise ValueError("box must be normalized [left, top, right, bottom] within [0, 1]")

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src_path) as image:
        px = (
            int(box[0] * image.width),
            int(box[1] * image.height),
            int(box[2] * image.width),
            int(box[3] * image.height),
        )
        if px[2] - px[0] < 2 or px[3] - px[1] < 2:
            raise ValueError("crop box is too small")
        crop = image.crop(px)
        scale = min(max_scale, max_dimension / max(crop.size))
        resized = crop.resize(
            (max(1, round(crop.width * scale)), max(1, round(crop.height * scale))),
            Image.Resampling.NEAREST,
        )
        resized.save(out, format="PNG")

    raw = out.read_bytes()
    return {
        "path": str(out.resolve()),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "crop_box": [float(v) for v in box],
        "bytes": raw,
    }
