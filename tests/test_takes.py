"""Re-recording one line and putting it into the sound."""
import json
import random
import threading
import time

import numpy as np
import pytest

from captioner import cuts, edit, media
from captioner import jobs as jobs_module
from captioner.engines import RawSegment, RawWord

from .test_app import FakeEngine, client, finished, make, op, samples  # noqa: F401
from .test_edit import DEVANAGARI, LENGTH, ROMAN, content, do, lines, project

SR = 16000


def take(*words, start=.5, step=.3, language="hi"):
    return [{"text": " ".join(words), "start": start, "end": start + step * len(words), "language": language,
             "words": [{"text": w, "start": round(start + i * step, 3), "end": round(start + i * step + .25, 3),
                        "confidence": .9, "timing": "word"} for i, w in enumerate(words)]}]


def put(doc, a, b, lasts, *words, options=DEVANAGARI, **more):
    return do(doc, "take", options, **{"start": a, "end": b, "take": "t1", "use_start": .4, "use_end": .4 + lasts,
                                       "duration": 30, "gain": 1.0, "fade": 20, "segments": take(*words), **more})


@pytest.mark.parametrize("lasts", [1.0, 3.7])
def test_shorter_and_longer_takes_move_what_follows(lasts):
    doc = project()
    line = edit.view(doc, DEVANAGARI)[1]
    a, b = line["words"][0]["start"], line["words"][-1]["end"]
    gone = {w["id"] for w in line["words"]}
    new = put(doc, a, b, lasts, "नया", "line", "है")
    by = round(lasts - (b - a), 3)
    assert cuts.length(new["clips"]) == pytest.approx(LENGTH + by)
    old = {w["id"]: w for w in doc["words"]}
    for w in new["words"]:
        assert w["id"] not in gone  # never the old words for the new sound
        if w["id"] in old:
            moved = by if old[w["id"]]["start"] >= b else 0
            assert w == {**old[w["id"]], "start": round(old[w["id"]]["start"] + moved, 3),
                         "end": round(old[w["id"]]["end"] + moved, 3)}
    fresh = [w for w in new["words"] if w.get("take")]
    assert [w["text"] for w in fresh] == ["नया", "line", "है"] and fresh[0]["start"] == pytest.approx(a + .1)
    before, after = lines(doc), lines(new)
    assert after[:1] == before[:1] and after[2:] == before[2:] and after[1] == "नया line है"
    assert all(w["unsure"] for c in edit.view(new, DEVANAGARI) for w in c["words"] if w.get("take"))
    assert content(do(new, "undo")) == content(doc)
    assert content(do(do(new, "undo"), "redo")) == content(new)


def test_marking_the_new_line_as_right():
    doc = put(project(), .8, 2.0, 1.0, "Hello", "दोस्त")
    first = next(w["id"] for w in doc["words"] if w.get("take"))
    doc = do(doc, "approve", id=first)
    assert not any(w["unsure"] for c in edit.view(doc, DEVANAGARI) for w in c["words"] if w.get("take"))


def test_part_of_a_caption_and_scripts():
    doc = project()
    w = doc["words"]
    new = put(doc, w[1]["start"], w[2]["end"], .9, "भाई", "gaya")
    assert " ".join(lines(new)).startswith("मेरा भाई गया to a kirana store")
    assert "bhai" in " ".join(lines(new, ROMAN)) and "store" in " ".join(lines(new, ROMAN))


def test_a_take_without_words_and_bad_requests():
    doc = project()
    new = put(doc, 0, 1.2, 1.0, segments=[])
    assert not any(w.get("take") for w in new["words"]) and "मेरा" not in " ".join(lines(new))
    for b, more in ((2, {"use_end": 31}), (2, {"use_start": 1, "use_end": 1.05}), (1, {})):
        with pytest.raises(edit.EditError):
            put(doc, 1, b, 1, **more)


