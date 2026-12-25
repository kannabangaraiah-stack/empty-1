import json
import random

import pytest

from captioner import cuts, edit, vocabulary
from captioner.captions import Grouping, to_srt

DEVANAGARI, ROMAN = ((Grouping(), mode, True) for mode in ("devanagari", "roman"))
LENGTH = 60.0


def project(text="मेरा दोस्त went to a kirana store, phone निकाला pay करने के लिए, and then he started scrolling."):
    words = [{"text": t, "start": round(i * .4, 3), "end": round(i * .4 + .35, 3), "confidence": .9,
              "timing": "word"} for i, t in enumerate(text.split())]
    return edit.from_transcript({"segments": [{"start": 0, "end": 20, "language": "hi", "words": words}]}, "1", cuts.whole(LENGTH))


def do(doc, type, options=DEVANAGARI, **more):
    op = {"id": -1, "text": "", "where": "after", "to": "next", "start": None, "end": None, "by": 0, "items": []}
    return edit.apply(doc, {**op, "type": type, **more}, options, LENGTH)


def lines(doc, options=DEVANAGARI):
    return [" ".join(w["display"] for w in c["words"]) for c in edit.view(doc, options)]


def times(doc):
    return {w["id"]: (w["start"], w["end"]) for w in doc["words"]}


def content(doc):
    return doc["words"], doc["groups"], doc["manual"], doc["basis"], doc["clips"]


def test_correcting_a_word_keeps_its_time_and_the_original():
    doc = project()
    new = do(doc, "text", id=5, text="grocery")
    assert new["words"][5]["text"] == "grocery" and new["words"][5]["was"] == "kirana"
    assert times(new) == times(doc) and doc["words"][5]["text"] == "kirana"
    assert edit.view(new, DEVANAGARI)[1]["words"] and "text" in edit.edited(new["words"][5])
    assert do(new, "restore", id=5)["words"] == doc["words"]
    assert do(doc, "text", id=5, text=" kirana ") is doc  # nothing changed, nothing to undo


def test_roman_spelling_keeps_the_hindi_word():
    doc = do(project(), "text", ROMAN, id=1, text="dosst")
    assert "dosst" in lines(doc, ROMAN)[0] and "दोस्त" in lines(doc)[0]
    # a different word is a correction, and shows in both
    doc = do(doc, "text", ROMAN, id=1, text="bhai")
    assert "bhai" in lines(doc, ROMAN)[0] and "दोस्त" not in lines(doc)[0]
    assert doc["words"][1]["was"] == "दोस्त"


def test_split_merge_and_move_never_touch_words():
    doc = project()
    before = lines(doc)
    first = edit.view(doc, DEVANAGARI)[0]["words"]
    cut = do(doc, "split", id=first[2]["id"])
    assert lines(cut)[:2] == [" ".join(w["display"] for w in p) for p in (first[:2], first[2:])]
    assert lines(cut)[2:] == before[1:]
    assert lines(do(cut, "merge", id=0)) == before
    assert lines(do(cut, "merge", id=first[2]["id"], to="previous")) == before
    moved = do(cut, "move", id=first[1]["id"])
    assert lines(moved)[:2] == [first[0]["display"], " ".join(w["display"] for w in first[1:])]
    assert lines(do(moved, "move", id=first[1]["id"], to="previous")) == lines(cut)
    for d in (cut, moved):
        assert d["words"] == doc["words"]
    with pytest.raises(edit.EditError):
        do(doc, "merge", id=0, to="previous")


def test_add_and_delete():
    doc = project()
    new = do(doc, "insert", id=1, text="Rahul bhai")
    assert [w["text"] for w in new["words"][:5]] == ["मेरा", "दोस्त", "Rahul", "bhai", "went"]
    assert all(w["timing"] == "estimate" for w in new["words"][2:4])
    starts = [w["start"] for w in new["words"]]
    assert starts == sorted(starts)
    assert content(do(do(new, "delete", id=new["words"][2]["id"]), "delete", id=new["words"][3]["id"]))[0] == doc["words"]
    assert do(doc, "insert", id=0, where="before", text="Hi")["words"][0]["text"] == "Hi"


