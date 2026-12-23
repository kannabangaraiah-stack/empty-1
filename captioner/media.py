"""Reading audio and video files with FFmpeg."""
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np

from .config import SAMPLE_RATE


class MediaError(Exception):
    pass


def ffmpeg_path() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    import imageio_ffmpeg  # bundled copy, so there is nothing extra to install
    return imageio_ffmpeg.get_ffmpeg_exe()


def extract_audio(source: Path, target: Path) -> float:
    """Write the first audio track as raw 16-bit 16 kHz mono; return seconds."""
    result = subprocess.run(
        [ffmpeg_path(), "-hide_banner", "-nostdin", "-y", "-i", str(source),
         "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE),
         # Keep caption times equal to the file's own clock when audio starts late.
         "-af", "aresample=async=1:first_pts=0", "-f", "s16le", str(target)],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    log = result.stderr
    if "matches no streams" in log:
        raise MediaError("This file has no audio track, so there is nothing to transcribe.")
    size = target.stat().st_size if target.exists() else 0
    if size == 0:
        if re.search(r"No space left", log):
            raise MediaError("Your disk is full. Free some space and try again.")
        raise MediaError("This file could not be read. It may be damaged, or not an audio "
                         "or video file. Try exporting it again as MP3, WAV or MP4.")
    return size / 2 / SAMPLE_RATE


def make_preview(pcm: Path, target: Path) -> None:
    """A small file every browser can play, whatever format was imported."""
    subprocess.run(
        [ffmpeg_path(), "-hide_banner", "-nostdin", "-y", "-f", "s16le", "-ar",
         str(SAMPLE_RATE), "-ac", "1", "-i", str(pcm), "-c:a", "libmp3lame", "-b:a", "64k",
         str(target)], capture_output=True, check=True)


def open_audio(pcm: Path) -> np.ndarray:
    """Samples stay on disk until they are used, so long files need little memory."""
    return np.memmap(pcm, dtype=np.int16, mode="r")


def to_float(samples) -> np.ndarray:
    return np.asarray(samples, dtype=np.float32) / 32768.0