def test_random_takes_and_cuts_stay_exact():
    """Each untouched word stays on its own sound, and everything can be undone and redone."""
    for seed in range(25):
        rng, doc = random.Random(seed), project()
        first, steps = {w["id"]: w["start"] for w in doc["words"]}, []
        steps.append(content(doc))
        for n in range(12):
            total = cuts.length(doc["clips"])
            a = round(rng.uniform(0, min(total, 12)), 3)
            b = round(min(total, a + rng.uniform(.05, 2)), 3)
            if rng.random() < .6:
                doc = put(doc, a, b, round(rng.uniform(.2, 3), 3), *["नमस्ते", "world"][:rng.randint(1, 2)],
                          take=f"t{n}")
            elif rng.random() < .5:
                doc = do(doc, "cut", start=a, end=b)
            else:
                doc = do(doc, "split", id=edit.view(doc, DEVANAGARI)[0]["words"][-1]["id"]) \
                    if len(edit.view(doc, DEVANAGARI)[0]["words"]) > 1 else doc
            if content(doc) != steps[-1]:
                steps.append(content(doc))
            total = cuts.length(doc["clips"])
            starts = [w["start"] for w in doc["words"]]
            assert starts == sorted(starts)
            assert sorted(i for g in doc["groups"] for i in g["ids"]) == sorted(w["id"] for w in doc["words"])
            ends = [c["end"] for c in edit.view(doc, DEVANAGARI)]
            assert not ends or max(ends) <= total + 1e-6
            for w in doc["words"]:
                if w["id"] in first and not w.get("clipped") and w["end"] - w["start"] == pytest.approx(.35):
                    at = 0
                    for clip in doc["clips"]:
                        lasts = (clip[1] - clip[0]) / SR
                        if at <= w["start"] + 1e-6 < at + lasts:
                            assert cuts.source(clip) is None
                            assert clip[0] / SR + w["start"] - at == pytest.approx(first[w["id"]], abs=2e-5)
                            break
                        at += lasts
        for want in steps[-2::-1]:
            doc = do(doc, "undo")
            assert content(doc) == want
        for want in steps[1:]:
            doc = do(doc, "redo")
            assert content(doc) == want
        json.dumps(doc)


def test_text_made_from_the_original_gets_the_words_of_the_take():
    words = [{"text": str(i), "start": float(i), "end": i + .5, "confidence": .9, "timing": "word"} for i in range(8)]
    transcript = {"segments": [{"start": 0, "end": 8, "language": "hi", "text": "", "words": words}],
                  "pieces": [[0, 8, "hi"]]}
    clips = cuts.replace(cuts.whole(8), 2, 4, [int(.4 * SR), int(1.4 * SR), {"take": "t1", "gain": 1, "fade": 20}])
    out = cuts.cut_transcript(transcript, clips, 8 * SR, {"t1": {"segments": take("new", "line", language="en"),
                                                                "pieces": [[.3, 1.5, "en"]]}})
    got = [(w["text"], w["start"]) for s in out["segments"] for w in s["words"]]
    assert got == [("0", 0), ("1", 1), ("new", 2.1), ("line", 2.4), ("4", 3), ("5", 4), ("6", 5), ("7", 6)]
    assert out["pieces"] == [[0, 2, "hi"], [2, 3, "en"], [3, 7, "hi"]]
    items = [[0, 1.5, "one"], [2, 4, "two"], [4, 5, "three"]]  # English lines
    assert cuts.follow(items, cuts.whole(8), clips) == [[0, 1.5, "one"], [3, 4, "three"]]
    assert cuts.follow([[2, 3, "new"]], clips, cuts.remove(clips, 0, 1)) == [[1, 2, "new"]]


# ---------------------------------------------------------------- the sound
def wav(path, data):
    path.parent.mkdir(exist_ok=True)
    raw = path.with_suffix(".raw")
    raw.write_bytes(np.asarray(data).round().astype("<i2").tobytes())
    media.wrap_as_wav(raw, path)


