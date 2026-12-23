"""Speech models: what exists, what this computer can run, and downloading."""
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

from .config import MODELS_DIR, ROOT

GB = 1024 ** 3
# Best first. size = download in bytes; ram = total computer memory advised, in GB.
CATALOG = [
    {"id": "hinglish", "label": "Hinglish specialist", "size": 3_730_000_000, "ram": 7,
     "needs": ["duolect-hinglish-turbo", "large-v3-turbo", "small"],
     "note": "Best for mixed Hindi and English. About twice as slow as Accurate."},
    {"id": "large-v3", "label": "Largest", "size": 3_090_000_000, "ram": 12,
     "note": "Worth trying on difficult recordings. Slowest without a graphics card."},
    {"id": "large-v3-turbo", "label": "Accurate", "size": 1_620_000_000, "ram": 7,
     "note": "Good for English, Hindi and Hinglish."},
    {"id": "small", "label": "Light", "size": 486_000_000, "ram": 0,
     "note": "For older computers. Expect many Hindi and Hinglish mistakes."},
]
BY_ID = {m["id"]: m for m in CATALOG}
# What is really downloaded: folder name -> (source, bytes). "tiny" and "small" also act as
# helpers that decide the language of each phrase.
FILES = {
    "duolect-hinglish-turbo": ("Hamzakhan27/duolect-hinglish-turbo-ct2", 1_623_000_000),
    "large-v3": ("large-v3", 3_090_000_000),
    "large-v3-turbo": ("large-v3-turbo", 1_620_000_000),
    "small": ("small", 486_000_000),
    "tiny": ("tiny", 78_000_000),
}


def parts(model_id: str) -> list[str]:
    return BY_ID[model_id].get("needs") or [model_id, "tiny"]


class DownloadError(Exception):
    pass


def path(model_id: str) -> Path:
    return MODELS_DIR / model_id


def is_downloaded(model_id: str) -> bool:
    return all((path(m) / ".complete").exists() for m in parts(model_id))


def gpu_available() -> bool:
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def memory_gb() -> float:
    return psutil.virtual_memory().total / GB


def recommended() -> str:
    return "hinglish" if memory_gb() >= BY_ID["hinglish"]["ram"] else "small"


def describe() -> dict:
    best = recommended()
    return {
        "models": [{**m, "downloaded": is_downloaded(m["id"]),
                    "recommended": m["id"] == best,
                    "fits": memory_gb() >= m["ram"]} for m in CATALOG],
        "computer": {"memory_gb": round(memory_gb(), 1), "cores": os.cpu_count(),
                     "gpu": gpu_available()},
    }


def _bytes_on_disk(folder: Path) -> int:
    total = 0
    for f in folder.rglob("*"):
        try:
            total += f.stat().st_size if f.is_file() else 0
        except OSError:  # renamed by the download while we were looking
            pass
    return total


def download(model_id: str, on_progress, cancelled: threading.Event) -> None:
    missing = [p for p in parts(model_id) if not (path(p) / ".complete").exists()]
    total, done = sum(FILES[p][1] for p in missing), 0
    for part in missing:
        if cancelled.is_set():
            return
        size = FILES[part][1]
        _download_one(part, lambda b: on_progress(min(0.99, (done + min(b, size)) / total)),
                      cancelled)
        done += size


def _download_one(part, on_bytes, cancelled) -> None:
    """Runs in a separate process so that it can be cancelled at any moment."""
    folder = path(part)
    folder.mkdir(parents=True, exist_ok=True)
    log = folder / "download.log"
    with open(log, "w", encoding="utf-8") as out:
        proc = subprocess.Popen(
            [sys.executable, "-m", "captioner.download_model", FILES[part][0],
             str(folder)],
            stdout=out, stderr=out, cwd=ROOT)
        try:
            while proc.poll() is None:
                if cancelled.is_set():
                    return
                on_bytes(_bytes_on_disk(folder))
                time.sleep(0.5)
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait()
    if proc.returncode:
        detail = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        raise DownloadError(
            "The speech model could not be downloaded. Check your internet connection "
            "and free disk space, then try again. Details: " + (detail[-1] if detail else "none"))
    (folder / ".complete").touch()
