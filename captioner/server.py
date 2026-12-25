import asyncio
import json
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import quote, unquote, urlparse

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import captions, cuts, edit, media, models, translate, vocabulary
from .config import DATA_DIR
from .jobs import BUSY, Jobs
from .takes import FADES, WORKING

STATIC = Path(__file__).parent / "static"
LOCAL_NAMES = {"127.0.0.1", "localhost", "testserver"}


class TextRequest(BaseModel):
    text: str = Field(max_length=400_000)


class Place(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=20)
    text: str = Field(min_length=1, max_length=200)


class Operation(BaseModel):
    type: Literal["text", "check", "delete", "insert", "replace", "restore", "time", "shift",
                  "split", "merge", "move", "bounds", "cut", "take", "approve", "regroup", "undo", "redo", "ignore"]
    id: int = -1
    text: str = Field("", max_length=200)
    where: Literal["before", "after"] = "after"
    to: Literal["next", "previous"] = "next"
    how: Literal["delete", "before", "after"] = "delete"
    start: float | None = Field(None, allow_inf_nan=False)
    end: float | None = Field(None, allow_inf_nan=False)
    by: float = Field(0, ge=-5, le=5)
    take: str = Field("", max_length=20)
    use_start: float | None = Field(None, allow_inf_nan=False)  # the part of the take to use
    use_end: float | None = Field(None, allow_inf_nan=False)
    fade: int = Field(20, ge=FADES[0], le=FADES[1])  # thousandths of a second
    match: bool = True
    items: list[Place] = Field([], max_length=5000)


class EditRequest(BaseModel):
    version: str
    op: Operation


class Entry(BaseModel):
    kind: Literal["name", "place", "brand", "misheard", "spelling"]
    text: str = Field(min_length=1, max_length=80)
    heard: list[str] = Field([], max_length=20)


class TakeRequest(BaseModel):
    text: str | None = Field(None, max_length=5000)
    language: Literal["auto", "en", "hi", "mixed"] | None = None
    rejected: bool | None = None


class ExportRequest(BaseModel):
    version: str
    audio: list[Literal["m4a", "mp3"]] = Field(["m4a"], max_length=2)
    kbps: Literal[128, 192, 256] = 192
    json_data: bool = True


class StartRequest(BaseModel):
    language: Literal["auto", "en", "hi", "mixed"] = "auto"
    model: str
    vocabulary: str = Field("", max_length=600)
    allow_download: bool = False


def view(line_chars: int | None = None, lines: int | None = None,
         max_seconds: float | None = None, pause: float | None = None,
         mode: Literal["original", "devanagari", "roman"] = "roman",
         english: bool = True):
    rules = captions.Grouping.from_values(
        {"line_chars": line_chars, "lines": lines, "max_seconds": max_seconds, "pause": pause})
    return rules, mode, english


def plain_json(value):
    """Much quicker than FastAPI's own conversion for hours of words."""
    return Response(json.dumps(value, ensure_ascii=False), media_type="application/json")


