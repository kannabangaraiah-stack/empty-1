"""The edit list: which parts of the original recording are kept, in order.

Clips are [first sample, end sample] of the ORIGINAL sound, which is never changed. All other
times in a project are times in the edited sound. Cuts fall on whole milliseconds, so moving
words after a cut never adds up to a drift.
"""
from .config import SAMPLE_RATE

ENOUGH = 0.02  # a piece of a word shorter than this cannot be heard


def whole(duration):
    return [[0, round(duration * SAMPLE_RATE)]]


def length(clips):
    return sum(e - s for s, e in clips) / SAMPLE_RATE


def seconds(clips):
    return [[s / SAMPLE_RATE, e / SAMPLE_RATE] for s, e in clips]


def remove(clips, start, end):
    """Take out a part, given in edited time."""
    a, b, at, out = round(start * SAMPLE_RATE), round(end * SAMPLE_RATE), 0, []
    for s, e in clips:
        until = at + e - s
        for low, high in ((at, min(until, a)), (max(at, b), until)):
            if high > low:
                out.append([s + low - at, s + high - at])
        at = until
    return out


def removed(clips, total):
    """The parts of the original that are gone, in original seconds."""
    out, at = [], 0
    for s, e in [*clips, [total, total]]:
        if s > at:
            out.append([at / SAMPLE_RATE, s / SAMPLE_RATE])
        at = e
    return out


def to_original(t, clips):
    at = 0
    for s, e in seconds(clips):
        if t < at + e - s:
            return s + t - at
        at += e - s
    return clips[-1][1] / SAMPLE_RATE


def to_edited(t, clips):
    """Moments that were cut out land on the join."""
    at = 0
    for s, e in seconds(clips):
        if t <= s:
            return round(at, 3)
        if t <= e:
            return round(at + t - s, 3)
        at += e - s
    return round(at, 3)


def follow(items, old, new):
    """[start, end, ...] items made for one edit list, moved to another. Gone sound: gone item."""
    if old == new:
        return items
    out = []
    for start, end, *rest in items:
        a, b = (to_edited(to_original(t, old), new) for t in (start, max(start, end - .001)))
        if b - a > .05:
            out.append([a, b, *rest])
    return out


# ---------------------------------------------------------------- words
def shift(item, by):
    """Move every time a word or caption carries."""
    return _times(item, lambda t: round(t + by, 3))


def _times(item, move):
    new = dict(item)
    for key in ("start", "end"):
        if new.get(key) is not None:
            new[key] = move(new[key])
    for key in ("within", "was_time"):
        if key in new and new[key][0] is not None:
            new[key] = [move(new[key][0]), move(new[key][1]), *new[key][2:]]
    return new


def _mover(a, b):
    return lambda t: t if t <= a else round(a, 3) if t <= b else round(t - (b - a), 3)


def cut_word(word, a, b):
    """The word after removing a to b: moved, marked if it lost a part, or None if gone."""
    s, e = (word["start"], word["end"]) if word["start"] is not None else word["within"]
    if e <= a and s < a:
        return word
    new = _times(word, _mover(a, b))
    if s >= b:
        return new
    if s == e:  # the model gave it no length, so it is unclear on which side it was spoken
        if s > a:
            return None
        lost = 1
    else:
        lost = min(e, b) - max(s, a)
        if e - s - lost < ENOUGH:
            return None
    if lost > ENOUGH:
        new.pop("checked", None)
        new["clipped"] = True
    return new


def cut_group(group, a, b):
    """Times set by hand for a caption; one that fell inside the cut follows the words again."""
    new = dict(group)
    if a <= new.get("start", -1) < b:
        del new["start"]
    if a < new.get("end", -1) <= b:
        del new["end"]
    return _times(new, _mover(a, b))


def cut_transcript(transcript, clips, total):
    """A fresh transcript of the original, as if the parts had been cut out afterwards."""
    gone = removed(clips, total)[::-1]  # from the back, so earlier times stay valid
    segments = []
    for s in transcript["segments"]:
        words = []
        for w in s["words"]:
            if w["start"] is None:
                w = {**w, "within": [s["start"], s["end"]]}
            for a, b in gone:
                w = w and cut_word(w, a, b)
            if w:
                words.append(w)
        if words:
            segments.append({**s, "start": to_edited(s["start"], clips),
                             "end": to_edited(s["end"], clips), "words": words})
    pieces = [[to_edited(a, clips), to_edited(b, clips), *rest] for a, b, *rest in transcript["pieces"]]
    return {**transcript, "segments": segments, "pieces": [p for p in pieces if p[1] - p[0] > .1]}
