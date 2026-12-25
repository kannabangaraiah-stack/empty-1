"""The finished files: audio, captions, and word data for other programs.

Everything in one export is made from one moment of the project (its words, captions and edit
list), so the files always belong together, also if you go on editing meanwhile. The audio is
made again from your original file in full quality, with the same edit list. Then the finished
files are read back and compared with the timeline.

data/<id>/export-<export>/   the newest export, with result.json
"""
import gc
import json
import logging
import re
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone

from . import captions, cuts, edit, media
from .config import SAMPLE_RATE

log = logging.getLogger("captioner")
FORMAT = "audio-to-srt-project"
FORMAT_VERSION = 1
SAME = .02          # seconds: sound in a finished file may be moved by at most this much
LENGTH_SLACK = .1   # seconds: compressed files can end a little later than the timeline
ALIKE = .6          # likeness of the sound; compression alone stays far above this
PLACES = 40         # joins that are listened to, spread over the recording


class Stopped(Exception):
    pass


class Exports:
    def __init__(self, jobs):
        self.jobs, self._running = jobs, {}

    def show(self, job):
        """What the page needs: the export that is being made, else the newest finished one."""
        running = self._running.get(job["id"])
        if running and running["status"] in ("making", "error"):
            return {k: v for k, v in running.items() if k != "stop"}
        folder = self._newest(job)
        if not folder:
            return {"status": "none"}
        result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
        project = self.jobs.project(job)
        return {"status": "done", **result, "current": bool(project) and project["version"] == result["revision"]}

    def _newest(self, job):
        found = [p for p in self.jobs.folder(job["id"]).glob("export-*") if (p / "result.json").exists()]
        return max(found, key=lambda p: (p / "result.json").stat().st_mtime, default=None)

    def file(self, job, export_id, kind):
        if not re.fullmatch(r"[0-9a-f]{12}", export_id):
            return None
        folder = self.jobs.folder(job["id"]) / f"export-{export_id}"
        try:
            files = json.loads((folder / "result.json").read_text(encoding="utf-8"))["files"]
        except (OSError, ValueError):
            return None
        name = next((f["name"] for f in files if f["kind"] == kind), None)
        return (folder / f"file.{kind}", name) if name else None

    def cancel(self, job):
        if job["id"] in self._running:
            self._running[job["id"]]["stop"].set()

    def start(self, job, snapshot, wanted):
        """snapshot: see server. Returns False when one is already being made."""
        with self.jobs._lock:
            now = self._running.get(job["id"])
            if now and now["status"] == "making":
                return False
            state = self._running[job["id"]] = {"status": "making", "stage": "Starting", "progress": 0,
                                                "stop": threading.Event()}
        threading.Thread(target=self._make, args=(job, snapshot, wanted, state), daemon=True).start()
        return True

    # ---- making
    def _make(self, job, snapshot, wanted, state):
        root, name = self.jobs.folder(job["id"]), uuid.uuid4().hex[:12]
        work = root / f"making-{name}"
        try:
            work.mkdir()
            result = self._files(job, snapshot, wanted, state, work, name)
            gc.collect()  # Windows cannot remove or rename what is still open
            for left in work.glob("*.pcm"):
                left.unlink()
            (work / "result.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
            _rename(work, root / f"export-{name}")
            for old in root.glob("export-*"):
                if old.name != f"export-{name}":
                    shutil.rmtree(old, ignore_errors=True)
            state["status"] = "done"
        except Stopped:
            state.update(status="none")
        except Exception as e:
            log.exception("export failed")
            full = isinstance(e, OSError) and e.errno == 28
            state.update(status="error", error="Your disk is full. Free some space and try again." if full
                         else str(e) if isinstance(e, media.MediaError) else f"The export did not work: {e}")
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _files(self, job, snap, wanted, state, work, name):
        clips, length = snap["clips"], cuts.length(snap["clips"])
        base = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", job["name"]) + "-final"
        srt = "srt" if snap["speech"] == "spoken" else "english.srt"
        files, notes = [{"kind": "srt", "name": f"{base}.{srt}"}], []
        (work / "file.srt").write_bytes(captions.to_srt(snap["captions"]).encode("utf-8"))

        def step(stage, progress):
            if state["stop"].is_set() or self.jobs.items.get(job["id"]) is not job:
                raise Stopped
            state.update(stage=stage, progress=progress)

        checks = check_captions((work / "file.srt").read_text(encoding="utf-8"), snap, length)
        audio, kinds = [], [k for k in ("m4a", "mp3") if k in wanted["audio"]]
        if kinds:
            step("Reading your original recording", .02)
            load, scale, channels = self._sounds(job, clips, work, notes)
            total = max(1, sum(c[1] - c[0] for c in clips) * scale)
            for n, kind in enumerate(kinds):
                share, done = .8 / len(kinds), [0]

                def on_samples(count):
                    done[0] += count
                    step(f"Making the {kind.upper()} file", .1 + share * (n + done[0] / total))
                media.encode(media.mix(clips, load, scale, channels), work / f"file.{kind}", kind, wanted["kbps"],
                             SAMPLE_RATE * scale, channels, on_samples)
                step(f"Checking the {kind.upper()} file", .1 + share * (n + 1))
                facts = self._listen(snap, work / f"file.{kind}", work / "check.pcm", kind.upper(), length)
                audio.append({"kind": kind, "length": facts["length"]})
                checks += facts["checks"]
                files.insert(n, {"kind": kind, "name": f"{base}.{kind}", "kbps": wanted["kbps"],
                                 "channels": channels, "rate": SAMPLE_RATE * scale})
        made = {"id": name, "made": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "revision": snap["revision"]}
        if wanted["json"]:
            data = word_data(job, snap, made, [f["name"] for f in files])
            (work / "file.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            files.append({"kind": "json", "name": f"{base}.words.json"})
            checks.append(check_data(work / "file.json", snap))
        for f in files:
            f["size"] = (work / f"file.{f['kind']}").stat().st_size
        ends = max((c["end"] for c in snap["captions"]), default=0)
        return {**made, "view": snap["view"], "files": files, "checks": checks, "notes": notes + snap["notes"],
                "length": round(length, 3), "audio": audio, "last_caption": round(ends, 3),
                "captions": len(snap["captions"])}

    def _sounds(self, job, clips, work, notes):
        """(load, scale, channels) for media.mix"""
        folder = self.jobs.folder(job["id"])
        source = folder / job["source"]
        if not source.exists():
            notes.append("Your original file is not in the app's folder, so the audio was made from the copy "
                         "used for recognising speech. It sounds duller.")
            return (lambda take: media.open_audio(folder / "takes" / f"{take}.wav" if take
                                                  else folder / "audio.wav")), 1, 1
        channels = media.channels_of(source)
        sounds = {None: media.decode_full(source, work / "original.pcm", channels)}
        for take in cuts.used_takes(clips):
            sounds[take] = media.decode_full(folder / "takes" / f"{take}.source", work / f"{take}.pcm", 1)
        return sounds.__getitem__, media.FULL_RATE // SAMPLE_RATE, channels

    # ---- checking the finished audio
    @staticmethod
    def _listen(snap, path, pcm, name, length):
        """Reads the finished file back and finds the timeline's sound in it."""
        media.extract_audio(path, pcm)
        found, expected = media.np.memmap(pcm, dtype="<i2", mode="r"), snap["sound"]
        lasts = len(found) / SAMPLE_RATE
        checks = [check(f"{name}: length", abs(lasts - length) <= LENGTH_SLACK,
                        f"The file lasts {lasts:.3f} s and the edited timeline {length:.3f} s.")]
        ends = max((c["end"] for c in snap["captions"]), default=0)
        checks.append(check(f"{name}: last caption", ends <= lasts + .002,
                            f"The last caption ends at {ends:.3f} s, before the sound does." if ends <= lasts + .002
                            else f"The last caption ends at {ends:.3f} s, after the sound."))
        second, third = SAMPLE_RATE, len(expected) // 3
        spots = {"beginning": _loudest(expected, 0, min(third, 30 * second)),
                 "middle": _loudest(expected, max(third, len(expected) // 2 - 15 * second),
                                    min(2 * third, len(expected) // 2 + 15 * second)),
                 "end": _loudest(expected, max(2 * third, len(expected) - 30 * second), len(expected))}
        checks.append(_compare(f"{name}: in step with the captions", expected, found, spots.values(),
                               "at the beginning, middle and end"))
        joins, taken, at = [], [], 0
        for n, clip in enumerate(snap["clips"]):
            lasts_here = clip[1] - clip[0]
            if cuts.source(clip):
                taken.append(at + max(0, lasts_here - second) // 2)
            elif n:
                joins.append(at)  # the first second after a place where something changed
            at += lasts_here
        if len(snap["clips"]) == 1 and not taken and snap["clips"][0][0]:
            joins.append(0)
        for title, places in (("deleted parts", joins), ("re-recorded parts", taken)):
            if places:
                some = places[::max(1, -(-len(places) // PLACES))]
                checks.append(_compare(f"{name}: {title}", expected, found, some,
                                       f"after {len(some)} of {len(places)} joins" if places is joins
                                       else f"in {len(some)} of {len(places)} new recordings"))
        del found
        return {"length": round(lasts, 3), "checks": checks}


def _rename(work, target):
    for wait in (.1, .2, .4, .8, 1.6, None):
        try:
            return work.rename(target)
        except PermissionError:  # Windows: a virus scanner can hold a new file for a moment
            if wait is None:
                raise
            time.sleep(wait)


def check(name, passed, text):
    return {"name": name, "ok": bool(passed), "text": text}


def _loudest(sound, start, end):
    """The start of the loudest second between two samples."""
    levels = media._levels(sound[start:end])
    if len(levels) <= 100:
        return start
    sums = media.np.convolve(levels, media.np.ones(100), "valid")
    return start + int(sums.argmax()) * media.FRAME


def _compare(name, expected, found, places, where):
    measured = [m for m in (media.shift_between(expected, found, p) for p in places) if m]
    if not measured:
        return check(name, True, f"Too quiet to measure {where}.")
    moved, alike = max(abs(m[0]) for m in measured), min(m[1] for m in measured)
    if alike < ALIKE:
        return check(name, False, f"The sound differs from the timeline {where}.")
    return check(name, moved <= SAME, f"Measured {where}: " + (
        "less than 0.001 seconds off." if moved < .001 else f"at most {moved:.3f} seconds off."))


def _seconds(text):
    h, m, s = text.replace(",", ".").split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def check_captions(srt, snap, length):
    """Reads the finished SRT back, the way another program would."""
    blocks, bad = [], None
    for block in srt.split("\n\n")[:-1]:
        lines = block.split("\n")
        times = re.fullmatch(r"(\d\d+:\d\d:\d\d,\d{3}) --> (\d\d+:\d\d:\d\d,\d{3})", lines[1]) if len(lines) > 2 else None
        if not times or not lines[0].isdigit():
            bad = bad or lines[0]
            continue
        blocks.append((int(lines[0]), _seconds(times[1]), _seconds(times[2]), lines[2:]))
    numbered = [b[0] for b in blocks] == list(range(1, len(snap["captions"]) + 1))
    reversed_ = [n for n, a, b, _ in blocks if b <= a]
    overlap = [n for (_, _, before, _), (n, a, _, _) in zip(blocks, blocks[1:]) if a < before - .0005]
    late = [n for n, _, b, _ in blocks if b > length + .001]
    same = [b[3] for b in blocks] == [c["lines"] for c in snap["captions"]]
    out = [
        check("Captions: numbers and format", numbered and not bad, f"{len(blocks)} captions, numbered in order."
              if numbered and not bad else f"Caption {bad or '?'} is not written correctly."),
        check("Captions: times", not reversed_, "Every caption ends after it starts." if not reversed_
              else f"Caption {_some(reversed_)} ends before it starts."),
        check("Captions: overlaps", not overlap, "No two captions overlap." if not overlap
              else f"Caption {_some(overlap)} starts before the one before it ends."),
        check("Captions: inside the audio", not late, "None goes on after the audio." if not late
              else f"Caption {_some(late)} goes on after the audio ends."),
        check("Captions: text", same, "Letters and punctuation are exactly those on screen." if same
              else "The text in the file differs from the screen."),
    ]
    if snap["speech"] == "spoken":
        shown = [w for c in snap["captions"] for w in c["words"]]
        whole = [w["id"] for w in shown] == [w["id"] for w in snap["words"]]
        away = [n for n, c in enumerate(snap["captions"], 1)
                if (timed := [w for w in c["words"] if w["start"] is not None])
                and not any(w["start"] < c["end"] + .001 and w["end"] > c["start"] - .001 for w in timed)]
        outside = [w for w in snap["words"] if w["start"] is not None and not -.001 <= w["start"] <= w["end"] <= length + .11]
        fine = whole and not away and not outside
        out.append(check("Captions: match the words", fine, "Every word that is left is there once, in order, at its own time."
                         if fine else f"Caption {_some(away)} is not at the time of its words." if away
                         else "Some words are missing or lie outside the audio."))
    return out


def _some(numbers):
    return ", ".join(map(str, numbers[:5])) + (" and others" if len(numbers) > 5 else "")


# ---------------------------------------------------------------- word data, see docs/word-data.md
def word_data(job, snap, made, files):
    settings = job.get("settings") or {}
    rules, mode, english = snap["options"]
    place = {w["id"]: n for n, c in enumerate(snap["captions"], 1) for w in c["words"]} \
        if snap["speech"] == "spoken" else {}
    words = []
    for w in snap["words"]:
        words.append({
            "id": w["id"], "text": w["display"], "stored_text": w["text"],
            # From your own script: what the model heard there is not known per word.
            "recognised_text": None if w.get("added") or w.get("typed") or "source" in w else w.get("was", w["text"]),
            "start": w["start"], "end": w["end"], "timing": w["timing"],
            "confidence": w["confidence"], "language": w["language"], "caption": place.get(w["id"]),
            "corrected": w["edited"] or (["text"] if w.get("typed") else []), "from_script": "source" in w, "needs_check": bool(w["unsure"]),
            "partly_cut": bool(w.get("clipped")), "new_recording": w.get("take")})
    parts, at = [], 0
    for c in snap["clips"]:
        lasts = (c[1] - c[0]) / SAMPLE_RATE
        parts.append({"start": round(at, 3), "end": round(at + lasts, 3),
                      "from": "new_recording" if cuts.source(c) else "original", "recording": cuts.source(c),
                      "source_start": c[0] / SAMPLE_RATE, "source_end": c[1] / SAMPLE_RATE})
        at += lasts
    data = {
        "format": FORMAT, "format_version": FORMAT_VERSION,
        "export": {**made, "files": files}, "original_file": job["name"],
        "duration": round(cuts.length(snap["clips"]), 3),
        "settings": {"language_spoken": settings.get("language"), "speech_model": snap["model"],
                     "hindi_written_in": mode, "english_in_english_letters": english,
                     "letters_per_line": rules.line_chars, "lines": rules.lines,
                     "longest_caption_seconds": rules.max_seconds, "split_at_pause_seconds": rules.pause,
                     "arranged_by_hand": snap["manual"], "srt_captions": snap["speech"]},
        "words": words,
        "captions": [{"number": n, "start": round(c["start"], 3), "end": round(c["end"], 3), "lines": c["lines"],
                      "words": [w["id"] for w in c["words"]]} for n, c in enumerate(snap["captions"], 1)],
        "audio_parts": parts,
        "deleted_parts": [{"original_start": round(a, 3), "original_end": round(b, 3)}
                          for a, b in cuts.removed(snap["clips"], cuts.whole(job["duration"])[0][1])]}
    return data


def check_data(path, snap):
    data = json.loads(path.read_text(encoding="utf-8"))
    parts = data["audio_parts"]
    joined = all(abs(a["end"] - b["start"]) < .0015 for a, b in zip(parts, parts[1:]))
    fine = len(data["words"]) == len(snap["words"]) and len(data["captions"]) == len(snap["captions"]) and joined \
        and abs(parts[-1]["end"] - data["duration"]) < .0015 and data["export"]["revision"] == snap["revision"]
    return check("Word data", fine, f"{len(data['words'])} words, from the same version of the project." if fine
                 else "The word data does not match the project.")
