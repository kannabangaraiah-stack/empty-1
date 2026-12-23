import pytest

from captioner import align, captions, translate


def heard(text, start=0.0, step=0.4):
    return [{"text": t, "start": start + i * step, "end": start + (i + 1) * step}
            for i, t in enumerate(text.split())]


def test_reads_plain_text_and_srt():
    srt = "1\n00:00:01,000 --> 00:00:02,000\nआज हम\n\n2\n00:00:02,000 --> 00:00:03,000\n16 stocks - ok\n"
    assert align.clean(srt) == ["आज", "हम", "16", "stocks-", "ok"]


@pytest.mark.parametrize("a,b", [("मार्केट", "Market,"), ("class", "क्लास"), ("16", "sixteen"),
                                 ("करेंगे", "Karenge"), ("ज़रूर", "zaroor")])
def test_same_sound(a, b):
    assert align.similar(align.sound(a), align.sound(b)) >= align.GOOD


def test_plan_handles_misheard_added_and_skipped_words():
    h = heard("one two tree four five um you know what six seven eight nine ten")
    typed = "one two three four five six seven this was never really said aloud eight nine ten".split()
    (items,), left_out = align.plan(typed, h, [[0, 6, "en"]])
    assert [w for w, k in items if k == "heard"] == "um you know what".split()
    assert left_out == ["this was never really said aloud"]
    assert ("three", "matched") in items or ("three", "typed") in items


def test_other_language_is_refused():
    (items,), _ = align.plan("Every class has one guy who never studies".split(),
                             heard("हर एक क्लास में एक बंदा ज़रूर होता है"), [[0, 4, "hi"]])
    assert not align.fits(items)


def test_reply_formats():
    assert translate.read_reply("1. a\n2) b\n**3.** c d\n", 3) == ["a", "b", "c d"]
    with pytest.raises(translate.TranslationError, match="number 2"):
        translate.read_reply("1. a\n3. c", 3)


def test_long_english_line_is_split_inside_its_time():
    out = translate.to_captions([[2, 5, "this is a rather long english line that cannot fit in one caption"]],
                                captions.Grouping())
    assert len(out) > 1 and out[0]["start"] == 2 and abs(out[-1]["end"] - 5) < 1e-6
    assert all(len(x) <= 20 for c in out for x in c["lines"])
