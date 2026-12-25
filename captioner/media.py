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


BLEND = SAMPLE_RATE // 200  # 5 thousandths of a second on each side of a cut


def render(original: Path, clips, target: Path, takes: Path | None = None) -> None:
    """The edited sound. Joins are blended with sound from INSIDE the removed part, so the length
    is exactly that of the clips and nothing that was kept gets shorter. takes: the folder with
    new recordings; those bring their own volume and length of blend."""
    opened = {None: open_audio(original)}

    def of(clip):
        name = clip[2]["take"] if len(clip) > 2 else None
        if name not in opened:
            opened[name] = open_audio(takes / f"{name}.wav")
        return opened[name]

    def take(clip, first, last):
        sound = of(clip)
        inside = np.asarray(sound[max(first, 0):max(min(last, len(sound)), 0)], dtype=np.float32)
        if len(clip) > 2:
            inside = inside * clip[2]["gain"]
        return np.pad(inside, (max(-first, 0), max(last - max(first, 0) - len(inside), 0)))

    def half(clip, wanted=BLEND):
        return min(wanted, (clip[1] - clip[0]) // 2)

    def join(clip, following):
        wanted = [c[2]["fade"] * SAMPLE_RATE // 2000 for c in (clip, following) if len(c) > 2]
        same = clip[2:] and following[2:] and clip[2]["take"] == following[2]["take"]
        wanted = max(wanted) if wanted and not same else BLEND
        return min(half(clip, wanted), half(following, wanted))

    temporary = target.with_suffix(".tmp")
    with wave.open(str(temporary), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SAMPLE_RATE)
        out.setnframes(sum(c[1] - c[0] for c in clips))

        def write(samples):
            out.writeframesraw(np.asarray(samples).round().clip(-32768, 32767).astype("<i2").tobytes())

        skip = 0  # already written as part of the join before
        for n, clip in enumerate(clips):
            s, e = clip[:2]
            following = clips[n + 1] if n + 1 < len(clips) else None
            h = join(clip, following) if following else 0
            at, until = s + skip, e - h
            if n == 0 and (s > 0 or len(clip) > 2):  # starts in the middle of a recording
                f = min(half(clip), until - at)
                write(take(clip, s, s + f) * np.linspace(0, 1, f, dtype=np.float32))
                at = s + f
            ends_early = e < len(of(clip)) or len(clip) > 2
            f = half(clip) if not following and ends_early and e - at >= BLEND else 0
            while at < until - f:
                step = min(until - f, at + (1 << 20))
                write(take(clip, at, step))
                at = step
            if f:
                write(take(clip, until - f, until) * np.linspace(1, 0, f, dtype=np.float32))
            if h:
                ramp = np.linspace(0, 1, 2 * h, dtype=np.float32)
                write(take(clip, e - h, e + h) * (1 - ramp)
                      + take(following, following[0] - h, following[0] + h) * ramp)
            skip = h
    temporary.replace(target)


# ---------------------------------------------------------------- new recordings
FRAME = SAMPLE_RATE // 100
SILENT = 60       # a level (of 32768) below this is not a voice
LOUDEST = 0.97    # volume matching never goes above this share of the maximum


def _levels(audio):
    count = len(audio) // FRAME
    frames = np.asarray(audio[:count * FRAME], dtype=np.float32).reshape(count, FRAME)
    return np.sqrt((frames ** 2).mean(axis=1)) if count else np.zeros(1, np.float32)


def examine(audio) -> dict:
    """Where the voice is in a new recording, and whether the recording is usable."""
    levels = _levels(audio)
    top = float(np.percentile(levels, 98))
    duration = len(audio) / SAMPLE_RATE
    voice = np.flatnonzero(levels > max(SILENT, top * .06, min(float(np.percentile(levels, 10)) * 2.5, top * .2)))
    silent = top < SILENT or not len(voice)
    # Room before and after, because soft sounds such as s, h and f are easily missed.
    start = 0 if silent else max(0, voice[0] / 100 - .1)
    end = duration if silent else min(duration, voice[-1] / 100 + .16)
    peaks = np.abs(np.asarray(audio, dtype=np.int32))
    wide = max(1, len(peaks) // 300)
    outline = [int(peaks[i:i + wide].max()) >> 7 for i in range(0, len(peaks), wide)]
    return {"duration": round(duration, 3), "from": round(start, 3), "to": round(end, 3), "silent": silent,
            "too_loud": int((peaks >= 32500).sum()) > 20, "outline": outline}


def voice_level(audio) -> float:
    """How loud the speech is, ignoring the pauses."""
    levels = _levels(audio)
    speech = levels[levels > max(SILENT, float(np.percentile(levels, 95)) * .2)]
    return float(np.sqrt((speech ** 2).mean())) if len(speech) else 0.0


def matching_gain(take, around) -> float:
    """One volume for the whole take; the voice itself is not processed."""
    own, wanted = voice_level(take), voice_level(around)
    gain = min(max(wanted / own, .25), 4) if own and wanted else 1.0
    peak = int(np.abs(np.asarray(take, dtype=np.int32)).max(initial=1))
    return round(min(gain, max(LOUDEST * 32767 / max(peak, 1), .25)), 4)
