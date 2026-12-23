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
    {"id": "large-v3", "label": "Largest", "size": 3_090_000_000, "ram": 12,
     "note": "Worth trying on difficult recordings. Slowest without a graphics card."},
    {"id": "large-v3-turbo", "label": "Accurate", "size": 1_620_000_000, "ram": 7,
     "note": "Good for English, Hindi and Hinglish."},
    {"id": "small", "label": "Light", "size": 486_000_000, "ram": 0,
     "note": "For older computers. Expect many Hindi and Hinglish mistakes."},
]
BY_ID = {m["id"]: m for m in CATALOG}
# Small helper that decides the language of each phrase. Comes with every model.
SPOTTER = {"id": "tiny", "size": 78_000_000}


class DownloadError(Exception):
    pass


def path(model_id: str) -> Path:
    return MODELS_DIR / model_id


def is_downloaded(model_id: str) -> bool:
    return all((path(m) / ".complete").exists() for m in (model_id, SPOTTER["id"]))


def gpu_available() -> bool:
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def memory_gb() -> float:
    return psutil.virtual_memory().total / GB


def recommended() -> str:
    """Most accurate model that suits this computer. Without a graphics card that is
    turbo: on our Hindi test it made as many errors as large-v3 in half the time."""
    for m in CATALOG:
        if memory_gb() >= m["ram"] and (m["id"] != "large-v3" or gpu_available()):
            return m["id"]
    return CATALOG[-1]["id"]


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
    for m in (SPOTTER, BY_ID[model_id]):
        if not (path(m["id"]) / ".complete").exists() and not cancelled.is_set():
            _download_one(m, on_progress, cancelled)


def _download_one(model, on_progress, cancelled) -> None:
    """Runs in a separate process so that it can be cancelled at any moment."""
    model_id, folder = model["id"], path(model["id"])
    folder.mkdir(parents=True, exist_ok=True)
    log = folder / "download.log"
    with open(log, "w", encoding="utf-8") as out:
        proc = subprocess.Popen(
            [sys.executable, "-m", "captioner.download_model", model_id, str(folder)],
            stdout=out, stderr=out, cwd=ROOT)
        try:
            while proc.poll() is None:
                if cancelled.is_set():
                    return
                on_progress(min(0.99, _bytes_on_disk(folder) / model["size"]))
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
