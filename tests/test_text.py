import re

import pytest

from captioner import captions, script
from captioner.captions import Grouping


@pytest.mark.parametrize("word,roman", [
    ("बात", "baat"), ("करेंगे", "karenge"), ("कमल", "kamal"), ("सड़क", "sadak"),
    ("मतलब", "matlab"), ("समझदार", "samajhdar"), ("ज़मीन", "zamin"), ("संबंध", "sambandh"),
    ("ज्ञान", "gyaan"), ("२०२६", "2026"), ("है।", "hai."), ("धीरे-धीरे", "dhire-dhire"),
])
def test_roman(word, roman):
    assert script.display(word, "roman")[0] == roman


def test_english_words_and_marks():
    assert script.display("मार्केट,", "roman") == ("market,", "list")
    assert script.display("मार्केट", "devanagari") == ("market", "list")
    assert script.display("मार्केट", "devanagari", False) == ("मार्केट", None)
    assert script.display("portfolio", "devanagari") == ("portfolio", None)
    assert script.display("Karenge", "devanagari") == ("करेंगे", "list")
    assert script.display("main", "devanagari") == ("main", None)  # could be English
    assert script.display("कमल", "roman")[1] == "sound"


def test_original_is_untouched():
    for word in ("मार्केट।", "Aaj", "ज़रूर"):
        assert script.display(word, "original") == (word, None)


def test_no_hindi_letters_left_in_roman():
    for word in list(script.HINDI) + list(script.ENGLISH) + ["क्षत्रिय", "दुःख", "ऑस्ट्रेलिया", "ॐ"]:
        assert not script.DEVANAGARI.search(script.display(word, "roman")[0].replace("ॐ", ""))


def words(text, start=0.0, step=0.4):
    return [{"display": t, "start": start + i * step, "end": start + i * step + step * .9}
            for i, t in enumerate(text.split())]


def seg(ws, start=0, end=9):
    return {"words": ws, "start": start, "end": end}


def test_grouping_limits():
    out = captions.group([seg(words("one two three four five six seven eight nine ten " * 4))],
                         Grouping(line_chars=20, lines=2, max_seconds=3))
    for c, following in zip(out, out[1:] + [None]):
        assert len(c["lines"]) <= 2 and all(len(x) <= 20 for x in c["lines"])
        assert 0 < c["end"] - c["start"] <= 3
        assert not following or c["end"] <= following["start"]


def test_breaks_at_sentence_and_pause():
    ws = words("Hello there. Next part") + words("after pause", start=5)
    assert [" ".join(c["lines"]) for c in captions.group([seg(ws)], Grouping())] == \
        ["Hello there.", "Next part", "after pause"]


def test_sentence_level_timing_is_not_split():
    ws = [{"display": t, "start": None, "end": None} for t in "no word times at all".split()]
    out = captions.group([seg(ws, 2, 6)], Grouping(max_seconds=1))
    assert len(out) == 1 and (out[0]["start"], out[0]["end"]) == (2, 6)


def test_srt_format():
    text = captions.to_srt([{"start": 3661.0005, "end": 3662.9996, "lines": ["आज हम", "stock"]},
                            {"start": 3663, "end": 3664, "lines": ["b"]}])
    assert text.startswith("1\n01:01:01,000 --> 01:01:03,000\nआज हम\nstock\n\n2\n")
    assert re.fullmatch(r"(\d+\n[\d:,]{12} --> [\d:,]{12}\n(.+\n)+\n)+", text)


def test_initials_do_not_end_a_caption():
    out = captions.group([seg(words("U.S. President George W. Bush spoke. Then left"))], Grouping(80, 2, 9))
    assert [" ".join(c["lines"]) for c in out] == ["U.S. President George W. Bush spoke.", "Then left"]


def test_prefers_to_break_after_a_comma():
    out = captions.group([seg(words("I had a friend, calm brain sharp mind always", step=.3))], Grouping())
    assert out[0]["words"][-1]["display"] == "friend,"
