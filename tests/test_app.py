import subprocess
import threading
import time
from urllib.parse import quote

import numpy as np
import pytest
from fastapi.testclient import TestClient

from captioner import jobs as jobs_module
from captioner import media, models, transcribe, translate, vocabulary
from captioner.engines import Engine, RawSegment, RawWord
from captioner.media import ffmpeg_path
from captioner.server import create_app


class FakeEngine(Engine):
    name = "fake"
    hold = None

    def language_scores(self, audio):
        return {"hi": .6, "en": .3}

    def align(self, audio, language, words):
        return [RawWord(w, i * .3, i * .3 + .3, .01 if w == "wrong" else .9)
                for i, w in enumerate(words)]

    def transcribe(self, audio, language, prompt, vocabulary):
        if self.hold:
            self.hold.wait(10)
        return [RawSegment("आज stock", 0.1, 1.0, [RawWord(" आज", .1, .5, .9),
                                                  RawWord(" stock", .5, 1.0, .3)])]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs_module, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(translate, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(vocabulary, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(models, "is_downloaded", lambda m: m == "small")
    monkeypatch.setattr(transcribe, "find_speech", lambda a: [(0, len(a))])
    FakeEngine.hold = None
    with TestClient(create_app(jobs_module.Jobs(lambda m: FakeEngine()))) as c:
        yield c


def make(path, *options, source="sine=frequency=300:duration=3"):
    subprocess.run([ffmpeg_path(), "-v", "error", "-y", "-f", "lavfi", "-i", source,
                    *options, str(path)], check=True)
    return path.read_bytes()


def send(client, data, name="a.wav"):
    return client.post("/api/files", content=data, headers={"X-Filename": quote(name)}).json()


def wait(client, job, *states):
    for _ in range(200):
        now = client.get(f"/api/files/{job['id']}").json()
        if now["status"] in states:
            return now
        time.sleep(.05)
    raise AssertionError(now)


def begin(client, job, **more):
    return client.post(f"/api/files/{job['id']}/transcribe",
                       json={"model": "small", "language": "mixed", **more})


@pytest.mark.parametrize("name", ["a.wav", "a.mp3", "a.m4a", "a.aac", "a.flac", "a.ogg", "a.opus",
                                  "a.webm"])
def test_audio_formats(client, tmp_path, name):
    job = wait(client, send(client, make(tmp_path / name), name), "ready", "error")
    assert job["status"] == "ready" and abs(job["duration"] - 3) < .2


@pytest.mark.parametrize("name", ["v.mp4", "v.mov", "v.mkv"])
def test_video_formats(client, tmp_path, name):
    data = make(tmp_path / name, "-f", "lavfi", "-i", "testsrc=duration=3:size=160x120:rate=10",
                "-shortest")
    job = wait(client, send(client, data, name), "ready", "error")
    assert job["status"] == "ready" and abs(job["duration"] - 3) < .3


def test_bad_files(client, tmp_path):
    silent = make(tmp_path / "s.mp4", source="testsrc=duration=1:size=160x120:rate=10")
    good = make(tmp_path / "g.m4a")
    for data, message in ((b"not audio" * 500, "could not be read"), (silent, "no audio track"),
                          (good[:len(good) // 3], "could not be read")):
        job = wait(client, send(client, data, "x.mp4"), "ready", "error")
        assert job["status"] == "error" and message in job["error"]
        assert begin(client, job).status_code == 409
    assert client.post("/api/files", content=b"").status_code == 400


def test_transcribe_and_export(client, tmp_path):
    job = wait(client, send(client, make(tmp_path / "a.wav"), "मेरी file.wav"), "ready")
    assert begin(client, job).status_code == 200
    wait(client, job, "done")
    url = f"/api/files/{job['id']}"
    srt = client.get(url + "/srt?mode=roman")
    assert srt.content.decode("utf-8") == "1\n00:00:00,100 --> 00:00:01,000\naaj stock\n\n"
    assert ".srt" in srt.headers["content-disposition"]
    assert "आज stock" in client.get(url + "/srt?mode=original").content.decode("utf-8")
    word = client.get(url + "/captions").json()["captions"][0]["words"][1]
    assert word["unsure"] and word["timing"] == "word"
    assert client.get(url + "/audio", headers={"Range": "bytes=0-9"}).status_code == 206
    client.delete(url)
    assert client.get(url).status_code == 404


def test_download_needs_permission(client, tmp_path):
    job = wait(client, send(client, make(tmp_path / "a.wav")), "ready")
    assert begin(client, job, model="large-v3").status_code == 409


def test_cancel_and_rerun_keeps_old_result(client, tmp_path):
    job = wait(client, send(client, make(tmp_path / "a.wav")), "ready")
    begin(client, job)
    wait(client, job, "done")
    FakeEngine.hold = threading.Event()
    begin(client, job)
    wait(client, job, "transcribing")
    assert begin(client, job).status_code == 409
    client.post(f"/api/files/{job['id']}/cancel")
    FakeEngine.hold.set()
    wait(client, job, "done")
    assert client.get(f"/api/files/{job['id']}/srt").status_code == 200


def test_other_websites_are_refused(client):
    assert client.get("/api/files", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/files", headers={"Host": "evil.example"}).status_code == 403


def test_language_choice():
    pick = transcribe.choose_language
    assert pick("auto", {"en": .8, "hi": .2}) == ("hi", None)   # some Hindi: do not translate it
    assert pick("auto", {"en": .97, "hi": .01}) == ("en", None)
    assert pick("mixed", {"ur": .9, "en": .05}) == ("hi", None)
    assert pick("mixed", {"fr": .95, "en": .04})[0] == "en"
    assert pick("auto", {"fr": .95}) == ("fr", "other_language")
    assert pick("en", {"hi": .9, "en": .1}) == ("en", "hindi_in_english")


def test_phrases_in_different_languages_are_never_joined():
    s = 16000
    pieces = transcribe.make_pieces([(0, 2*s, "hi"), (2*s, 4*s, "hi"), (4*s, 6*s, "en"),
                                     (6*s, 30*s, "en"), (30*s, 40*s, "en")], lambda language: 28)
    assert pieces == [[0, 4*s, "hi"], [4*s, 30*s, "en"], [30*s, 40*s, "en"]]


def test_missing_word_times_are_not_invented():
    out = transcribe.build_segment(RawSegment("a b", 1, 2), 10, "en", 60)
    assert (out["start"], out["end"]) == (11, 12)
    assert all(w["start"] is None and w["timing"] == "missing" for w in out["words"])


def test_long_speech_is_covered_without_gaps():
    audio = np.random.default_rng(0).integers(-999, 999, 16000 * 70).astype(np.int16)
    spans = list(transcribe.split_long(audio, [(0, len(audio))], 15))
    assert spans[0][0] == 0 and spans[-1][1] == len(audio)
    assert all(a[1] == b[0] for a, b in zip(spans, spans[1:]))
    assert all(e - s <= 15 * 16000 for s, e in spans)


def test_split_words_are_joined():
    raw = RawSegment("The U.S. won", 0, 2, [RawWord(" The", 0, .4, .9), RawWord(" U", .4, .6, .9),
                                            RawWord(".S.", .6, .9, .4), RawWord(" won", .9, 1.2, .9)])
    out = transcribe.build_segment(raw, 0, "en", 60)["words"]
    assert [w["text"] for w in out] == ["The", "U.S.", "won"]
    assert (out[1]["start"], out[1]["end"], out[1]["confidence"]) == (.4, .9, .4)


def finished(client, tmp_path):
    job = wait(client, send(client, make(tmp_path / "a.wav")), "ready")
    begin(client, job)
    wait(client, job, "done")
    return f"/api/files/{job['id']}", job


def test_own_text(client, tmp_path):
    url, job = finished(client, tmp_path)
    assert client.post(url + "/script", json={"text": "आज stock wrong"}).status_code == 200
    done = wait(client, job, "done")
    assert done["has_script"]
    words = client.get(url + "/captions?mode=original").json()["captions"][0]["words"]
    assert [(w["text"], w["unsure"]) for w in words] == [("आज", False), ("stock", False), ("wrong", True)]
    client.post(url + "/script", json={"text": "completely different sentence here"})
    done = wait(client, job, "done")
    assert "does not match" in done["error"] and done["has_script"]  # the good one is kept
    client.delete(url + "/script")
    assert "wrong" not in client.get(url + "/srt").text


def test_english_by_paste(client, tmp_path):
    url, job = finished(client, tmp_path)
    assert client.get(url + "/srt?speech=english").status_code == 409
    assert "1. आज stock" in client.get(url + "/translation-message").json()["text"]
    assert client.post(url + "/english", json={"text": "Sure! Here it is"}).status_code == 422
    assert client.post(url + "/english", json={"text": "Sure:\n**1.** Stocks today"}).status_code == 200
    srt = client.get(url + "/srt?speech=english")
    assert srt.text == "1\n00:00:00,100 --> 00:00:01,000\nStocks today\n\n"
    assert ".english.srt" in srt.headers["content-disposition"]
    client.post(url + "/script", json={"text": "आज stock"})
    assert wait(client, job, "done")["has_english"]  # kept, and marked when the words differ


def test_gemini(client, tmp_path, monkeypatch):
    import io
    import urllib.error
    url, _ = finished(client, tmp_path)
    assert "key" in client.post(url + "/english").json()["detail"]
    assert client.put("/api/gemini-key", json={"text": " secret\n"}).json() == {"saved": True}
    assert (tmp_path / "data/gemini-key.txt").stat().st_mode & 0o077 == 0
    asked = []

    def ask(model, key, prompt):
        asked.append((model, key))
        if len(asked) == 1:
            raise urllib.error.HTTPError("", 429, "", {}, io.BytesIO(b"quota"))
        return "1. Stocks today"
    monkeypatch.setattr(translate, "_ask", ask)
    assert client.post(url + "/english").status_code == 200
    assert [k for _, k in asked] == ["secret", "secret"] and asked[0][0] != asked[1][0]

    def refuse(*_):
        raise urllib.error.HTTPError("", 400, "", {}, io.BytesIO(b"API key not valid"))
    monkeypatch.setattr(translate, "_ask", refuse)
    assert "did not accept" in client.post(url + "/english").json()["detail"]


def test_short_english_inside_hindi_is_kept_with_hindi():
    s, rules = 16000, FakeEngine()
    rules.short_english_seconds, rules.surer_share = 6, .02
    p = [(0, 4*s, "hi", .9), (4*s, 8*s, "en", .05), (8*s, 12*s, "hi", .9),
         (12*s, 16*s, "en", .001), (16*s, 20*s, "hi", .9), (20*s, 24*s, "en", .05), (24*s, 28*s, "en", .05)]
    assert [x[2] for x in transcribe.smooth(p, rules)] == ["hi", "hi", "hi", "en", "hi", "en", "en"]


def test_failed_transcription_keeps_the_file(client, tmp_path, monkeypatch):
    job = wait(client, send(client, make(tmp_path / "a.wav")), "ready")

    def crash(*_):
        raise RuntimeError("model crashed")
    working = FakeEngine.transcribe
    monkeypatch.setattr(FakeEngine, "transcribe", crash)
    begin(client, job)
    failed = wait(client, job, "ready")
    assert "model crashed" in failed["error"]
    assert client.get(f"/api/files/{job['id']}/audio").status_code == 200
    monkeypatch.setattr(FakeEngine, "transcribe", working)
    begin(client, job)  # the same file works on the next try, without importing again
    assert wait(client, job, "done")["error"] is None


def test_playback_and_waveform_share_the_transcribed_sound(client, tmp_path):
    # one second of silence, then two of sound
    data = make(tmp_path / "a.mp3", "-af", "adelay=1000", source="sine=frequency=300:duration=2")
    job = wait(client, send(client, data, "a.mp3"), "ready")
    url = f"/api/files/{job['id']}"
    sound = client.get(url + "/audio").content
    assert sound[:4] == b"RIFF" and (len(sound) - 44) / 32000 == job["duration"]
    peaks = client.get(url + "/peaks").content
    assert abs(len(peaks) - job["duration"] * 100) <= 1
    first = next(i for i, p in enumerate(peaks) if p > 5)
    assert abs(first - 100) <= 3
    folder = jobs_module.DATA_DIR / job["id"]
    assert (media.open_audio(folder / "audio.wav") == np.frombuffer(sound[44:], np.int16)).all()


def test_files_from_the_first_version_still_open(client, tmp_path):
    job = wait(client, send(client, make(tmp_path / "a.wav")), "ready")
    folder = jobs_module.DATA_DIR / job["id"]
    (folder / "audio.pcm").write_bytes((folder / "audio.wav").read_bytes()[44:])
    (folder / "audio.wav").unlink()
    (folder / "peaks.bin").unlink()
    jobs_module.Jobs(lambda m: FakeEngine())
    assert client.get(f"/api/files/{job['id']}/audio").status_code == 200
    assert client.get(f"/api/files/{job['id']}/peaks").status_code == 200


def op(client, url, version, type, view="", **more):
    return client.post(f"{url}/edit?{view}", json={"version": version, "op": {"type": type, **more}})


def test_edits_are_saved_and_come_back(client, tmp_path):
    url, job = finished(client, tmp_path)
    raw = (jobs_module.DATA_DIR / job["id"] / "transcript.json").read_bytes()
    first = client.get(url + "/captions?mode=devanagari").json()
    changed = op(client, url, first["version"], "text", "mode=devanagari", id=1, text="market").json()
    assert changed["captions"][0]["lines"] == ["आज market"] and changed["undo"] and not changed["redo"]
    assert op(client, url, first["version"], "delete", id=0).status_code == 409  # an old window
    assert op(client, url, changed["version"], "split", id=0).status_code == 422
    split = op(client, url, changed["version"], "split", "mode=devanagari", id=1).json()
    with TestClient(create_app(jobs_module.Jobs(lambda m: FakeEngine()))) as reopened:
        now = reopened.get(url + "/captions?mode=devanagari").json()
        assert [c["lines"] for c in now["captions"]] == [["आज"], ["market"]]
        assert now["version"] == split["version"]
        assert "market" in reopened.get(url + "/srt").text
        for _ in range(2):
            now = op(reopened, url, now["version"], "undo", "mode=devanagari").json()
        assert reopened.get(url + "/captions?mode=devanagari").json()["captions"] == first["captions"]
        assert now["undo"] is None and now["redo"]
    assert (jobs_module.DATA_DIR / job["id"] / "transcript.json").read_bytes() == raw


def test_replaced_edits_can_be_brought_back(client, tmp_path):
    url, job = finished(client, tmp_path)
    version = client.get(url + "/captions").json()["version"]
    op(client, url, version, "text", id=1, text="market")
    client.post(url + "/script", json={"text": "आज stock today"})
    assert "Undo" in wait(client, job, "done")["warnings"][0]
    now = client.get(url + "/captions?mode=original").json()
    assert now["captions"][0]["lines"] == ["आज stock today"]
    back = op(client, url, now["version"], "undo", "mode=original").json()
    assert back["captions"][0]["lines"] == ["आज market"]
    begin(client, job)
    wait(client, job, "done")
    now = client.get(url + "/captions?mode=original").json()
    assert now["captions"][0]["lines"] == ["आज stock"]
    assert op(client, url, now["version"], "undo", "mode=original").json()["captions"][0]["lines"] == ["आज market"]


def test_english_says_when_it_is_out_of_date(client, tmp_path):
    url, job = finished(client, tmp_path)
    client.get(url + "/translation-message")
    client.post(url + "/english", json={"text": "1. Stocks today"})
    assert not client.get(url + "/captions?speech=english").json()["outdated"]
    version = client.get(url + "/captions").json()["version"]
    op(client, url, version, "text", id=1, text="market")
    assert client.get(url + "/captions?speech=english").json()["outdated"]


def test_words_list_guides_but_never_replaces(client, tmp_path):
    body = [{"kind": "misheard", "text": "stocks", "heard": ["stock"]}]
    assert client.put("/api/vocabulary", json=body).json()["entries"] == body
    url, job = finished(client, tmp_path)
    assert client.get(url).json()["settings"]["vocabulary"] == "stocks"
    now = client.get(url + "/captions?mode=original").json()
    assert now["captions"][0]["lines"] == ["आज stock"]
    s = client.get(url + "/suggestions?mode=original").json()["suggestions"][0]
    done = op(client, url, now["version"], "replace", "mode=original", items=[{"ids": s["ids"], "text": s["text"]}]).json()
    assert done["captions"][0]["lines"] == ["आज stocks"]


def samples(client, url):
    return np.frombuffer(client.get(url).content[44:], np.int16).astype(int)


def test_cutting_sound(client, tmp_path):
    url, job = finished(client, tmp_path)
    source = (jobs_module.DATA_DIR / job["id"] / "source.wav").read_bytes()
    before = samples(client, url + "/audio")
    version = client.get(url + "/captions").json()["version"]
    done = op(client, url, version, "cut", "mode=original", start=1.0, end=1.5).json()
    after = samples(client, f"{url}/audio?v={done['audio']['v']}")
    assert len(after) == len(before) - 8000 and done["audio"]["length"] == len(after) / 16000
    assert (after[:16000 - 80] == before[:16000 - 80]).all()          # untouched up to the join
    assert (after[16000 + 80:] == before[24000 + 80:]).all()          # and after it
    jump = np.abs(np.diff(after[15900:16100])).max()
    assert jump <= np.abs(np.diff(before)).max() + 2                  # no click
    assert abs(len(client.get(url + "/peaks").content) - len(after) / 160) <= 1
    assert (samples(client, url + "/audio?original=1") == before).all()
    assert (jobs_module.DATA_DIR / job["id"] / "source.wav").read_bytes() == source
    with TestClient(create_app(jobs_module.Jobs(lambda m: FakeEngine()))) as reopened:
        assert (samples(reopened, url + "/audio") == after).all()
        back = op(reopened, url, done["version"], "undo").json()
        assert back["audio"] is None and (samples(reopened, url + "/audio") == before).all()
        again = op(reopened, url, back["version"], "redo").json()
        assert (samples(reopened, url + "/audio") == after).all()
        # trimming fades over 5 ms only, so nothing clicks at the new start
        trim = op(reopened, url, again["version"], "cut", start=0, end=.3, how="before").json()
        cut = samples(reopened, url + "/audio")
        assert abs(cut[0]) < 50 and (cut[80:10000] == after[4880:14800]).all() and trim["audio"]["length"] == 2.2


def test_failed_cut_changes_nothing(client, tmp_path, monkeypatch):
    url, job = finished(client, tmp_path)
    now = client.get(url + "/captions").json()

    def full(*_):
        raise OSError("No space left on device")
    monkeypatch.setattr(media, "render", full)
    assert "nothing was changed" in op(client, url, now["version"], "cut", start=.1, end=.5).json()["detail"]
    assert client.get(url + "/captions").json() == now


def test_script_matching_after_a_cut_uses_the_edited_sound(client, tmp_path, monkeypatch):
    url, job = finished(client, tmp_path)
    version = client.get(url + "/captions").json()["version"]
    op(client, url, version, "cut", start=.1, end=.5)  # takes out "आज"
    heard = []
    monkeypatch.setattr(FakeEngine, "align", lambda self, audio, language, words: heard.append(len(audio))
                        or [RawWord(w, .1, .6, .9) for w in words])
    client.post(url + "/script", json={"text": "stock"})
    done = wait(client, job, "done")
    assert not done["error"] and heard[0] <= 2.6 * 16000 and done["audio"]
    assert client.get(url + "/captions?mode=original").json()["captions"][0]["lines"] == ["stock"]
