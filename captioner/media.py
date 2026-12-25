"""Reading audio and video files with FFmpeg."""
import re
import shutil
import subprocess
import tempfile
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


def extract_audio(source: Path, target: Path, rate=SAMPLE_RATE, channels=1) -> float:
    """Write the first audio track as raw 16-bit sound; return seconds."""
    result = subprocess.run(
        [ffmpeg_path(), "-hide_banner", "-nostdin", "-y", "-i", str(source),
         "-map", "0:a:0", "-vn", "-ac", str(channels), "-ar", str(rate),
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
    return size / 2 / channels / rate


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


def mix(clips, load, scale=1, channels=1):
    """The edited sound, a part at a time: arrays of whole samples, one column per channel.
    Joins are blended with sound from INSIDE the removed part, so the length is exactly that of
    the clips and nothing that was kept gets shorter. New recordings bring their own volume and
    length of blend. load(take id, or None for the original) gives the sound; scale: how many of
    its samples make one sample of the clips. Player and export both use this."""
    opened = {}

    def of(clip):
        name = clip[2]["take"] if len(clip) > 2 else None
        if name not in opened:
            sound = load(name)
            opened[name] = sound if sound.ndim == 2 else sound.reshape(-1, 1)
        return opened[name]

    def take(clip, first, last):
        sound = of(clip)
        inside = np.asarray(sound[max(first, 0):max(min(last, len(sound)), 0)], dtype=np.float32)
        if inside.shape[1] < channels:  # a new recording has one channel; its level stays
            inside = np.repeat(inside, channels, axis=1)
        if len(clip) > 2:
            inside = inside * clip[2]["gain"]
        return np.pad(inside, ((max(-first, 0), max(last - max(first, 0) - len(inside), 0)), (0, 0)))

    def ramp(start, end, count):
        return np.linspace(start, end, count, dtype=np.float32)[:, None]

    def whole(samples):
        return samples.round().clip(-32768, 32767).astype("<i2")

    shortest = BLEND * scale

    def half(clip, wanted=shortest):
        return min(wanted, (clip[1] - clip[0]) // 2)

    def join(clip, following):
        wanted = [c[2]["fade"] * SAMPLE_RATE * scale // 2000 for c in (clip, following) if len(c) > 2]
        same = clip[2:] and following[2:] and clip[2]["take"] == following[2]["take"]
        wanted = max(wanted) if wanted and not same else shortest
        return min(half(clip, wanted), half(following, wanted))

    clips = [[c[0] * scale, c[1] * scale, *c[2:]] for c in clips]
    skip = 0  # already given as part of the join before
    for n, clip in enumerate(clips):
        s, e = clip[:2]
        following = clips[n + 1] if n + 1 < len(clips) else None
        h = join(clip, following) if following else 0
        at, until = s + skip, e - h
        if n == 0 and (s > 0 or len(clip) > 2):  # starts in the middle of a recording
            f = min(half(clip), until - at)
            yield whole(take(clip, s, s + f) * ramp(0, 1, f))
            at = s + f
        # A higher sample rate can give the original a few samples more; that is not a cut.
        ends_early = e + 64 * (scale - 1) < len(of(clip)) or len(clip) > 2
        f = half(clip) if not following and ends_early and e - at >= shortest else 0
        while at < until - f:
            step = min(until - f, at + (1 << 20))
            yield whole(take(clip, at, step))
            at = step
        if f:
            yield whole(take(clip, until - f, until) * ramp(1, 0, f))
        if h:
            up = ramp(0, 1, 2 * h)
            yield whole(take(clip, e - h, e + h) * (1 - up)
                        + take(following, following[0] - h, following[0] + h) * up)
        skip = h


def render(original: Path, clips, target: Path, takes: Path | None = None) -> None:
    """The edited sound for the player. takes: the folder with new recordings."""
    temporary = target.with_suffix(".tmp")
    with wave.open(str(temporary), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SAMPLE_RATE)
        out.setnframes(sum(c[1] - c[0] for c in clips))
        for part in mix(clips, lambda name: open_audio(takes / f"{name}.wav" if name else original)):
            out.writeframesraw(part.tobytes())
    temporary.replace(target)


# ---------------------------------------------------------------- export
FULL_RATE = 48000  # three samples for each one of the timeline, so every cut stays exact


def channels_of(source: Path) -> int:
    """1 for mono, else 2."""
    log = subprocess.run([ffmpeg_path(), "-hide_banner", "-nostdin", "-i", str(source)],
                         capture_output=True, text=True, encoding="utf-8", errors="replace").stderr
    line = re.search(r"Audio: .*", log)
    return 1 if line and re.search(r"\bmono\b|\b1 channels\b", line.group()) else 2


def decode_full(source: Path, target: Path, channels: int) -> np.ndarray:
    """The sound in full quality, on the same clock as audio.wav."""
    extract_audio(source, target, FULL_RATE, channels)
    return np.memmap(target, dtype="<i2", mode="r").reshape(-1, channels)


ENCODERS = {"m4a": ["-c:a", "aac", "-movflags", "+faststart", "-f", "ipod"],
            "mp3": ["-c:a", "libmp3lame", "-f", "mp3"]}


def encode(parts, target: Path, kind: str, kbps: int, rate: int, channels: int, on_samples) -> None:
    with tempfile.TemporaryFile() as log:
        ffmpeg = subprocess.Popen(
            [ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-y", "-f", "s16le", "-ar", str(rate),
             "-ac", str(channels), "-i", "pipe:0", "-map_metadata", "-1", "-b:a", f"{kbps}k",
             *ENCODERS[kind], str(target)],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log)
        try:
            for part in parts:
                ffmpeg.stdin.write(part.tobytes())
                on_samples(len(part))
            ffmpeg.stdin.close()
        except (BrokenPipeError, OSError):
            pass  # FFmpeg stopped; its message says why
        except BaseException:
            ffmpeg.kill()
            raise
        finally:
            ffmpeg.wait()
            if not ffmpeg.stdin.closed:
                try:
                    ffmpeg.stdin.close()
                except OSError:
                    pass
        log.seek(0)
        message = log.read().decode("utf-8", "replace").strip()
    if ffmpeg.returncode:
        if "No space left" in message:
            raise MediaError("Your disk is full. Free some space and try again.")
        raise MediaError(f"The {kind.upper()} file could not be made. FFmpeg says: {message[-300:] or 'nothing'}")


def shift_between(expected, found, at, reach=SAMPLE_RATE // 5, window=SAMPLE_RATE):
    """How far one second of sound from the timeline is moved in a finished file. Returns
    (seconds, likeness from 0 to 1), or None where it is too quiet to tell."""
    at = max(0, min(at, len(expected) - window))
    part = np.asarray(expected[at:at + window], dtype=np.float32)
    if len(part) < window // 4 or voice_level(part) < SILENT:
        return None
    first = at - reach
    area = np.asarray(found[max(first, 0):at + len(part) + reach], dtype=np.float32)
    area = np.pad(area, (max(-first, 0), max(0, len(part) + 2 * reach - len(area) - max(-first, 0))))
    likeness = np.correlate(area, part, "valid")
    power = np.concatenate([[0], np.cumsum(area.astype(np.float64) ** 2)])
    size = np.sqrt((power[len(part):] - power[:-len(part)]) * float((part.astype(np.float64) ** 2).sum()))
    likeness = likeness / np.maximum(size, 1)
    best = likeness.max()
    near = np.flatnonzero(likeness > best - .005) - reach  # a steady tone fits at many places
    return float(near[np.abs(near).argmin()]) / SAMPLE_RATE, float(best)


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
