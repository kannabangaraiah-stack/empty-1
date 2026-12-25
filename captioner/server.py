import asyncio
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import quote, unquote, urlparse

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import captions, models, script, translate
from .jobs import Jobs

STATIC = Path(__file__).parent / "static"
# Below this the word is marked for checking. The model is overconfident in Hindi. Measured
# on test speech, these mark 4-8% of words, and catch about half of English but a fifth of
# Hindi errors.
UNSURE_BELOW = {"en": 0.7}
UNSURE_BELOW_OTHERS = 0.8
LOCAL_NAMES = {"127.0.0.1", "localhost", "testserver"}


class TextRequest(BaseModel):
    text: str = Field(max_length=400_000)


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


def build_captions(transcript, options):
    rules, mode, english = options
    segments = []
    for segment in transcript["segments"]:
        limit = UNSURE_BELOW.get(segment["language"], UNSURE_BELOW_OTHERS)
        words = []
        for w in segment["words"]:
            text, change = script.display(w["text"], mode, english)
            if "source" in w:  # the user's own words: mark only real differences
                low = w["doubt"]
            else:
                low = w["confidence"] is not None and w["confidence"] < limit
            words.append({**w, "display": text, "change": change, "unsure": low})
        segments.append({**segment, "words": words})
    return captions.group(segments, rules)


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
        if not request.app.state.jobs.start(job, settings):
            raise HTTPException(409, "This file is already being transcribed.")
        return job

    @app.post("/api/files/{job_id}/cancel")
    def cancel(request: Request, job=Depends(find)):
        request.app.state.jobs.cancel(job)
        return job

    @app.get("/api/files/{job_id}/audio")
    def audio(request: Request, job=Depends(find)):
        path = request.app.state.jobs.folder(job["id"]) / "audio.wav"
        if job["duration"] is None or not path.exists():
            raise HTTPException(404, "No audio yet.")
        return FileResponse(path, media_type="audio/wav")

    @app.get("/api/files/{job_id}/peaks")
    def peaks(request: Request, job=Depends(find)):
        path = request.app.state.jobs.folder(job["id"]) / "peaks.bin"
        if job["duration"] is None or not path.exists():
            raise HTTPException(404, "No audio yet.")
        return FileResponse(path, media_type="application/octet-stream")

    def load(request, job):
        transcript = request.app.state.jobs.transcript(job)
        if transcript is None:
            raise HTTPException(409, "This file has not been transcribed yet.")
        return transcript

    def make(request, job, options, speech):
        transcript = load(request, job)
        if speech == "spoken":
            return build_captions(transcript, options)
        english = request.app.state.jobs.read(job, "english")
        if not english:
            raise HTTPException(409, "There are no English captions yet.")
        return translate.to_captions(english["items"], options[0])

    def to_translate(request, job):
        """Longer lines than on screen, so that whole thoughts are translated. Always grouped
        the same way, so the numbers in a pasted reply still fit."""
        rules = captions.Grouping(line_chars=80, lines=1, max_seconds=6)
        return build_captions(load(request, job), (rules, "devanagari", True))

    @app.get("/api/files/{job_id}/text")
    def get_text(request: Request, job=Depends(find), options=Depends(view)):
        lines = build_captions(load(request, job), options)
        return {"text": "\n".join(" ".join(c["lines"]) for c in lines)}

    @app.post("/api/files/{job_id}/script")
    def set_script(body: TextRequest, request: Request, job=Depends(find)):
        load(request, job)
        if not request.app.state.jobs.match_script(job, body.text):
            raise HTTPException(409, "Please wait until this file is finished.")
        return job

    @app.delete("/api/files/{job_id}/script")
    def remove_script(request: Request, job=Depends(find)):
        request.app.state.jobs.forget(job, "script", "english")
        request.app.state.jobs.update(job, warnings=[])
        return job

    @app.get("/api/files/{job_id}/translation-message")
    def translation_message(request: Request, job=Depends(find)):
        return {"text": translate.message(to_translate(request, job))}

    @app.post("/api/files/{job_id}/english")
    def make_english(request: Request, body: TextRequest | None = None, job=Depends(find)):
        """With text: a pasted reply. Without: ask Gemini."""
        source = to_translate(request, job)
        try:
            lines = translate.read_reply(body.text, len(source)) if body \
                else translate.gemini(source)
        except translate.TranslationError as e:
            raise HTTPException(422, str(e))
        request.app.state.jobs.save_english(
            job, [[c["start"], c["end"], line] for c, line in zip(source, lines)])
        return job

    @app.get("/api/gemini-key")
    def has_key():
        return {"saved": bool(translate.saved_key())}

    @app.put("/api/gemini-key")
    def set_key(body: TextRequest):
        translate.save_key("".join(body.text.split()))
        return has_key()

    @app.get("/api/files/{job_id}/captions")
    def get_captions(request: Request, job=Depends(find), options=Depends(view),
                     speech: Literal["spoken", "english"] = "spoken"):
        return {"captions": make(request, job, options, speech)}

    @app.get("/api/files/{job_id}/srt")
    def get_srt(request: Request, job=Depends(find), options=Depends(view),
                speech: Literal["spoken", "english"] = "spoken"):
        text = captions.to_srt(make(request, job, options, speech))
        name = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", job["name"]) + (".english.srt" if speech == "english" else ".srt")
        return Response(text.encode("utf-8"), media_type="application/x-subrip; charset=utf-8",
                        headers={"Content-Disposition":
                                 f"attachment; filename*=UTF-8''{quote(name, safe='')}"})

    app.mount("/", StaticFiles(directory=STATIC, html=True))
    return app
