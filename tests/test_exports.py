"""The finished files belong together, and mistakes in them are found."""
import json
import subprocess
import time

import numpy as np
import pytest

from captioner import captions, cuts, exports, media
from captioner import jobs as jobs_module

from .test_app import client, finished, make, op, samples  # noqa: F401
from .test_review import reopen, spans
from .test_takes import record

SR = 16000


def export(client, url, view="mode=original", **more):
    version = client.get(f"{url}/captions?{view}").json()["version"]
    answer = client.post(f"{url}/export?{view}", json={"version": version, **more})
    assert answer.status_code == 200, answer.text
    for _ in range(300):
        now = client.get(url + "/export").json()
        if now["status"] != "making":
            assert now["status"] == "done", now
            return now
        time.sleep(.03)
    raise AssertionError(now)


def get(client, url, made, kind):
    answer = client.get(f"{url}/export/{made['id']}/{kind}")
    assert answer.status_code == 200
    return answer.content


def noise(tmp_path, client, seconds=12, channels=2, name="voice.wav"):
    """Speech-like noise: every moment is different, so any shift can be measured."""
    rng, rate = np.random.default_rng(3), 44100
    t = np.arange(int(seconds * rate)) / rate
    sound = rng.normal(0, 4000, (len(t), channels)) * (.6 + .4 * np.sin(2 * np.pi * 3 * t))[:, None]
    raw, path = tmp_path / "n.raw", tmp_path / name
    raw.write_bytes(sound.clip(-32000, 32000).astype("<i2").tobytes())
    subprocess.run([media.ffmpeg_path(), "-loglevel", "error", "-y", "-f", "s16le", "-ar", str(rate), "-ac",
                    str(channels), "-i", raw, path], check=True)
    return path.read_bytes()


def project(client, tmp_path, **more):
    from .test_app import begin, send, wait
    job = wait(client, send(client, noise(tmp_path, client, **more), "मेरा reel.wav"), "ready")
    begin(client, job)
    wait(client, job, "done")
    return f"/api/files/{job['id']}", job


def edited(client, tmp_path):
    """A cut, a new recording and a rejected one."""
    url, job = project(client, tmp_path)
    voice = noise(tmp_path, client, 1.5, 1, "t.ogg")
    record(client, url, voice)
    kept = record(client, url, voice)
    now = client.get(url + "/captions").json()
    now = op(client, url, now["version"], "cut", start=6, end=7.5).json()
    now = op(client, url, now["version"], "take", start=2, end=3, take=kept["id"], use_start=0, use_end=1.4)
    assert now.status_code == 200, now.text
    return url, job, now.json()


def failed(made):
    return [c for c in made["checks"] if not c["ok"]]


def test_all_files_come_from_the_edited_timeline(client, tmp_path):
    url, job, now = edited(client, tmp_path)
    made = export(client, url, audio=["m4a", "mp3"])
    assert not failed(made) and made["length"] == pytest.approx(10.9) and made["current"]
    names = [f["name"] for f in made["files"]]
    assert names == ["मेरा reel-final.m4a", "मेरा reel-final.mp3", "मेरा reel-final.srt", "मेरा reel-final.words.json"]
    assert {"M4A: deleted parts", "M4A: re-recorded parts", "MP3: in step with the captions"} <= {c["name"] for c in made["checks"]}
    timeline = samples(client, url + "/audio")
    for kind in ("m4a", "mp3"):
        (tmp_path / kind).write_bytes(get(client, url, made, kind))
        assert media.channels_of(tmp_path / kind) == 2
        media.extract_audio(tmp_path / kind, tmp_path / "back.pcm")
        back = np.fromfile(tmp_path / "back.pcm", "<i2")
        assert abs(len(back) - len(timeline)) < .1 * SR
        for at in (.1, 1.9, 2.5, 3.5, 6.5, 9.8):  # measured here again, on its own
            moved, alike = media.shift_between(timeline, back, int(at * SR))
            assert abs(moved) < .003 and alike > .6, (kind, at)
    srt = get(client, url, made, "srt").decode("utf-8")
    assert "आज stock" in srt and spans(srt)[-1][1] <= made["length"]
    assert srt == client.get(url + "/srt?mode=original").content.decode("utf-8")
    data = json.loads(get(client, url, made, "json"))
    assert data["duration"] == pytest.approx(10.9) and data["export"]["revision"] == now["version"]
    assert [p["from"] for p in data["audio_parts"]] == ["original", "new_recording", "original", "original"]
    assert data["deleted_parts"][-1] == {"original_start": 6, "original_end": 7.5}
    assert any(w["new_recording"] for w in data["words"])
    listed = [i for c in data["captions"] for i in c["words"]]
    assert listed == [w["id"] for w in data["words"]]
    left = [p.name for p in (jobs_module.DATA_DIR / job["id"]).glob("*") if p.name.startswith(("export", "making"))]
    assert left == [f"export-{made['id']}"]


