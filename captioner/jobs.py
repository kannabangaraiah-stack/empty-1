"""One folder per imported file, and one background worker that transcribes.

data/<id>/
  source.*          your original file, never changed
  audio.wav         the whole recording, prepared for the model and the player, never changed
  edited-*.wav      the sound without the parts you cut, made again whenever cuts change
  peaks.bin         outline for the waveform
  transcript.json   raw words and timings exactly as recognised, never changed
  script.json       your own text matched to the audio, if you added it
  edits.json        the words and captions with your corrections, and the undo steps
  takes.json, takes/  new recordings of single lines, see takes.py
  export-*/         the newest finished files, see exports.py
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
from .config import DATA_DIR, SAMPLE_RATE
from .exports import Exports
from .takes import Takes

REPLACED = "This replaced the earlier text. Press Undo to bring it back."
BUSY = ("importing", "queued", "downloading", "loading", "transcribing", "matching")
log = logging.getLogger("captioner")


def _write_json(path, value):
    temporary = path.with_suffix(f".{uuid.uuid4().hex[:8]}.tmp")
    try:
        temporary.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        for wait in (.05, .1, .2, .4, .8, None):
            try:
                return temporary.replace(path)  # never leaves a half-written file
            except PermissionError:  # Windows: a virus scanner can hold a file for a moment
                if wait is None:
                    raise
                time.sleep(wait)
    finally:
        temporary.unlink(missing_ok=True)


class Jobs:
    def __init__(self, create_engine=engines.create):
        self._create_engine = create_engine
        self._engine = self._engine_model = None
        self._queue = queue.Queue()
        self._cancel = {}
        self._lock = threading.RLock()
        self.items = {}
        self.takes, self.exports = Takes(self), Exports(self)
        self._open = None  # (file id, project): the one being edited stays in memory
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self._restore()
        threading.Thread(target=self._work, daemon=True).start()

    # ---- storage
    def folder(self, job_id):
        return DATA_DIR / job_id

    def _restore(self):
        for left in [*DATA_DIR.glob("*.tmp"), *DATA_DIR.glob("*/*.tmp")]:
            left.unlink(missing_ok=True)  # the app was stopped while writing these
        for left in DATA_DIR.glob("*/making-*"):
            shutil.rmtree(left, ignore_errors=True)  # an export that was not finished
        for path in DATA_DIR.glob("*/job.json"):
            if (path.parent / "deleted").exists():
                shutil.rmtree(path.parent, ignore_errors=True)
                continue
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
                job["id"], job["status"], job["duration"], job["created"], job["name"], job["size"]
            except (ValueError, KeyError, TypeError):
                job = self._recovered(path.parent)
            job.pop("script_text", None)  # a new start must not match an old text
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

    @staticmethod
    def _recovered(folder):
        """The details of a file, made again from what is in its folder."""
        source = next(folder.glob("source*"), None)
        try:
            duration = len(media.open_audio(folder / "audio.wav")) / SAMPLE_RATE
        except (OSError, ValueError):
            duration = None
        done = (folder / "transcript.json").exists()
        return {"id": folder.name, "name": "Recovered file" + (source.suffix if source else ""),
                "status": "error" if duration is None else "done" if done else "ready",
                "size": source.stat().st_size if source else 0, "duration": duration, "progress": 0,
                "error": "This file is damaged. Please import it again." if duration is None else None,
                "warnings": ["The details of this file were damaged, so its name is gone. "
                             "The recording and your work were kept."],
                "created": folder.stat().st_mtime, "settings": None,
                "source": source.name if source else "source",
                **{f"has_{name}": (folder / f"{name}.json").exists()
                   for name in ("script", "english", "edits")}}

    def update(self, job, **changes):
        with self._lock:
            job.update(changes)
            if self.items.get(job["id"]) is job and self.folder(job["id"]).exists():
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
            doc = None
            for name in ("edits", "script", "transcript"):  # the newest version of the text first
                path = self.folder(job["id"]) / f"{name}.json"
                if doc is not None or not path.exists():
                    continue
                try:
                    doc = self.read(job, name)
                    if name != "edits":
                        doc = edit.from_transcript(doc, str(path.stat().st_mtime_ns))
                    doc["version"], doc["words"], doc["groups"], doc["undo"], doc["redo"]
                except (ValueError, KeyError, TypeError):
                    log.exception("damaged file")
                    doc = None
                    path.replace(path.with_name(f"{name}-damaged-{int(time.time())}.json"))
                    self.update(job, warnings=[
                        "Your saved edits were damaged, so the text before them is shown."
                        if name == "edits" else "A saved text was damaged and could not be opened."])
            if doc:
                doc["clips"] = doc.get("clips") or cuts.whole(job["duration"])
                self._open = (job["id"], doc)
                audio = self._audio(job, doc["clips"])
                if job.get("audio") != audio:  # the app stopped between two saves
                    self.update(job, audio=audio)
            return doc

    def change(self, job, version, op, options):
        """Apply one edit and save it. Returns (before, after)."""
        with self._lock:
            if job["status"] in BUSY:
                raise edit.EditError("Please wait until this file is finished.")
            doc = self.project(job)
            if doc is None or doc["version"] != version:
                return doc, None
            if op["type"] == "take":
                op = self.takes.operation(job, op)
            new = edit.apply(doc, op, options, job["duration"])
            if new is not doc:
                audio = self._audio(job, new["clips"])
                try:
                    if audio and new["clips"] != doc["clips"]:
                        self._render(job, audio["v"], new["clips"])
                    self._save_project(job, new)
                except OSError:
                    log.exception("saving failed")
                    raise edit.EditError("This change could not be saved, so nothing was changed. "
                                         "Your disk may be full.")
                if job.get("audio") != audio:  # last: it can always be worked out from the project
                    self.update(job, audio=audio)
                if op["type"] == "take":
                    self.takes.update(job, self.takes.find(job, op["take"]), accepted=True, rejected=False)
                if new is not doc and REPLACED in job["warnings"]:  # Undo now means something else
                    self.update(job, warnings=[w for w in job["warnings"] if w != REPLACED])
            return doc, new

    # ---- edited sound
    @staticmethod
    def _audio(job, clips):
        """What job["audio"] should be: None as long as nothing is cut."""
        if clips == cuts.whole(job["duration"]):
            return None
        return {"v": hashlib.sha1(json.dumps(clips).encode()).hexdigest()[:12],
                 "length": cuts.length(clips), "clips": cuts.seconds(clips)}

    def _render(self, job, version, clips):
        folder = self.folder(job["id"])
        path = folder / f"edited-{version}.wav"
        if not path.exists():
            media.render(folder / "audio.wav", clips, path, folder / "takes")
        if not path.with_suffix(".bin").exists():
            media.make_peaks(path, path.with_suffix(".bin"))
        for old in sorted(folder.glob("edited-*.wav"), key=lambda p: p.stat().st_mtime)[:-2]:
            if old != path:  # the last ones stay, for a quick undo
                try:
                    old.unlink()
                    old.with_suffix(".bin").unlink(missing_ok=True)
                except OSError:
                    pass  # still open in the browser; next time
        return path

    def sound(self, job, original=False, version=None):
        """The file to play: the edited sound when there are cuts. With a version: exactly that
        one or nothing, because the browser remembers what it got for an address."""
        with self._lock:
            if version == "whole":
                original = True
            elif version and not original and version != (job.get("audio") or {}).get("v"):
                known = re.fullmatch(r"[0-9a-f]{12}", version)
                return self.folder(job["id"]) / f"edited-{version if known else 'none'}.wav"
            project = self.project(job) if job.get("has_edits") and not original else None
            if not project or not job.get("audio"):
                return self.folder(job["id"]) / "audio.wav"
            return self._render(job, job["audio"]["v"], project["clips"])

    def _save_project(self, job, doc):
        _write_json(self.folder(job["id"]) / "edits.json", doc)
        self._open = (job["id"], doc)
        if not job.get("has_edits"):
            self.update(job, has_edits=True)

    def _new_text(self, job, old, name, label):
        """The text changed as a whole. old: the project from before, which Undo brings back.
        Returns a note about that."""
        with self._lock:
            self._open = None
            if old is None:
                return []
            text = self.read(job, name)
            if name == "transcript":  # made from the whole recording
                text = cuts.cut_transcript(text, old["clips"], cuts.whole(job["duration"])[0][1],
                                           self.takes.texts(job))
            self._save_project(job, edit.replace_all(old, text, label))
            return [REPLACED]

    def drop_script(self, job):
        with self._lock:
            if job["status"] in BUSY:
                return False
            old = self.project(job)
            notes = self._new_text(job, old, "transcript", "Go back to the recognised text")
            self.forget(job, "script")
            self.update(job, warnings=notes)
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
        try:  # Windows keeps files that are still open; those go at the next start
            (self.folder(job["id"]) / "deleted").touch()
        except OSError:
            pass
        shutil.rmtree(self.folder(job["id"]), ignore_errors=True)

    # ---- transcribing
    def start(self, job, settings):
        with self._lock:
            if job["status"] in BUSY:
                return False
            self._cancel[job["id"]] = cancelled = threading.Event()
            job.pop("script_text", None)
            self.update(job, status="queued", settings=settings, error=None, warnings=[],
                        progress=0)
        self._queue.put((job, cancelled, None))
        return True

    def later(self, job, take):
        """Recognise a new recording as soon as the worker is free."""
        self._queue.put((job, None, take))

    def match_script(self, job, text):
        with self._lock:
            if job["status"] in BUSY:
                return False
            self._cancel[job["id"]] = cancelled = threading.Event()
            self.update(job, status="queued", error=None, progress=0, script_text=text)
        self._queue.put((job, cancelled, None))
        return True

    def cancel(self, job):
        with self._lock:
            event = self._cancel.get(job["id"])
            if event:
                event.set()
                if job["status"] == "queued":  # nothing to wait for
                    self._stopped(job)

    def _work(self):
        while True:
            job, cancelled, take = self._queue.get()
            if take:
                self._read_take(job, take)
                continue
            with self._lock:
                if cancelled.is_set():
                    continue  # cancelled while waiting
                self.update(job, status="loading")
            try:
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

    def _read_take(self, job, take):
        if self.items.get(job["id"]) is not job or take["status"] != "waiting":
            return
        try:
            self.takes.recognise(job, take)
        except Exception as e:
            log.exception("reading a take failed")
            try:
                self.takes.update(job, take, status="unread",
                                  error=f"The words could not be recognised: {e}. Type what you said.")
            except OSError:  # the file was deleted meanwhile, or the disk is full
                take["status"] = "unread"

    def engine_for(self, job):
        """The model that made this file's text, else any that is here. Never downloads."""
        made_by = (self.read(job, "transcript") or {}).get("model")
        here = [m for m in (made_by, *models.BY_ID) if m in models.BY_ID and models.is_downloaded(m)]
        return self._load(here[0]) if here else None

    def _load(self, model_id):
        if self._engine_model != model_id:
            self._engine = self._engine_model = None  # free memory first
            self._engine = self._create_engine(model_id)
            self._engine_model = model_id
        return self._engine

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
            transcript = cuts.cut_transcript(transcript, clips, whole[0][1], self.takes.texts(job))
        segments, notes = align.run(self._engine, audio, job["script_text"], transcript,
                                    lambda fraction: job.update(progress=fraction), cancelled)
        if cancelled.is_set():
            return
        job.pop("script_text")
        old = self.project(job)
        self.write(job, "script", {**transcript, "segments": segments})
        notes = self._new_text(job, old, "script", "Match your text to the audio") + notes
        self.update(job, status="done", progress=1, has_script=True, warnings=notes)

    def _process(self, job, cancelled):
        matching = "script_text" in job
        model_id = job["settings"]["model"] if job["settings"] else None
        if matching:  # with the model that made the text, never with a surprise download
            made_by = self.read(job, "transcript").get("model")
            if model_id is None or (made_by in models.BY_ID and models.is_downloaded(made_by)):
                model_id = made_by
        if not models.is_downloaded(model_id):
            self.update(job, status="downloading")
            models.download(model_id, lambda p: job.update(progress=p), cancelled)
            if cancelled.is_set():
                return
        if self._engine_model != model_id:
            self.update(job, status="loading", progress=0)
            self._load(model_id)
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
        old = self.project(job)
        self.write(job, "transcript", {
            "engine": self._engine.name, "model": model_id,
            "language": job["settings"]["language"], "segments": segments, "pieces": pieces})
        warnings = self._new_text(job, old, "transcript", "Transcribe again") + warnings
        self.forget(job, "script")
        self.update(job, status="done", progress=1,
                    seconds_taken=round(time.time() - job["started"], 1),
                    warnings=self._engine.notices + warnings)
