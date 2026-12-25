"""One test for every bug found in the review after phase 4."""
import json
import re
import threading

import numpy as np
import pytest
from fastapi.testclient import TestClient

from captioner import align, captions, cuts, edit, models, script, translate
from captioner import jobs as jobs_module
from captioner.captions import Grouping
from captioner.server import create_app

from .test_app import FakeEngine, begin, client, finished, make, op, samples, send, wait  # noqa: F401


def folder(job):
    return jobs_module.DATA_DIR / job["id"]


def shown(client, url):
    return " ".join(" ".join(c["lines"]) for c in client.get(url + "/captions?mode=original").json()["captions"])


def reopen():
    return TestClient(create_app(jobs_module.Jobs(lambda m: FakeEngine())))


def spans(srt):
    def seconds(t):
        h, m, s = t.replace(",", ".").split(":")
        return int(h) * 3600 + int(m) * 60 + float(s)
    return [(seconds(a), seconds(b)) for a, b in re.findall(r"(\S+) --> (\S+)", srt)]


@pytest.mark.parametrize("again", ["script", "transcribe"])
def test_a_matched_script_can_be_brought_back(client, tmp_path, again):
    url, job = finished(client, tmp_path)
    client.post(url + "/script", json={"text": "आज stock today"})
    wait(client, job, "done")
    client.delete(url + "/script") if again == "script" else begin(client, job)
    wait(client, job, "done")
    now = client.get(url + "/captions").json()
    assert "today" not in shown(client, url)
    op(client, url, now["version"], "undo")
    assert shown(client, url) == "आज stock today"


def test_a_failed_save_during_a_cut_changes_nothing(client, tmp_path, monkeypatch):
    url, job = finished(client, tmp_path)
    now, before = client.get(url + "/captions").json(), samples(client, url + "/audio")
    write = jobs_module._write_json

    def full(path, value):
        if path.name == "edits.json":
            raise OSError("No space left on device")
        write(path, value)
    monkeypatch.setattr(jobs_module, "_write_json", full)
    with TestClient(client.app, raise_server_exceptions=False) as c:
        assert "could not be saved" in op(c, url, now["version"], "cut", start=.1, end=.5).text
    assert (samples(client, url + "/audio") == before).all()
    assert client.get(url + "/captions").json() == now


def test_sound_and_captions_agree_after_a_crash_between_saves(client, tmp_path):
    url, job = finished(client, tmp_path)
    version = client.get(url + "/captions").json()["version"]
    op(client, url, version, "cut", start=.1, end=.5)
    stored = json.loads((folder(job) / "job.json").read_text())
    (folder(job) / "job.json").write_text(json.dumps({**stored, "audio": None}))  # as if killed here
    with reopen() as c:
        assert c.get(url + "/captions").json()["audio"]["length"] == pytest.approx(2.6)
        assert len(samples(c, url + "/audio")) == 2.6 * 16000


def test_transcribe_after_a_crash_does_not_match_the_old_script(client, tmp_path):
    url, job = finished(client, tmp_path)
    stored = json.loads((folder(job) / "job.json").read_text())
    (folder(job) / "job.json").write_text(json.dumps({**stored, "status": "matching", "script_text": "आज stock old"}))
    with reopen() as c:
        begin(c, job)
        wait(c, job, "done")
        assert shown(c, url) == "आज stock"


def test_english_survives_new_text(client, tmp_path):
    url, job = finished(client, tmp_path)
    client.post(url + "/english", json={"text": "1. Stocks today"})
    client.post(url + "/script", json={"text": "आज stock today"})
    assert wait(client, job, "done")["has_english"]
    english = client.get(url + "/captions?speech=english").json()
    assert english["captions"][0]["lines"] == ["Stocks today"] and english["outdated"]


def test_matching_uses_the_model_that_made_the_text(client, tmp_path, monkeypatch):
    url, job = finished(client, tmp_path)
    asked = []
    monkeypatch.setattr(models, "download", lambda model, *_: asked.append(model))
    stored = client.app.state.jobs.items[job["id"]]
    stored["settings"] = {**stored["settings"], "model": "large-v3"}  # started, then cancelled
    client.post(url + "/script", json={"text": "आज stock today"})
    wait(client, job, "done", "ready")
    assert not asked and "today" in shown(client, url)