def tone(seconds, level, hertz=200, phase=0):
    return level * np.sin(2 * np.pi * hertz * np.arange(int(seconds * SR)) / SR + phase)


@pytest.mark.parametrize("fade", [5, 20, 80])
def test_joins_have_no_clicks_or_gaps(tmp_path, fade):
    wav(tmp_path / "audio.wav", tone(6, 8000))
    wav(tmp_path / "takes" / "t1.wav", tone(3, 8000, phase=2))
    clips = cuts.replace(cuts.whole(6), 2, 3, [SR // 2, SR * 2, {"take": "t1", "gain": 1.0, "fade": fade}])
    media.render(tmp_path / "audio.wav", clips, tmp_path / "out.wav", tmp_path / "takes")
    out = np.array(media.open_audio(tmp_path / "out.wav")).astype(int)
    assert len(out) == round(6.5 * SR)
    natural = 8000 * 2 * np.pi * 200 / SR
    assert np.abs(np.diff(out[100:-100])).max() < natural * 1.35  # a click would be a jump
    half = fade * SR // 2000
    assert (out[:2 * SR - half] == np.array(media.open_audio(tmp_path / "audio.wav"))[:2 * SR - half]).all()
    a, b = 2 * SR + half, round(3.5 * SR) - half
    assert (out[a:b] == np.array(media.open_audio(tmp_path / "takes" / "t1.wav"))[a - 2 * SR + SR // 2:b - 2 * SR + SR // 2]).all()


def test_volume_matching_never_distorts():
    quiet, loud = tone(2, 1500), tone(2, 6000)
    assert media.matching_gain(quiet, loud) == pytest.approx(4, abs=.05)
    assert media.matching_gain(loud, quiet) == pytest.approx(.25, abs=.01)
    peaky = tone(2, 3000)
    peaky[1000] = 30000
    assert 30000 * media.matching_gain(peaky, tone(2, 12000)) <= 32767 * .971
    assert media.matching_gain(loud, np.zeros(SR)) == 1.0


def test_silence_around_the_voice_is_left_out():
    noise = np.random.default_rng(1).normal(0, 15, 4 * SR)
    noise[SR:int(2.5 * SR)] += tone(1.5, 5000)
    facts = media.examine(noise.astype(np.int16))
    assert facts["from"] == pytest.approx(.9, abs=.03) and facts["to"] == pytest.approx(2.65, abs=.03)
    assert not facts["silent"] and not facts["too_loud"]
    assert not media.examine(tone(1.5, 5000).astype(np.int16))["silent"]  # no pause at all
    assert media.examine(np.zeros(SR, np.int16))["silent"]
    assert media.examine((tone(1, 60000)).clip(-32768, 32767).astype(np.int16))["too_loud"]


# ---------------------------------------------------------------- the whole way through the app
def record(client, url, data, language="mixed"):
    answer = client.post(f"{url}/takes?language={language}", content=data, headers={"X-Replaces": "old"})
    assert answer.status_code == 200, answer.text
    return ready(client, url, answer.json()["id"])


def ready(client, url, name):
    for _ in range(100):
        found = next(t for t in client.get(url + "/takes?mode=original").json()["takes"] if t["id"] == name)
        if found["status"] not in ("waiting", "reading"):
            return found
        time.sleep(.03)
    raise AssertionError(found)


def test_record_reject_keep_undo_and_reopen(client, tmp_path):
    url, job = finished(client, tmp_path)
    original = samples(client, url + "/audio?original=1")
    voice = make(tmp_path / "t.webm", source="sine=frequency=200:duration=1.5")
    first, second = record(client, url, voice), record(client, url, voice)
    assert first["text"] == "आज stock" and first["state"] == "open" and first["number"] == 1
    assert client.post(f"{url}/takes/{first['id']}", json={"rejected": True}).status_code == 200
    assert (samples(client, url + "/audio") == original).all()  # nothing changed yet
    place = f"start=.1&end=.5&take={second['id']}"
    assert client.get(f"{url}/takes/{second['id']}/preview?{place}").content[:4] == b"RIFF"
    now = client.get(url + "/captions").json()
    done = op(client, url, now["version"], "take", start=.1, end=.5, take=second["id"], use_start=0, use_end=1.2)
    assert done.status_code == 200, done.text
    done = done.json()
    assert done["audio"]["length"] == pytest.approx(3.8, abs=.01) and "Re-record" in done["undo"]
    assert len(samples(client, url + "/audio")) == round(done["audio"]["length"] * SR)
    assert [t["state"] for t in client.get(url + "/takes").json()["takes"]] == ["rejected", "used"]
    undone = op(client, url, done["version"], "undo").json()
    assert (samples(client, url + "/audio") == original).all() and undone["audio"] is None
    assert client.get(url + "/takes").json()["takes"][1]["state"] == "undone"
    op(client, url, undone["version"], "redo")
    assert (samples(client, url + "/audio?original=1") == original).all()
    from .test_review import reopen
    with reopen() as c:
        assert c.get(url + "/captions").json()["audio"] == done["audio"]
        assert [t["state"] for t in c.get(url + "/takes").json()["takes"]] == ["rejected", "used"]


def test_typed_words_replace_what_was_heard(client, tmp_path):
    url, job = finished(client, tmp_path)
    found = record(client, url, make(tmp_path / "t.webm", source="sine=frequency=200:duration=1.5"))
    client.post(f"{url}/takes/{found['id']}?mode=roman", json={"text": "aaj share bazaar"})
    found = ready(client, url, found["id"])
    assert found["text"] == "आज share bazaar"  # the untouched word keeps its Hindi letters
    assert client.post(f"{url}/takes/{found['id']}", json={"text": "  "}).status_code == 422


def test_without_a_speech_model_words_can_be_typed(client, tmp_path, monkeypatch):
    url, job = finished(client, tmp_path)
    monkeypatch.setattr(jobs_module.models, "is_downloaded", lambda m: False)
    found = record(client, url, make(tmp_path / "t.webm", source="sine=frequency=200:duration=1.5"))
    assert found["status"] == "unread" and "Type" in found["error"]
    client.post(f"{url}/takes/{found['id']}", json={"text": "नया line"})
    found = ready(client, url, found["id"])
    assert found["text"] == "नया line" and found["unsure"] == ["नया", "line"]  # a guess, and marked


def test_unusable_recordings(client, tmp_path):
    url, job = finished(client, tmp_path)
    assert client.post(url + "/takes", content=b"").status_code == 422
    assert client.post(url + "/takes", content=b"not sound").status_code == 422
    silent = record(client, url, make(tmp_path / "s.webm", source="anullsrc=r=16000:cl=mono:d=1"))
    assert silent["silent"] and "No voice" in silent["error"]
    assert len(client.get(url + "/takes").json()["takes"]) == 1
    assert len(list((jobs_module.DATA_DIR / job["id"] / "takes").iterdir())) == 2


def test_transcribing_again_and_scripts_know_the_take(client, tmp_path):
    from .test_app import begin, wait
    url, job = finished(client, tmp_path)
    found = record(client, url, make(tmp_path / "t.webm", source="sine=frequency=200:duration=1.5"))
    client.post(f"{url}/takes/{found['id']}", json={"text": "naya"})
    ready(client, url, found["id"])
    version = client.get(url + "/captions").json()["version"]
    assert op(client, url, version, "take", start=1.5, end=2.5, take=found["id"]).status_code == 200
    begin(client, job)
    wait(client, job, "done")
    text = " ".join(" ".join(c["lines"]) for c in client.get(url + "/captions?mode=original").json()["captions"])
    assert text == "आज stock naya"