def test_word_times():
    doc = project()
    new = do(doc, "shift", id=3, by=.05)
    assert times(new)[3] == (1.25, 1.6) and new["words"][3]["timing"] == "manual"
    assert do(new, "shift", id=3, by=-.05)["words"] == doc["words"]  # back where it was: no mark
    with pytest.raises(edit.EditError, match="next word"):
        do(doc, "time", id=3, start=1.9, end=2.2)
    with pytest.raises(edit.EditError, match="after the start"):
        do(doc, "time", id=3, start=1.3, end=1.3)
    with pytest.raises(edit.EditError, match="outside"):
        do(doc, "time", id=17, end=61)


def test_caption_times():
    doc = project()
    second = edit.view(doc, DEVANAGARI)[1]
    new = do(doc, "bounds", id=0, end=second["start"] + .2)  # pushes the next one along
    caps = edit.view(new, DEVANAGARI)
    assert caps[0]["end"] == caps[1]["start"] == pytest.approx(second["start"] + .2)
    assert new["words"] == doc["words"]
    new = do(new, "bounds", id=second["words"][0]["id"], start=second["start"] - .1)
    caps = edit.view(new, DEVANAGARI)
    assert caps[0]["end"] == caps[1]["start"] == pytest.approx(second["start"] - .1)
    with pytest.raises(edit.EditError):
        do(doc, "bounds", id=0, end=30)


def test_words_without_times():
    doc = edit.from_transcript({"segments": [{"start": 1, "end": 5, "language": "hi", "words": [
        {"text": t, "start": None, "end": None, "confidence": None, "timing": "missing"}
        for t in "one two three four".split()]}]}, "1")
    with pytest.raises(edit.EditError, match="no time yet"):
        do(doc, "split", id=2)
    with pytest.raises(edit.EditError, match="both"):
        do(doc, "time", id=2, start=3)
    new = do(do(doc, "time", id=2, start=3, end=3.4), "split", id=2)
    assert [(c["start"], c["end"]) for c in edit.view(new, DEVANAGARI)] == [(1, 3), (3, 5)]
    assert do(doc, "insert", id=1, text="new")["words"][2]["start"] is None  # no invented time


def test_hand_arranged_captions_survive_other_settings():
    doc = do(project(), "split", id=1)
    small = (Grouping(line_chars=10, lines=1), "roman", True)
    assert len(edit.view(doc, small)) == len(edit.view(doc, DEVANAGARI))
    assert any(c["long"] for c in edit.view(doc, small))
    assert lines(do(doc, "regroup")) == lines(project())
    # a corrected word alone does not freeze the arrangement
    doc = do(project(), "text", id=1, text="भाई")
    assert len(edit.view(doc, small)) > len(edit.view(doc, DEVANAGARI))


