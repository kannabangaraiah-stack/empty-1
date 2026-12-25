"""New recordings of single lines.

data/<id>/takes/<take>.source   exactly what the browser recorded, never changed
data/<id>/takes/<take>.wav      the same sound, prepared like audio.wav
data/<id>/takes.json            the list: words, language and what was decided about each

Every recording is kept, also a rejected one, until the file itself is deleted. A take becomes
part of the sound only through the edit list, so Undo can always bring back what was there.
"""
import difflib
import logging
import threading
import time
import uuid

import numpy as np

from . import align, cuts, edit, media, models, transcribe
from .config import SAMPLE_RATE
from .engines.base import RawSegment, RawWord

log = logging.getLogger("captioner")
LONGEST = 120  # seconds
WORKING = ("waiting", "reading")
AROUND = 8     # seconds of speech on each side that the volume is compared with
FADES = (5, 100)


class Takes:
    def __init__(self, jobs):
        self.jobs, self._lists = jobs, {}

    def folder(self, job):
        return self.jobs.folder(job["id"]) / "takes"

    def all(self, job):
        with self.jobs._lock:
            if job["id"] not in self._lists:
                try:
                    found = self.jobs.read(job, "takes") or []
                except ValueError:
                    log.exception("damaged list of takes")
                    found = []
                for t in found:
                    if t["status"] in WORKING:
                        t.update(status="unread", error="The app closed before the words were recognised.")
                self._lists[job["id"]] = found
            return self._lists[job["id"]]

    def find(self, job, take_id):
        return next((t for t in self.all(job) if t["id"] == take_id), None)

    def update(self, job, take, **changes):
        with self.jobs._lock:
            take.update(changes)
            if self.jobs.items.get(job["id"]) is job:
                self.jobs.write(job, "takes", self.all(job))

    def texts(self, job):
        return {t["id"]: t for t in self.all(job)}

    def show(self, job, options):
        """For the page. What was accepted is read from the project, so Undo counts too."""
        _, mode, english = options
        project = self.jobs.project(job)
        used = cuts.used_takes(project["clips"]) if project else set()
        out = []
        for n, t in enumerate(self.all(job), 1):
            state = "used" if t["id"] in used else "rejected" if t.get("rejected") else \
                "undone" if t.get("accepted") else "open"
            words = [w for s in t["segments"] for w in s["words"]]
            shown = [edit.shown({"text": w["text"]}, mode, english)[0] for w in words]
            limit = [edit.UNSURE_BELOW.get(s["language"], edit.UNSURE_BELOW_OTHERS)
                     for s in t["segments"] for _ in s["words"]]
            unsure = [text for w, text, least in zip(words, shown, limit)
                      if w["timing"] != "word" or (w["confidence"] or 0) < least]
            out.append({**{k: v for k, v in t.items() if k not in ("segments", "pieces", "typed")},
                        "number": n, "state": state, "text": " ".join(shown), "unsure": unsure,
                        "languages": sorted({s["language"] for s in t["segments"]})})
        return out

    # ---- recording
    def add(self, job, source, language, replaces):
        """source: the file the browser recorded, already in the takes folder."""
        name = source.stem
        pcm = source.with_suffix(".pcm")
        try:
            media.extract_audio(source, pcm)
            media.wrap_as_wav(pcm, source.with_suffix(".wav"))
        finally:
            pcm.unlink(missing_ok=True)
        facts = media.examine(media.open_audio(source.with_suffix(".wav")))
        if facts["duration"] > LONGEST + 5:
            raise media.MediaError("This recording is longer than two minutes. Record one line at a time.")
        take = {"id": name, "created": time.time(), "replaces": replaces, "language": language, "error": None,
                "status": "waiting", "segments": [], "pieces": [], **facts}
        if facts["silent"]:
            take.update(status="unread", error="No voice was heard in this recording. Check that the right "
                                               "microphone is chosen and not muted, then try again.")
        with self.jobs._lock:
            self.all(job).append(take)
            self.update(job, take)
        if not facts["silent"]:
            self.jobs.later(job, take)
        return take

    def new_file(self, job):
        self.folder(job).mkdir(exist_ok=True)
        return self.folder(job) / f"{uuid.uuid4().hex[:12]}.source"

    def correct(self, job, take, text, options):
        """The user's own words for this take. Words left as they were keep their own spelling,
        so correcting one word in Roman letters does not lose the Hindi of the others."""
        typed = align.clean(text)
        if not typed:
            raise edit.EditError("Type the words you said.")
        _, mode, english = options
        old = [w["text"] for s in take["segments"] for w in s["words"]]
        shown = [edit.shown({"text": w}, mode, english)[0] for w in old]
        for a, b, size in difflib.SequenceMatcher(None, shown, typed, False).get_matching_blocks():
            typed[b:b + size] = old[a:a + size]
        self.update(job, take, typed=typed, status="waiting", error=None)
        self.jobs.later(job, take)

    # ---- recognising, on the background worker
    def recognise(self, job, take):
        audio = media.open_audio(self.folder(job) / f"{take['id']}.wav")
        typed = take.get("typed")
        self.update(job, take, status="reading")
        engine, note = None, None
        try:
            engine = self.jobs.engine_for(job)
        except Exception as e:
            log.exception("no speech model")
            note = f"The speech model could not be opened: {e}"
        if engine is None:
            note = note or "The speech model is not on this computer any more."
            if not typed:
                return self.update(job, take, status="unread", error=note + " Type the words you said.")
            segments, pieces = guess(typed, take, "hi"), []
        elif typed:
            segments, pieces = self._place(engine, audio, take, typed), take["pieces"]
        else:
            hint = (job.get("settings") or {}).get("vocabulary") or None
            segments, pieces, warnings = transcribe.run(engine, audio, take["language"], hint,
                                                        lambda f: None, threading.Event())
            note = " ".join(warnings) or None
            if not segments:
                return self.update(job, take, status="unread", segments=[], pieces=[],
                                   error="No words were recognised in this recording. Type what you said.")
        if typed:  # so that nothing later claims the model heard these
            heard = {w["text"] for s in take["segments"] for w in s["words"] if not w.get("typed")}
            for w in (w for s in segments for w in s["words"] if w["text"] not in heard):
                w["typed"] = True
        take.pop("typed", None)
        self.update(job, take, status="ready", segments=segments, pieces=pieces, error=note)

    @staticmethod
    def _place(engine, audio, take, typed):
        """Finds the moment of each typed word. A guess is marked as one."""
        start, end = take["from"], take["to"]
        hindi = any(p[2] == "hi" for p in take["pieces"]) or not take["pieces"]
        language = "hi" if hindi else take["pieces"][0][2]
        if end - start <= engine.max_seconds(language):
            sound = media.to_float(audio[int(start * SAMPLE_RATE):int(end * SAMPLE_RATE)])
            try:
                words = engine.align(sound, language, typed)
                words = [RawWord(" " + w.text, w.start, w.end, w.confidence) for w in words]
                segment = transcribe.build_segment(RawSegment(" ".join(typed), 0, end - start, words), start,
                                                   language, take["duration"])
                if all(w["start"] is not None for w in segment["words"]):
                    return [segment]
            except Exception:
                log.exception("typed words could not be placed")
        return guess(typed, take, language)

    # ---- into the sound
    def operation(self, job, op, listening=False):
        """Fills in what the edit needs to know about the take."""
        take = self.find(job, op["take"])
        if take is None:
            raise edit.EditError("This recording is no longer there.")
        if take["status"] in WORKING and not listening:
            raise edit.EditError("Please wait until the words of this recording are recognised.")
        start, end = (take["from"] if op["use_start"] is None else op["use_start"],
                      take["to"] if op["use_end"] is None else op["use_end"])
        gain = 1.0
        if op["match"]:
            audio = media.open_audio(self.folder(job) / f"{take['id']}.wav")
            gain = media.matching_gain(audio[int(start * SAMPLE_RATE):int(end * SAMPLE_RATE)],
                                       self._around(job, op["start"] or 0, op["end"] or 0))
        return {**op, "use_start": start, "use_end": end, "segments": take["segments"],
                "duration": take["duration"], "gain": gain}

    def _around(self, job, start, end):
        audio = media.open_audio(self.jobs.sound(job))
        a, b, far = int(start * SAMPLE_RATE), int(end * SAMPLE_RATE), AROUND * SAMPLE_RATE
        near = np.concatenate([audio[max(0, a - far):a], audio[b:b + far]])
        return near if media.voice_level(near) else audio

    def preview(self, job, op):
        """A few seconds before, the take in its place, and a few seconds after."""
        with self.jobs._lock:
            project = self.jobs.project(job)
            op = self.operation(job, op, listening=True)
            a, b = max(0, round(op["start"], 3)), round(op["end"], 3)
            lasts = op["use_end"] - op["use_start"]
            if not 0 <= a < b <= cuts.length(project["clips"]) + .002 or lasts < .1 \
                    or op["use_start"] < 0 or op["use_end"] > op["duration"] + .001:
                raise edit.EditError("This part cannot be played. Check the times.")
            clips = cuts.replace(project["clips"], a, b, [
                round(op["use_start"] * SAMPLE_RATE), round(op["use_end"] * SAMPLE_RATE),
                {"take": op["take"], "gain": op["gain"], "fade": op["fade"]}])
            last, total = a + lasts + 3, cuts.length(clips)
            clips = cuts.remove(clips, last, total) if last < total else clips
            clips = cuts.remove(clips, 0, a - 3) if a > 3 else clips
            target = self.folder(job) / f"preview-{uuid.uuid4().hex[:8]}.wav"
            try:
                media.render(self.jobs.folder(job["id"]) / "audio.wav", clips, target, self.folder(job))
                return target.read_bytes()
            finally:
                target.unlink(missing_ok=True)


def guess(typed, take, language):
    """Times spread over the voice by length of the word, and marked as a guess."""
    sizes, at, words = [len(w) + 1 for w in typed], take["from"] + .1, []
    room = max(take["to"] - .1 - at, .05 * len(typed))
    for text, size in zip(typed, sizes):
        until = at + room * size / sum(sizes)
        words.append({"text": text, "start": round(at, 3), "end": round(min(until, take["duration"]), 3),
                      "confidence": None, "timing": "estimate"})
        at = min(until, take["duration"])
    return [{"text": " ".join(typed), "start": words[0]["start"], "end": words[-1]["end"],
             "language": language, "words": words}]
