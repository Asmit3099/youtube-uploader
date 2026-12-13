"""Media helpers (ffmpeg via the imageio-ffmpeg package)."""

from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path

from .config import ConfigError


def ffmpeg_exe() -> str:
    try:
        import imageio_ffmpeg
    except ImportError:
        raise ConfigError("ffmpeg is needed for this. Run:  .venv\\Scripts\\python.exe -m pip install imageio-ffmpeg") from None
    return imageio_ffmpeg.get_ffmpeg_exe()


def image_to_reel(image: Path, out: Path, seconds: int = 6) -> Path:
    """Still image -> vertical 1080x1920 H.264 video with a silent AAC track (valid Instagram Reel)."""
    vf = ("scale=1080:1920:force_original_aspect_ratio=decrease,"
          "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=black,format=yuv420p")
    cmd = [ffmpeg_exe(), "-y", "-loglevel", "error",
           "-loop", "1", "-framerate", "30", "-t", str(seconds), "-i", str(image),
           "-f", "lavfi", "-t", str(seconds), "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
           "-vf", vf, "-c:v", "libx264", "-profile:v", "high", "-preset", "medium", "-crf", "18", "-r", "30",
           "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True)
    return out


# --------------------------------------------------------------------------- photos for Instagram
FEED_MIN_RATIO, FEED_MAX_RATIO = 0.8, 1.91     # 4:5 portrait .. 1.91:1 landscape
FEED_MAX_WIDTH = 1440
STORY_MAX = (1080, 1920)


def image_size(path: Path) -> tuple[int, int]:
    """(width, height) of an image, read by ffmpeg."""
    r = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(path)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    m = re.search(r"Video: .*?(\d{2,5})x(\d{2,5})", r.stderr)
    if not m:
        raise ValueError(f"{path.name}: not a readable image")
    return int(m.group(1)), int(m.group(2))


def _even(n: float) -> int:
    return max(2, int(n) // 2 * 2)


def feed_geometry(w: int, h: int, fit: str = "pad") -> tuple[str | None, int, int, int, int]:
    """How to make an image fit Instagram's feed: (pad|crop|None, W, H, final width, final height).

    Too tall (narrower than 4:5) or too wide (wider than 1.91:1) images are padded with black bars
    (fit="pad") or centre-cropped (fit="crop") to the nearest allowed shape, then scaled to at most
    1440 px wide. Final sizes are even and stay inside the allowed range.
    """
    r = w / h
    op, W, H = None, w, h
    if r < FEED_MIN_RATIO:
        op = fit
        W, H = (math.ceil(h * FEED_MIN_RATIO), h) if fit == "pad" else (w, math.floor(w / FEED_MIN_RATIO))
    elif r > FEED_MAX_RATIO:
        op = fit
        W, H = (w, math.ceil(w / FEED_MAX_RATIO)) if fit == "pad" else (math.floor(h * FEED_MAX_RATIO), h)
    scale = min(1.0, FEED_MAX_WIDTH / W)
    tw = _even(W * scale)
    th = _even(round(tw * H / W / 2) * 2)
    while tw / th < FEED_MIN_RATIO:
        th -= 2
    while tw / th > FEED_MAX_RATIO:
        th += 2
    return op, W, H, tw, th


def prepare_image(src: Path, out: Path, kind: str = "feed", fit: str = "pad") -> Path:
    """Convert an image to an Instagram-ready JPEG: feed shape rules for posts and carousels,
    at most 1080x1920 for stories."""
    if fit not in ("pad", "crop"):
        raise ValueError(f"fit must be pad or crop, not {fit!r}")
    w, h = image_size(src)
    if kind == "story":
        s = min(1.0, STORY_MAX[0] / w, STORY_MAX[1] / h)
        filters = [f"scale={_even(w * s)}:{_even(h * s)}"]
    else:
        op, W, H, tw, th = feed_geometry(w, h, fit)
        filters = []
        if op == "pad":
            filters.append(f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black")
        elif op == "crop":
            filters.append(f"crop={W}:{H}")
        filters.append(f"scale={tw}:{th}")
    filters.append("format=yuvj420p")
    subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(src), "-vf", ",".join(filters),
                    "-frames:v", "1", "-q:v", "2", str(out)], check=True)
    return out


COVER_SIZE = (1080, 1920)   # Reel covers are 9:16


def prepare_cover(src: Path, out: Path, fit: str = "blur") -> Path:
    """Make a 1080x1920 JPEG Reel cover. A vertical image is just scaled. Anything else (e.g. a
    1280x720 YouTube thumbnail) is shown whole over a blurred, enlarged copy of itself (fit="blur"),
    or centre-cropped to 9:16 (fit="crop")."""
    if fit not in ("blur", "crop"):
        raise ValueError(f"cover_fit must be blur or crop, not {fit!r}")
    w, h = image_size(src)
    W, H = COVER_SIZE
    if abs(w / h - W / H) < 0.02:
        args = ["-vf", f"scale={W}:{H},format=yuvj420p"]
    elif fit == "crop":
        args = ["-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},format=yuvj420p"]
    else:
        args = ["-filter_complex",
                f"[0]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},gblur=sigma=40,"
                f"eq=brightness=-0.08[bg];[0]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];"
                f"[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuvj420p"]
    subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(src), *args,
                    "-frames:v", "1", "-q:v", "2", str(out)], check=True)
    return out
