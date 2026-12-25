"""One folder per imported file, and one background worker that transcribes.

data/<id>/
  source.*          your original file, never changed
  audio.wav         the sound everything is timed against: transcribed and played
  peaks.bin         outline for the waveform
  transcript.json   raw words and timings exactly as recognised, never changed
  script.json       your own text matched to the audio, if you added it
  english.json      English captions, if you made them
  job.json          name, status and settings
"""
import json
import logging
import queue
import re
import shutil
import threading
import time
import uuid

from . import align, engines, media, models, transcribe
from .config import DATA_DIR

BUSY = ("importing", "queued", "downloading", "loading", "transcribing", "matching")
log = logging.getLogger("captioner")


def _write_json(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)  # never leaves a half-written file


class Jobs:
    def __init__(self, create_engine=engines.create):
        self._create_engine = create_engine
        self._engine = self._engine_model = None
        self._queue = queue.Queue()
        self._cancel = {}
        self._lock = threading.RLock()
        self.items = {}
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self._restore()
        threading.Thread(target=self._work, daemon=True).start()

    # ---- storage
    def folder(self, job_id):
        return DATA_DIR / job_id

    def _restore(self):
        for path in DATA_DIR.glob("*/job.json"):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                continue
            if job["status"] == "importing":
                job.update(status="error", error="The app closed while reading this file. "
                                                 "Please import it again.")
            elif job["status"] in BUSY:
                has_transcript = (path.parent / "transcript.json").exists()
                job.update(status="done" if has_transcript else "ready",
                           error="The app closed before this finished. Start it again.")
            if job["duration"] is not None and (path.parent / "audio.pcm").exists():
                self._prepare(path.parent)  # imported with an earlier version
                (path.parent / "preview.mp3").unlink(missing_ok=True)
            self.items[job["id"]] = job

    def update(self, job, **changes):
        with self._lock:
            job.update(changes)
            if self.folder(job["id"]).exists():
                _write_json(self.folder(job["id"]) / "job.json", job)

    def read(self, job, name):
        path = self.folder(job["id"]) / f"{name}.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def transcript(self, job):
        """What to show: the user's own text when there is one."""
        return self.read(job, "script") or self.read(job, "transcript")

    def save_english(self, job, items):
        _write_json(self.folder(job["id"]) / "english.json", {"items": items})
        self.update(job, has_english=True)

    def forget(self, job, *names):
        for name in names:
            (self.folder(job["id"]) / f"{name}.json").unlink(missing_ok=True)
        self.update(job, **{f"has_{name}": False for name in names})

    # ---- importing
    def new(self, filename):
        name = re.split(r"[\\/]", filename)[-1][:200] or "audio"
        suffix = re.search(r"\.[A-Za-z0-9]{1,5}$", name)
        job = {"id": uuid.uuid4().hex, "name": name, "status": "importing", "size": 0,
               "duration": None, "progress": 0, "error": None, "warnings": [],
               "created": time.time(), "settings": None,
               "source": "source" + (suffix.group().lower() if suffix else "")}
        self.folder(job["id"]).mkdir(parents=True)
        self.items[job["id"]] = job
        self.update(job)
        return job

    @staticmethod
    def _prepare(folder):
        media.wrap_as_wav(folder / "audio.pcm", folder / "audio.wav")
        media.make_peaks(folder / "audio.wav", folder / "peaks.bin")
        (folder / "audio.pcm").unlink()

    def import_file(self, job):
        folder = self.folder(job["id"])
        try:
            duration = media.extract_audio(folder / job["source"], folder / "audio.pcm")
            self._prepare(folder)
            self.update(job, status="ready", duration=duration)
        except media.MediaError as e:
            self.update(job, status="error", error=str(e))
        except Exception as e:
            log.exception("import failed")
            self.update(job, status="error", error=f"This file could not be imported: {e}")

    def delete(self, job):
        self.cancel(job)
        self.items.pop(job["id"], None)
        shutil.rmtree(self.folder(job["id"]), ignore_errors=True)

    # ---- transcribing
    def start(self, job, settings):
        with self._lock:
            if job["status"] in BUSY:
                return False
            self._cancel[job["id"]] = threading.Event()
            self.update(job, status="queued", settings=settings, error=None, warnings=[],
                        progress=0)
        self._queue.put(job)
        return True

    def match_script(self, job, text):
        with self._lock:
            if job["status"] in BUSY:
                return False
            self._cancel[job["id"]] = threading.Event()
            self.update(job, status="queued", error=None, progress=0, script_text=text)
        self._queue.put(job)
        return True

    def cancel(self, job):
        event = self._cancel.get(job["id"])
        if event:
            event.set()

    def _work(self):
        while True:
            job = self._queue.get()
            cancelled = self._cancel[job["id"]]
            try:
                if not cancelled.is_set():
                    self._process(job, cancelled)
                if cancelled.is_set():
                    self._stopped(job)
            except (models.DownloadError, align.ScriptError) as e:
                self._stopped(job, str(e))
            except MemoryError:
                self._stopped(job, "This computer ran out of memory. Choose a lighter model.")
            except Exception as e:
                log.exception("transcription failed")
                message = str(e)
                if "memory" in message.lower():
                    message = "There was not enough memory. Choose a lighter model."
                self._stopped(job, f"Transcription stopped: {message}")

    def _stopped(self, job, error=None):
        """An earlier finished transcript is still there, so keep showing it."""
        finished = (self.folder(job["id"]) / "transcript.json").exists()
        job.pop("script_text", None)
        self.update(job, status="done" if finished else "ready", error=error, progress=0)

    def _match(self, job, cancelled):
        audio = media.open_audio(self.folder(job["id"]) / "audio.wav")
        transcript = self.read(job, "transcript")
        segments, notes = align.run(self._engine, audio, job["script_text"], transcript,
                                    lambda fraction: job.update(progress=fraction), cancelled)
        if cancelled.is_set():
            return
        job.pop("script_text")
        _write_json(self.folder(job["id"]) / "script.json", {**transcript, "segments": segments})
        self.forget(job, "english")  # its lines belonged to the old text
        self.update(job, status="done", progress=1, has_script=True, warnings=notes)

    def _process(self, job, cancelled):
        model_id = job["settings"]["model"]
        if not models.is_downloaded(model_id):
            self.update(job, status="downloading")
            models.download(model_id, lambda p: job.update(progress=p), cancelled)
            if cancelled.is_set():
                return
        if self._engine_model != model_id:
            self.update(job, status="loading", progress=0)
            self._engine = self._engine_model = None  # free memory first
            self._engine = self._create_engine(model_id)
            self._engine_model = model_id
        matching = "script_text" in job
        self.update(job, status="matching" if matching else "transcribing", progress=0,
                    started=time.time())
        if matching:
            return self._match(job, cancelled)
        audio = media.open_audio(self.folder(job["id"]) / "audio.wav")

        segments, pieces, warnings = transcribe.run(
            self._engine, audio, job["settings"]["language"], job["settings"]["vocabulary"],
            lambda fraction: job.update(progress=fraction), cancelled)
        if cancelled.is_set():
            return
        if not segments:
            warnings.append("No speech was found in this file.")
        _write_json(self.folder(job["id"]) / "transcript.json", {
            "engine": self._engine.name, "model": model_id,
            "language": job["settings"]["language"], "segments": segments, "pieces": pieces})
        self.forget(job, "script", "english")
        self.update(job, status="done", progress=1,
                    seconds_taken=round(time.time() - job["started"], 1),
                    warnings=self._engine.notices + warnings)
