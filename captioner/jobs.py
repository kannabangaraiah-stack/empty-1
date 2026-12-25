"""One folder per imported file, and one background worker that transcribes.

data/<id>/
  source.*          your original file, never changed
  audio.wav         the whole recording, prepared for the model and the player, never changed
  edited-*.wav      the sound without the parts you cut, made again whenever cuts change
  peaks.bin         outline for the waveform
  transcript.json   raw words and timings exactly as recognised, never changed
  script.json       your own text matched to the audio, if you added it
  edits.json        the words and captions with your corrections, and the undo steps
  english.json      English captions, if you made them
  job.json          name, status and settings
"""
import hashlib
import json
import logging
import queue
import re
import shutil
import threading
import time
import uuid

from . import align, cuts, edit, engines, media, models, transcribe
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
        self._open = None  # (file id, project): the one being edited stays in memory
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

    def write(self, job, name, value):
        _write_json(self.folder(job["id"]) / f"{name}.json", value)

    def project(self, job):
        """The words and captions to show, with any edits. None before transcription."""
        with self._lock:
            if self._open and self._open[0] == job["id"]:
                return self._open[1]
            doc = self.read(job, "edits")
            for name in ("script", "transcript"):  # the user's own text when there is one
                path = self.folder(job["id"]) / f"{name}.json"
                if doc is None and path.exists():
                    doc = edit.from_transcript(self.read(job, name), str(path.stat().st_mtime_ns))
            if doc:
                doc["clips"] = doc.get("clips") or cuts.whole(job["duration"])
                self._open = (job["id"], doc)
            return doc

    def change(self, job, version, op, options):
        """Apply one edit and save it. Returns (before, after)."""
        with self._lock:
            if job["status"] in BUSY:
                raise edit.EditError("Please wait until this file is finished.")
            doc = self.project(job)
            if doc is None or doc["version"] != version:
                return doc, None
            new = edit.apply(doc, op, options, job["duration"])
            if new is not doc:
                if new["clips"] != doc["clips"]:
                    self._make_sound(job, new["clips"])
                self._save_project(job, new)
            return doc, new

    # ---- edited sound
    def _make_sound(self, job, clips):
        """Sets job["audio"], which is None as long as nothing is cut."""
        if clips == cuts.whole(job["duration"]):
            return self.update(job, audio=None)
        audio = {"v": hashlib.sha1(json.dumps(clips).encode()).hexdigest()[:12],
                 "length": cuts.length(clips), "clips": cuts.seconds(clips)}
        try:
            self._render(job, audio["v"], clips)
        except OSError:
            raise edit.EditError("The edited audio could not be saved, so nothing was changed. "
                                 "Your disk may be full.")
        self.update(job, audio=audio)

    def _render(self, job, version, clips):
        folder = self.folder(job["id"])
        path = folder / f"edited-{version}.wav"
        if not path.exists():
            media.render(folder / "audio.wav", clips, path)
            media.make_peaks(path, path.with_suffix(".bin"))
        for old in sorted(folder.glob("edited-*.wav"), key=lambda p: p.stat().st_mtime)[:-2]:
            if old != path:  # the last ones stay, for a quick undo
                try:
                    old.unlink()
                    old.with_suffix(".bin").unlink(missing_ok=True)
                except OSError:
                    pass  # still open in the browser; next time
        return path

    def sound(self, job, original=False):
        """The file to play: the edited sound when there are cuts."""
        if original or not job.get("audio"):
            return self.folder(job["id"]) / "audio.wav"
        with self._lock:
            return self._render(job, job["audio"]["v"], self.project(job)["clips"])

    def _save_project(self, job, doc):
        _write_json(self.folder(job["id"]) / "edits.json", doc)
        self._open = (job["id"], doc)
        if not job.get("has_edits"):
            self.update(job, has_edits=True)

    def _new_text(self, job, name, label):
        """The text changed as a whole. Returns a note if edits were replaced."""
        with self._lock:
            old = self.read(job, "edits")
            self._open = None
            if old is None:
                return []
            text = self.read(job, name)
            if old.get("clips") and name == "transcript":  # made from the whole recording
                text = cuts.cut_transcript(text, old["clips"], cuts.whole(job["duration"])[0][1])
            self._save_project(job, edit.replace_all(old, text, label))
            return ["Your earlier edits were replaced. Press Undo to bring them back."]

    def drop_script(self, job):
        with self._lock:
            if job["status"] in BUSY:
                return False
            self.forget(job, "script", "english", "english_source")
            self.update(job, warnings=self._new_text(job, "transcript", "Go back to the recognised text"))
            return True

    def save_english(self, job, items, source, clips):
        self.write(job, "english", {"items": items, "source": source, "clips": clips})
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
        audio = media.open_audio(self.sound(job))
        transcript, clips = self.read(job, "transcript"), self.project(job)["clips"]
        whole = cuts.whole(job["duration"])
        if clips != whole:
            transcript = cuts.cut_transcript(transcript, clips, whole[0][1])
        segments, notes = align.run(self._engine, audio, job["script_text"], transcript,
                                    lambda fraction: job.update(progress=fraction), cancelled)
        if cancelled.is_set():
            return
        job.pop("script_text")
        _write_json(self.folder(job["id"]) / "script.json", {**transcript, "segments": segments})
        self.forget(job, "english", "english_source")  # its lines belonged to the old text
        notes = self._new_text(job, "script", "Match your text to the audio") + notes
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
        self.forget(job, "script", "english", "english_source")
        warnings = self._new_text(job, "transcript", "Transcribe again") + warnings
        self.update(job, status="done", progress=1,
                    seconds_taken=round(time.time() - job["started"], 1),
                    warnings=self._engine.notices + warnings)