def test_random_edits_undo_and_redo_exactly():
    """Every step back and forward gives the same project, also when saved in between."""
    for seed in range(60):
        rng, doc = random.Random(seed), project()
        states, tries = [content(doc)], 0
        while len(states) < 25 and tries < 200:
            tries += 1
            word = rng.choice(doc["words"])
            kind = rng.choice(["text", "delete", "insert", "shift", "split", "merge", "move", "bounds", "regroup", "restore", "time", "cut", "cut"])
            options = rng.choice([DEVANAGARI, ROMAN, (Grouping(12, 1), "original", True)])
            at = word["start"]
            try:
                new = do(doc, kind, options, id=word["id"], text=rng.choice(["naya", "दो शब्द", "x,"]),
                         where=rng.choice(["before", "after"]), to=rng.choice(["next", "previous"]),
                         by=rng.choice([-.05, .05, .3]), start=round(at + rng.uniform(-.2, .2), 3),
                         end=round(at + rng.uniform(.2, .8), 3))
            except edit.EditError:
                continue
            if new is doc:
                continue
            doc = json.loads(json.dumps(new))
            states.append(json.loads(json.dumps(content(doc))))
            ids = [w["id"] for w in doc["words"]]
            assert len(set(ids)) == len(ids)
            if doc["groups"]:
                assert [i for g in doc["groups"] for i in g["ids"]] == ids
            starts = [w["start"] for w in doc["words"]]
            assert starts == sorted(starts)
            assert all(0 <= w["start"] <= w["end"] <= cuts.length(doc["clips"]) + .11 for w in doc["words"])
            if len(doc["words"]) < 4:
                break
            for options in (DEVANAGARI, ROMAN):
                caps = edit.view(doc, options)
                assert [w["id"] for c in caps for w in c["words"]] == ids
                for a, b in zip(caps, caps[1:]):
                    assert a["start"] <= a["end"] <= b["start"], (seed, kind)
                to_srt(caps)
        same = lambda d, s: json.loads(json.dumps(content(d))) == json.loads(json.dumps(s))
        for state in states[-2::-1]:
            doc = do(doc, "undo")
            assert same(doc, state)
        for state in states[1:]:
            doc = do(doc, "redo")
            assert same(doc, state)
        with pytest.raises(edit.EditError):
            do(doc, "redo")


def entry(text, *heard):
    return {"kind": "name", "text": text, "heard": list(heard)}


def suggested(text, *entries, ignored=()):
    words = edit.view(project(text), DEVANAGARI)
    return [(s["now"], s["to"], s["text"]) for s in vocabulary.suggest([w for c in words for w in c["words"]], entries, ignored)]


def test_words_list_only_suggests():
    assert suggested("मैंने ज़ीरोधा, खोला", entry("Zerodha")) == [("ज़ीरोधा", "Zerodha", "Zerodha,")]
    assert suggested("I use zero dha now", entry("Zerodha")) == [("zero dha", "Zerodha", "Zerodha")]
    assert suggested("I use Zerodha now", entry("Zerodha")) == []
    assert suggested("I use one sec daily", entry("OneSec")) == [("one sec", "OneSec", "OneSec")]
    assert suggested("we live in Bangalore", entry("Bengaluru", "bangalore")) == [("Bangalore", "Bengaluru", "Bengaluru")]
    assert suggested("zero dha", entry("Zerodha"), ignored=["zero dha > Zerodha"]) == []
    assert suggested("a store in the city", entry("Opal"), entry("STILL"), entry("Nifty")) == []


def test_using_a_suggestion_keeps_real_times():
    doc = project("I use zero dha now")
    new = do(doc, "replace", items=[{"ids": [2, 3], "text": "Zerodha"}])
    word = new["words"][2]
    assert (word["text"], word["was"], word["start"], word["end"]) == ("Zerodha", "zero dha", .8, 1.55)
    assert do(new, "undo")["words"] == doc["words"]


def test_cut_moves_later_words_and_captions_exactly():
    doc = project()
    gone = doc["words"][4:6]  # "a kirana"
    a, b = gone[0]["start"], gone[1]["end"]
    new = do(doc, "cut", start=a, end=b)
    assert [w["id"] for w in new["words"]] == [w["id"] for w in doc["words"] if w not in gone]
    for w in new["words"]:
        old = doc["words"][w["id"]]
        by = b - a if old["start"] >= b else 0
        assert (w["start"], w["end"]) == (round(old["start"] - by, 3), round(old["end"] - by, 3))
        assert not w.get("clipped")
    assert cuts.length(new["clips"]) == pytest.approx(LENGTH - (b - a), abs=1e-9)
    assert content(do(new, "undo")) == content(doc)
    assert new["undo"][-1]["audio"] and "Delete audio" in new["undo"][-1]["label"]