def create_app(jobs: Jobs | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        app.state.jobs = jobs or Jobs()
        yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def only_this_computer(request: Request, call_next):
        """Other websites open in the browser must not reach your recordings."""
        origin = request.headers.get("origin")
        if request.url.hostname not in LOCAL_NAMES or (
                origin and urlparse(origin).netloc != request.headers.get("host")):
            return JSONResponse({"detail": "Not allowed."}, 403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-cache"
        return response

    def find(job_id: str, request: Request):
        job = request.app.state.jobs.items.get(job_id)
        if not job:
            raise HTTPException(404, "That file is no longer in the app.")
        return job

    @app.get("/api/app")
    def which_app():
        """Lets a second start find the copy that is already running on the same files."""
        return {"data": str(DATA_DIR.resolve())}

    @app.get("/api/models")
    def list_models():
        return models.describe()

    @app.get("/api/files")
    def list_files(request: Request):
        return sorted(list(request.app.state.jobs.items.values()), key=lambda j: -j["created"])

    @app.post("/api/files")
    async def import_file(request: Request):
        store = request.app.state.jobs
        job = store.new(unquote(request.headers.get("x-filename", "audio")))
        try:
            with open(store.folder(job["id"]) / job["source"], "wb") as out:
                async for chunk in request.stream():
                    await asyncio.to_thread(out.write, chunk)
                    job["size"] += len(chunk)
        except BaseException as e:  # includes the browser closing part-way
            store.delete(job)
            if isinstance(e, OSError):
                raise HTTPException(507, "The file could not be saved. Your disk may be full.")
            raise
        if not job["size"]:
            store.delete(job)
            raise HTTPException(400, "This file is empty.")
        asyncio.get_running_loop().run_in_executor(None, store.import_file, job)
        return job

    @app.get("/api/files/{job_id}")
    def get_file(job=Depends(find)):
        return job

    @app.delete("/api/files/{job_id}")
    def delete_file(request: Request, job=Depends(find)):
        request.app.state.jobs.delete(job)
        return {"ok": True}

    @app.post("/api/files/{job_id}/transcribe")
    def start(body: StartRequest, request: Request, job=Depends(find)):
        if body.model not in models.BY_ID:
            raise HTTPException(400, "Unknown speech model.")
        if job["duration"] is None:
            raise HTTPException(409, "This file is not ready to transcribe.")
        if not body.allow_download and not models.is_downloaded(body.model):
            raise HTTPException(409, "This speech model has to be downloaded first.")
        settings = body.model_dump(exclude={"allow_download"})
        settings["vocabulary"] = vocabulary.hint(body.vocabulary)
        if not request.app.state.jobs.start(job, settings):
            raise HTTPException(409, "This file is already being transcribed.")
        return job

    @app.post("/api/files/{job_id}/cancel")
    def cancel(request: Request, job=Depends(find)):
        request.app.state.jobs.cancel(job)
        return job

    @app.get("/api/files/{job_id}/audio")
    def audio(request: Request, job=Depends(find), original: bool = False, v: str | None = None):
        path = request.app.state.jobs.sound(job, original, v)
        if job["duration"] is None or not path.exists():
            raise HTTPException(404, "No audio yet.")
        return FileResponse(path, media_type="audio/wav")

    @app.get("/api/files/{job_id}/peaks")
    def peaks(request: Request, job=Depends(find), original: bool = False, v: str | None = None):
        path = request.app.state.jobs.sound(job, original, v).with_suffix(".bin")
        if path.name == "audio.bin":
            path = path.with_name("peaks.bin")
        if job["duration"] is None or not path.exists():
            raise HTTPException(404, "No audio yet.")
        return FileResponse(path, media_type="application/octet-stream")

    def load(request, job):
        project = request.app.state.jobs.project(job)
        if project is None:
            raise HTTPException(409, "This file has not been transcribed yet.")
        return project

    last_view = {}

    def show(job, project, options):
        """The last view is kept, because every edit is compared with it."""
        key = (job["id"], project["version"], str(options))
        if key not in last_view:
            made = edit.view(project, options)
            last_view.clear()
            last_view[key] = made
        return last_view[key]

    def state(job, project):
        return {"audio": job.get("audio"), "warnings": job["warnings"],
                "history": edit.history(project),
                "version": project["version"], "manual": project["manual"],
                "undo": project["undo"][-1]["label"] if project["undo"] else None,
                "redo": project["redo"][-1]["label"] if project["redo"] else None}

    def make(request, job, options, speech):
        project = load(request, job)
        if speech == "spoken":
            return show(job, project, options)
        english = request.app.state.jobs.read(job, "english")
        if not english:
            raise HTTPException(409, "There are no English captions yet.")
        items = cuts.follow(english["items"], english.get("clips") or project["clips"], project["clips"])
        return captions.fit(translate.to_captions(items, options[0]), cuts.length(project["clips"]))

    def to_translate(request, job):
        """Longer lines than on screen, so that whole thoughts are translated. Always grouped
        the same way, so the numbers in a pasted reply still fit."""
        rules = captions.Grouping(line_chars=80, lines=1, max_seconds=6)
        project = {**load(request, job), "groups": []}
        return [[c["start"], c["end"], " ".join(c["lines"])]
                for c in edit.view(project, (rules, "devanagari", True))]

    @app.get("/api/files/{job_id}/text")
    def get_text(request: Request, job=Depends(find), options=Depends(view)):
        lines = show(job, load(request, job), options)
        return {"text": "\n".join(" ".join(c["lines"]) for c in lines)}

    @app.post("/api/files/{job_id}/script")
    def set_script(body: TextRequest, request: Request, job=Depends(find)):
        load(request, job)
        if not request.app.state.jobs.match_script(job, body.text):
            raise HTTPException(409, "Please wait until this file is finished.")
        return job

    @app.delete("/api/files/{job_id}/script")
    def remove_script(request: Request, job=Depends(find)):
        if not request.app.state.jobs.drop_script(job):
            raise HTTPException(409, "Please wait until this file is finished.")
        return job

    @app.post("/api/files/{job_id}/edit")
    def change(body: EditRequest, request: Request, job=Depends(find), options=Depends(view)):
        """Returns only the captions that changed."""
        op = body.op.model_dump()
        if body.op.type == "replace" and not op["items"]:
            raise HTTPException(422, "Nothing to change.")
        try:
            before, after = request.app.state.jobs.change(job, body.version, op, options)
        except edit.EditError as e:
            raise HTTPException(422, str(e))
        if after is None:
            raise HTTPException(409, "This file was changed in another window, so the newest "
                                     "version was loaded. Please try again.")
        old = show(job, before, options)
        at, out, put = edit.difference(old, show(job, after, options))
        return plain_json({**state(job, after), "at": at, "removed": len(out), "captions": put})

    # ---- new recordings of single lines
    def find_take(take_id: str, request: Request, job=Depends(find)):
        take = request.app.state.jobs.takes.find(job, take_id)
        if not take:
            raise HTTPException(404, "This recording is no longer there.")
        return take

    @app.get("/api/files/{job_id}/takes")
    def list_takes(request: Request, job=Depends(find), options=Depends(view)):
        return {"takes": request.app.state.jobs.takes.show(job, options)}

    @app.post("/api/files/{job_id}/takes")
    async def add_take(request: Request, job=Depends(find),
                       language: Literal["auto", "en", "hi", "mixed"] = "mixed"):
        load(request, job)
        takes, size = request.app.state.jobs.takes, 0
        source = takes.new_file(job)
        try:
            with open(source, "wb") as out:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > 200_000_000:
                        raise HTTPException(413, "This recording is too long. Record one line at a time.")
                    await asyncio.to_thread(out.write, chunk)
            if not size:
                raise HTTPException(422, "The browser recorded nothing. Check your microphone and try again.")
            replaces = unquote(request.headers.get("x-replaces", ""))[:500]
            take = await asyncio.to_thread(takes.add, job, source, language, replaces)
        except BaseException as e:
            for left in (source, source.with_suffix(".wav")):
                left.unlink(missing_ok=True)
            if isinstance(e, media.MediaError):
                raise HTTPException(422, "This recording could not be used. " + str(e)
                                    if "minutes" not in str(e) else str(e))
            if isinstance(e, OSError):
                raise HTTPException(507, "The recording could not be saved. Your disk may be full.")
            raise
        return {"id": take["id"]}

    @app.post("/api/files/{job_id}/takes/{take_id}")
    def change_take(body: TakeRequest, request: Request, job=Depends(find), take=Depends(find_take),
                    options=Depends(view)):
        store = request.app.state.jobs
        if body.rejected is not None:
            store.takes.update(job, take, rejected=body.rejected)
        if body.text is None and body.language is None:
            return {"ok": True}
        if take["status"] in WORKING:
            raise HTTPException(409, "Please wait until the words of this recording are recognised.")
        if body.text is not None:
            try:
                store.takes.correct(job, take, body.text, options)
            except edit.EditError as e:
                raise HTTPException(422, str(e))
        else:
            store.takes.update(job, take, language=body.language, status="waiting", error=None)
            store.later(job, take)
        return {"ok": True}

    @app.get("/api/files/{job_id}/takes/{take_id}/audio")
    def take_audio(request: Request, job=Depends(find), take=Depends(find_take)):
        return FileResponse(request.app.state.jobs.takes.folder(job) / f"{take['id']}.wav", media_type="audio/wav")

    @app.get("/api/files/{job_id}/takes/{take_id}/preview")
    def take_preview(request: Request, start: float, end: float, job=Depends(find), take=Depends(find_take),
                     use_start: float | None = None, use_end: float | None = None,
                     fade: int = Query(20, ge=FADES[0], le=FADES[1]), match: bool = True):
        op = Operation(type="take", take=take["id"], start=start, end=end, use_start=use_start, use_end=use_end,
                       fade=fade, match=match).model_dump()
        try:
            return Response(request.app.state.jobs.takes.preview(job, op), media_type="audio/wav")
        except edit.EditError as e:
            raise HTTPException(422, str(e))

    @app.get("/api/files/{job_id}/suggestions")
    def suggestions(request: Request, job=Depends(find), options=Depends(view)):
        entries, project = vocabulary.load(), load(request, job)
        if not entries:
            return {"suggestions": []}
        words = [w for c in show(job, project, options) for w in c["words"]]
        return {"suggestions": vocabulary.suggest(words, entries, project["ignored"])}

    @app.get("/api/vocabulary")
    def get_vocabulary():
        return {"entries": vocabulary.load()}

    @app.put("/api/vocabulary")
    def set_vocabulary(entries: list[Entry]):
        if len(entries) > 500:
            raise HTTPException(422, "The list can hold 500 words.")
        clean = {}
        for e in entries:
            text = " ".join(e.text.split())
            heard = [" ".join(h.split())[:80] for h in e.heard if h.strip()]
            if text:
                clean[text] = {"kind": e.kind, "text": text, "heard": heard}
        vocabulary.save(list(clean.values()))
        return get_vocabulary()

    @app.post("/api/vocabulary")
    def add_word(entry: Entry):
        """One at a time, so that a second window never puts back an old list."""
        with vocabulary.LOCK:
            others = [e for e in vocabulary.load() if e["text"] != entry.text]
            return set_vocabulary([*map(Entry.model_validate, others), entry])

    @app.post("/api/vocabulary/remove")
    def remove_word(body: TextRequest):
        with vocabulary.LOCK:
            vocabulary.save([e for e in vocabulary.load() if e["text"] != body.text])
        return get_vocabulary()

    @app.get("/api/files/{job_id}/translation-message")
    def translation_message(request: Request, job=Depends(find)):
        source = to_translate(request, job)
        # Kept, so that the numbers in the reply fit even if words are edited meanwhile.
        request.app.state.jobs.write(job, "english_source",
                                     {"lines": source, "clips": load(request, job)["clips"]})
        return {"text": translate.message([line for _, _, line in source])}

    @app.post("/api/files/{job_id}/english")
    def make_english(request: Request, body: TextRequest | None = None, job=Depends(find)):
        """With text: a pasted reply. Without: ask Gemini."""
        store = request.app.state.jobs
        asked = body and store.read(job, "english_source")
        if not isinstance(asked, dict):
            asked = {"lines": to_translate(request, job), "clips": load(request, job)["clips"]}
        source = asked["lines"]
        try:
            lines = translate.read_reply(body.text, len(source)) if body \
                else translate.gemini([line for _, _, line in source])
        except translate.TranslationError as e:
            raise HTTPException(422, str(e))
        store.save_english(
            job, [[start, end, line] for (start, end, _), line in zip(source, lines)], source,
            asked["clips"])
        return job

    @app.get("/api/gemini-key")
    def has_key():
        return {"saved": bool(translate.saved_key())}

    @app.put("/api/gemini-key")
    def set_key(body: TextRequest):
        translate.save_key("".join(body.text.split()))
        return has_key()

    def old_english(request, job, project):
        """The words were changed after the English captions were made."""
        english = request.app.state.jobs.read(job, "english")
        source = english.get("source")
        if source is None:
            return False
        # whole lines that were cut do not make the others wrong
        source = cuts.follow(source, english.get("clips") or project["clips"], project["clips"])
        return " ".join(x[2] for x in source) != " ".join(x[2] for x in to_translate(request, job))

    @app.get("/api/files/{job_id}/captions")
    def get_captions(request: Request, job=Depends(find), options=Depends(view),
                     speech: Literal["spoken", "english"] = "spoken"):
        made = {"captions": make(request, job, options, speech)}
        project = load(request, job)
        made.update(state(job, project))
        if speech == "english":
            made["outdated"] = old_english(request, job, project)
        return plain_json(made)

    @app.get("/api/files/{job_id}/srt")
    def get_srt(request: Request, job=Depends(find), options=Depends(view),
                speech: Literal["spoken", "english"] = "spoken"):
        text = captions.to_srt(make(request, job, options, speech))
        name = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", job["name"]) + (".english.srt" if speech == "english" else ".srt")
        return Response(text.encode("utf-8"), media_type="application/x-subrip; charset=utf-8",
                        headers={"Content-Disposition":
                                 f"attachment; filename*=UTF-8''{quote(name, safe='')}"})

    # ---- the finished files
    @app.get("/api/files/{job_id}/export")
    def get_export(request: Request, job=Depends(find)):
        return request.app.state.jobs.exports.show(job)

    @app.post("/api/files/{job_id}/export")
    def start_export(body: ExportRequest, request: Request, job=Depends(find), options=Depends(view),
                     speech: Literal["spoken", "english"] = "spoken"):
        store = request.app.state.jobs
        with store._lock:  # one moment: words, captions, edit list and sound
            if job["status"] in BUSY:
                raise HTTPException(409, "Please wait until this file is finished.")
            project = load(request, job)
            if project["version"] != body.version:
                raise HTTPException(409, "This file was changed in another window. Close this, check the "
                                         "captions and export again.")
            lines = make(request, job, options, speech)
            if not lines:
                raise HTTPException(422, "There are no captions to export.")
            words, notes = edit.decorated(project, options), []
            if speech == "english" and old_english(request, job, project):
                notes.append("You changed the words after making the English captions, so these may be out of date.")
            unsure = sum(w["unsure"] or w["timing"] not in ("word", "manual") or bool(w.get("clipped")) for w in words)
            if unsure and speech == "spoken":
                notes.append(f"{unsure} of {len(words)} words are still marked as worth checking.")
            snapshot = {"revision": project["version"], "clips": project["clips"], "words": words,
                        "captions": [dict(c) for c in lines], "speech": speech, "options": options, "notes": notes,
                        "manual": project["manual"], "view": request.url.query,
                        "model": (store.read(job, "transcript") or {}).get("model"),
                        "sound": media.open_audio(store.sound(job))}
        wanted = {"audio": body.audio, "kbps": body.kbps, "json": body.json_data}
        if not store.exports.start(job, snapshot, wanted):
            raise HTTPException(409, "An export of this file is already being made.")
        return store.exports.show(job)

    @app.delete("/api/files/{job_id}/export")
    def stop_export(request: Request, job=Depends(find)):
        request.app.state.jobs.exports.cancel(job)
        return {"ok": True}

    @app.get("/api/files/{job_id}/export/{export_id}/{kind}")
    def get_export_file(export_id: str, kind: Literal["m4a", "mp3", "srt", "json"], request: Request,
                        job=Depends(find)):
        found = request.app.state.jobs.exports.file(job, export_id, kind)
        if not found or not found[0].exists():
            raise HTTPException(404, "This export was replaced by a newer one.")
        types = {"m4a": "audio/mp4", "mp3": "audio/mpeg", "srt": "application/x-subrip", "json": "application/json"}
        return FileResponse(found[0], media_type=types[kind], filename=found[1])

    app.mount("/", StaticFiles(directory=STATIC, html=True))
    return app