def test_full_quality_is_kept(client, tmp_path):
    """Sounds above 8 kHz are not in the copy for the speech model, but are in the export."""
    url, _, _ = edited(client, tmp_path)
    (tmp_path / "x.m4a").write_bytes(get(client, url, export(client, url, kbps=256), "m4a"))
    media.extract_audio(tmp_path / "x.m4a", tmp_path / "x.pcm", 48000)
    power = np.abs(np.fft.rfft(np.fromfile(tmp_path / "x.pcm", "<i2")[48000:96000].astype(float))) ** 2
    assert power[9000:14000].mean() > .2 * power[1000:7000].mean()


def test_mono_stays_mono(client, tmp_path):
    url, _ = project(client, tmp_path, channels=1, seconds=3)
    made = export(client, url)
    assert made["files"][0]["channels"] == 1
    (tmp_path / "x.m4a").write_bytes(get(client, url, made, "m4a"))
    assert media.channels_of(tmp_path / "x.m4a") == 1


def test_corrections_and_scripts_reach_the_files(client, tmp_path):
    url, _ = finished(client, tmp_path)
    now = client.get(url + "/captions?mode=original").json()
    op(client, url, now["version"], "text", id=1, text="«stocks»,", view="mode=original")
    made = export(client, url)
    assert "आज «stocks»," in get(client, url, made, "srt").decode("utf-8")
    word = json.loads(get(client, url, made, "json"))["words"][1]
    assert (word["text"], word["recognised_text"], word["corrected"]) == ("«stocks»,", "stock", ["text"])
    assert "aaj" in get(client, url, export(client, url, "mode=roman"), "srt").decode("utf-8")
    assert not client.get(url + "/export").json()["checks"][0]["name"].startswith("MP3")
    now = client.get(url + "/captions").json()
    op(client, url, now["version"], "delete", id=1)
    assert client.get(url + "/export").json()["current"] is False  # the files are older than the project
    assert "stocks" not in get(client, url, export(client, url), "srt").decode("utf-8")


def test_typed_words_of_a_new_recording_are_not_called_recognised(client, tmp_path):
    from .test_takes import ready
    url, _ = finished(client, tmp_path)
    found = record(client, url, make(tmp_path / "t.webm", source="sine=frequency=200:duration=1.5"))
    client.post(f"{url}/takes/{found['id']}?mode=original", json={"text": "आज bazaar"})
    ready(client, url, found["id"])
    now = client.get(url + "/captions").json()
    assert op(client, url, now["version"], "take", start=1.5, end=2.5, take=found["id"]).status_code == 200
    words = json.loads(get(client, url, export(client, url, audio=[]), "json"))["words"][-2:]
    assert [(w["text"], w["recognised_text"], w["corrected"]) for w in words] == [("आज", "आज", []), ("bazaar", None, ["text"])]


def test_refusals_and_reopening(client, tmp_path):
    url, _ = finished(client, tmp_path)
    assert client.post(url + "/export", json={"version": "old"}).status_code == 409
    made = export(client, url, audio=[], json_data=False)
    assert [f["kind"] for f in made["files"]] == ["srt"]
    assert client.get(f"{url}/export/{'0' * 12}/srt").status_code == 404
    assert client.get(f"{url}/export/{made['id']}/mp3").status_code == 404
    with reopen() as c:
        assert c.get(url + "/export").json()["id"] == made["id"]