def test_damaged_edits_fall_back_to_the_transcript(client, tmp_path):
    url, job = finished(client, tmp_path)
    version = client.get(url + "/captions").json()["version"]
    op(client, url, version, "text", id=1, text="market")
    (folder(job) / "edits.json").write_text('{"version": "1", "wor')
    with reopen() as c:
        assert shown(c, url) == "आज stock"
        assert "damaged" in " ".join(c.get(url).json()["warnings"])
        assert list(folder(job).glob("edits-damaged*"))  # kept, never deleted


@pytest.mark.parametrize("content", ["", "{}", "null", '{"id": "x'])
def test_damaged_file_details_do_not_hide_the_file(client, tmp_path, content):
    url, job = finished(client, tmp_path)
    (folder(job) / "job.json").write_text(content)
    with reopen() as c:
        assert [j["id"] for j in c.get("/api/files").json()] == [job["id"]]
        assert shown(c, url) == "आज stock"


def test_missing_waveform_of_an_edited_sound_is_made_again(client, tmp_path):
    url, job = finished(client, tmp_path)
    version = client.get(url + "/captions").json()["version"]
    op(client, url, version, "cut", start=.1, end=.5)
    next(folder(job).glob("edited-*.bin")).unlink()
    assert client.get(url + "/peaks").status_code == 200


def test_leftovers_and_deleted_files_go_at_the_next_start(client, tmp_path, monkeypatch):
    url, job = finished(client, tmp_path)
    (folder(job) / "edited-1.tmp").write_bytes(b"x")
    reopen()
    assert not (folder(job) / "edited-1.tmp").exists()
    with monkeypatch.context() as m:
        m.setattr(jobs_module.shutil, "rmtree", lambda *a, **k: None)  # Windows: a file is still open
        client.delete(url)
    with reopen() as c:
        assert c.get("/api/files").json() == [] and not folder(job).exists()


def test_a_briefly_locked_file_is_tried_again(tmp_path, monkeypatch):
    from pathlib import Path
    real, tries = Path.replace, []

    def locked(self, target):
        tries.append(1)
        if len(tries) < 3:
            raise PermissionError("in use")
        return real(self, target)
    monkeypatch.setattr(Path, "replace", locked)
    jobs_module._write_json(tmp_path / "a.json", {"a": 1})
    assert json.loads((tmp_path / "a.json").read_text()) == {"a": 1}


def test_cancelling_a_waiting_file_is_immediate(client, tmp_path):
    first = wait(client, send(client, make(tmp_path / "a.wav")), "ready")
    second = wait(client, send(client, make(tmp_path / "b.wav")), "ready")
    FakeEngine.hold = threading.Event()
    begin(client, first)
    wait(client, first, "transcribing")
    begin(client, second)
    client.post(f"/api/files/{second['id']}/cancel")
    try:
        assert client.get(f"/api/files/{second['id']}").json()["status"] == "ready"
        begin(client, second)  # and can be started again
    finally:
        FakeEngine.hold.set()
    assert wait(client, second, "done")["error"] is None


def test_english_srt_never_overlaps_or_passes_the_end():
    words = "and then he started scrolling through everything for hours".split()
    items = [[i * 1.2, i * 1.2 + 1.2, " ".join(words[i % 5:i % 5 + 5])] for i in range(20)]
    for rules in (Grouping(20, 1), Grouping(10, 1, 1.0), Grouping()):
        made = captions.fit(translate.to_captions(items, rules), 23.9)
        got = spans(captions.to_srt(made))
        assert all(a < b for a, b in got) and got[-1][1] <= 23.9
        assert all(b <= c for (_, b), (c, _) in zip(got, got[1:]))


