"""Reading audio and video files with FFmpeg."""
import re
import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np

from .config import SAMPLE_RATE


PEAKS_PER_SECOND = 100
WAV_HEADER = 44  # bytes before the sound in the files written here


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


def wrap_as_wav(pcm: Path, target: Path) -> None:
    """The master timeline. The model reads this file and the page plays it, so a word's
    time means exactly the same moment in both."""
    with wave.open(str(target), "wb") as out, open(pcm, "rb") as sound:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SAMPLE_RATE)
        out.setnframes(pcm.stat().st_size // 2)
        while chunk := sound.read(1 << 20):
            out.writeframesraw(chunk)


def open_audio(path: Path) -> np.ndarray:
    """Samples stay on disk until they are used, so long files need little memory."""
    return np.memmap(path, dtype=np.int16, mode="r", offset=WAV_HEADER)


def make_peaks(path: Path, target: Path) -> None:
    """The outline for the waveform: the loudest moment in every hundredth of a second,
    one byte each. Made once, however often the page zooms."""
    audio, step = open_audio(path), SAMPLE_RATE // PEAKS_PER_SECOND
    with open(target, "wb") as out:
        for start in range(0, len(audio), step * 6000):
            block = np.abs(np.asarray(audio[start:start + step * 6000], dtype=np.int32))
            block = np.pad(block, (0, -len(block) % step)).reshape(-1, step)
            out.write((block.max(axis=1) >> 7).clip(0, 255).astype(np.uint8).tobytes())


def to_float(samples) -> np.ndarray:
    return np.asarray(samples, dtype=np.float32) / 32768.0