def test_a_failed_or_stopped_export_keeps_the_last_one(client, tmp_path, monkeypatch):
    url, job = finished(client, tmp_path)
    good = export(client, url)
    encode = media.encode

    def broken(*_):
        raise media.MediaError("no encoder")
    monkeypatch.setattr(media, "encode", broken)
    client.post(url + "/export", json={"version": good["revision"]})
    time.sleep(.5)
    assert client.get(url + "/export").json() == {**client.get(url + "/export").json(), "status": "error", "error": "no encoder"}
    assert get(client, url, good, "m4a")

    def slow(parts, *more):
        return encode((time.sleep(.3) or p for p in [np.zeros((100, 1), "<i2")] * 50), *more)
    monkeypatch.setattr(media, "encode", slow)
    client.post(url + "/export", json={"version": good["revision"]})
    assert client.post(url + "/export", json={"version": good["revision"]}).status_code == 409
    client.delete(url + "/export")
    for _ in range(100):
        if client.get(url + "/export").json()["status"] != "making":
            break
        time.sleep(.03)
    assert client.get(url + "/export").json()["id"] == good["id"]
    assert not list((jobs_module.DATA_DIR / job["id"]).glob("making-*"))


def snap(lines, **more):
    words = [{"id": n, "start": a, "end": b} for n, (a, b, _) in enumerate(lines)]
    return {"captions": [{"start": a, "end": b, "lines": [t], "words": [w]} for (a, b, t), w in zip(lines, words)],
            "words": words, "speech": "spoken", "clips": cuts.whole(10), **more}


def test_the_checks_find_real_mistakes():
    def names(s, srt=None, length=10):
        return {c["name"].split(": ")[1] for c in exports.check_captions(srt or captions.to_srt(s["captions"]), s, length)
                if not c["ok"]}
    good = snap([(0, 1, "आज"), (1, 2, "stock")])
    assert names(good) == set()
    assert names(good, length=1.5) >= {"inside the audio"}
    assert "overlaps" in names(snap([(0, 1.5, "a"), (1, 2, "b")]))
    assert "times" in names(snap([(1, 1, "a")]))
    assert "text" in names(good, captions.to_srt(good["captions"]).replace("stock", "stok"))
    assert "numbers and format" in names(good, captions.to_srt(good["captions"]).replace("2\n00", "3\n00", 1))
    late = snap([(0, 1, "a"), (1, 2, "b")])
    late["words"][1].update(start=5, end=6)  # an old time for a word
    assert "match the words" in names(late)
    gone = snap([(0, 1, "a"), (1, 2, "b")])
    gone["words"] = gone["words"][:1]  # a deleted word is still in a caption
    assert "match the words" in names(gone)


@pytest.mark.parametrize("wrong", ["moved", "uncut", "short"])
def test_wrong_audio_is_noticed(tmp_path, wrong):
    sound = (np.random.default_rng(1).normal(0, 3000, 12 * SR)).astype("<i2")
    clips = cuts.remove(cuts.whole(12), 5, 7)
    right = np.concatenate([sound[:5 * SR], sound[7 * SR:]])
    file = {"moved": np.concatenate([np.zeros(800, "<i2"), right]), "uncut": sound, "short": right[:9 * SR]}[wrong]
    raw = tmp_path / "f.raw"
    raw.write_bytes(file.tobytes())
    media.wrap_as_wav(raw, tmp_path / "f.wav")
    s = snap([(0, 1, "a")], clips=clips, sound=right)
    bad = [c for c in exports.Exports._listen(s, tmp_path / "f.wav", tmp_path / "c.pcm", "M4A", 10)["checks"] if not c["ok"]]
    assert bad
    raw.write_bytes(right.tobytes())
    media.wrap_as_wav(raw, tmp_path / "f.wav")
    assert all(c["ok"] for c in exports.Exports._listen(s, tmp_path / "f.wav", tmp_path / "c.pcm", "M4A", 10)["checks"])