def test_cut_through_a_word_marks_it():
    doc = project()
    w = doc["words"][3]  # 1.2 to 1.55
    new = do(doc, "cut", start=1.4, end=1.9)  # end of "to", most of "a"
    assert new["words"][3]["clipped"] and (new["words"][3]["start"], new["words"][3]["end"]) == (1.2, 1.4)
    assert new["words"][4]["clipped"] and (new["words"][4]["start"], new["words"][4]["end"]) == (1.4, 1.45)
    assert "clipped" not in do(new, "check", id=3)["words"][3]
    inside = do(doc, "cut", start=1.3, end=1.4)["words"][3]
    assert inside["clipped"] and (inside["start"], inside["end"]) == (1.2, 1.45)
    assert w == doc["words"][3]


def test_trims_and_refusals():
    doc = project()
    new = do(do(doc, "cut", start=0, end=.4, how="before"), "cut", start=6, end=LENGTH, how="after")
    assert new["words"][0]["start"] == 0 and cuts.length(new["clips"]) == 6
    assert edit.view(new, DEVANAGARI)[-1]["end"] <= 6
    with pytest.raises(edit.EditError, match="whole"):
        do(doc, "cut", start=0, end=LENGTH)
    with pytest.raises(edit.EditError, match="short"):
        do(doc, "cut", start=1, end=1.001)


def test_many_cuts_do_not_drift():
    """A word's place in the original stays the same to the sample after 40 cuts."""
    rng, doc = random.Random(5), project(" ".join(f"w{i}" for i in range(140)))
    first = {w["id"]: w["start"] for w in doc["words"]}
    for _ in range(40):
        a = round(rng.uniform(0, cuts.length(doc["clips"]) - 1), 3)
        doc = do(doc, "cut", start=a, end=round(a + rng.uniform(.05, .5), 3))
    whole = [w for w in doc["words"] if round(w["end"] - w["start"], 3) == .35]  # not trimmed at all
    assert len(whole) > 60
    for w in whole:
        assert abs(cuts.to_original(w["start"] + 1e-6, doc["clips"]) - first[w["id"]]) < 2e-5


def test_long_files_store_small_undo_steps():
    doc = project(" ".join(f"w{i}" for i in range(140)))
    step = do(do(doc, "split", id=1), "cut", start=1, end=1.1)["undo"][-1]
    assert len(json.dumps(step)) < 3000


def test_text_made_from_the_original_follows_the_cuts():
    transcript = {"segments": [{"start": 0, "end": 8, "language": "hi", "text": "", "words": [
        {"text": f"w{i}", "start": i * 1.0, "end": i + .8, "confidence": .9, "timing": "word"} for i in range(8)]}],
        "pieces": [[0, 4, "hi"], [4, 8, "hi"]]}
    clips = cuts.remove(cuts.remove(cuts.whole(8), 4, 5), 1, 2.4)
    out = cuts.cut_transcript(transcript, clips, 8 * 16000)
    assert [(w["text"], w["start"]) for w in out["segments"][0]["words"]] == \
        [("w0", 0), ("w2", 1), ("w3", 1.6), ("w5", 2.6), ("w6", 3.6), ("w7", 4.6)]
    assert out["segments"][0]["words"][1]["clipped"]
    assert out["pieces"] == [[0, 2.6, "hi"], [2.6, 5.6, "hi"]]


def test_english_captions_follow_the_cuts():
    whole = cuts.whole(10)
    clips = cuts.remove(whole, 2, 4)
    items = [[0, 2, "one"], [2, 4, "two"], [4, 6, "three"], [1, 5, "long"]]
    assert cuts.follow(items, whole, clips) == [[0, 1.999, "one"], [2, 3.999, "three"], [1, 2.999, "long"]]
    assert [x[2] for x in cuts.follow(items, whole, whole)] == ["one", "two", "three", "long"]