def test_no_caption_without_time_at_the_end():
    ws = [{"text": t, "start": s, "end": e, "confidence": .9, "timing": "word"}
          for t, s, e in (("one", 0, .5), ("two", .5, 2.0))]
    doc = edit.from_transcript({"segments": [{"start": 0, "end": 2, "language": "en", "words": ws}]},
                               "1", cuts.whole(2.0))
    options, base = (Grouping(), "original", True), {"id": 1, "text": "", "start": None, "end": None}
    doc = edit.apply(doc, {**base, "type": "insert", "where": "after", "text": "bhai"}, options, 2.0)
    doc = edit.apply(doc, {**base, "type": "split", "id": 2}, options, 2.0)
    got = spans(captions.to_srt(edit.view(doc, options)))
    assert all(b - a >= .05 for a, b in got) and got[-1][1] <= 2 and got[0][1] <= got[1][0]


def test_unrelated_script_is_refused():
    heard = "हर एक class में एक बंदा होता है and then he started scrolling मेरा भी एक दोस्त था".split()
    segments = [{"start": 0, "end": 20, "language": "hi", "text": "", "words": [
        {"text": t, "start": float(i), "end": i + .8, "confidence": .9, "timing": "word"} for i, t in enumerate(heard)]}]
    transcript = {"segments": segments, "pieces": [[0, 8, "hi"], [8, 13, "en"], [13, 20, "hi"]]}
    text = "Wash the rice and lentils three times and then he started scrolling before you boil water with turmeric salt cumin ghee tomatoes onions garlic"
    with pytest.raises(align.ScriptError):
        align.run(FakeEngine(), np.zeros(20 * 16000, np.int16), text, transcript, lambda f: None, threading.Event())


@pytest.mark.parametrize("hindi,roman", [("आपने", "aapne"), ("सवाल", "sawal"), ("जवाब", "jawab"),
                                         ("समस्या", "samasya"), ("कीजिए", "kijiye"), ("राज्य", "rajya")])
def test_common_words_in_roman(hindi, roman):
    assert script.display(hindi, "roman")[0] == roman


def test_audio_history_outlives_the_undo_limit(monkeypatch):
    monkeypatch.setattr(edit, "HISTORY", 3)
    from .test_edit import DEVANAGARI, do, project
    doc = do(project(), "cut", start=20, end=21)
    for i in range(6):
        doc = do(doc, "text", DEVANAGARI, id=1, text=f"x{i}")
    assert [s["label"] for s in edit.history(doc) if s["audio"]] == ["Delete audio: 0:20.00 to 0:21.00 (1.00 s)"]


def test_words_list_is_changed_one_word_at_a_time(client):
    for text in ("Zerodha", "Koramangala"):  # two windows that never saw each other's word
        client.post("/api/vocabulary", json={"kind": "name", "text": text, "heard": []})
    client.post("/api/vocabulary/remove", json={"text": "Zerodha"})
    assert [e["text"] for e in client.get("/api/vocabulary").json()["entries"]] == ["Koramangala"]


def test_model_sizes_include_the_helper_model():
    assert all(m["size"] == sum(models.FILES[p][1] for p in models.parts(m["id"]))
               for m in models.describe()["models"])


def test_a_second_start_finds_the_running_copy(tmp_path, monkeypatch):
    import uvicorn
    from captioner import __main__ as start
    port = start.free_port(18765)
    server = uvicorn.Server(uvicorn.Config(create_app(jobs_module.Jobs(lambda m: FakeEngine())), port=port,
                                           log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        pass
    try:
        assert start.running(port) == f"http://127.0.0.1:{port}"
        monkeypatch.setattr(start, "DATA_DIR", tmp_path)  # another folder: another app
        assert start.running(port) is None
    finally:
        server.should_exit = True
        thread.join()


def test_an_address_always_gives_the_same_sound(client, tmp_path):
    """The browser keeps sounds by address, so a late request must not get a newer sound."""
    url, job = finished(client, tmp_path)
    version = client.get(url + "/captions").json()["version"]
    cut = op(client, url, version, "cut", start=.1, end=.5).json()
    sound = f"/audio?v={cut['audio']['v']}"
    assert len(samples(client, url + sound)) == 2.6 * 16000
    op(client, url, cut["version"], "undo")
    assert len(samples(client, url + sound)) == 2.6 * 16000
    assert len(samples(client, url + "/audio?v=whole")) == 3 * 16000
    assert client.get(url + "/audio?v=000000000000").status_code == 404
    assert client.get(url + "/peaks?v=../job").status_code == 404
