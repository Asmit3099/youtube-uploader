"""Media helpers (ffmpeg via the imageio-ffmpeg package)."""

from __future__ import annotations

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
