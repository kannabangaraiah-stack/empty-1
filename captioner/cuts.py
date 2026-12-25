"""The edit list: which parts of the original recording are kept, in order.

Clips are [first sample, end sample] of the ORIGINAL sound, which is never changed. A clip with
a third item, {"take", "gain", "fade"}, comes from a new recording instead. All other
times in a project are times in the edited sound. Cuts fall on whole milliseconds, so moving
words after a cut never adds up to a drift.
"""
from .config import SAMPLE_RATE

ENOUGH = 0.02  # a piece of a word shorter than this cannot be heard


def whole(duration):
    return [[0, round(duration * SAMPLE_RATE)]]


def source(clip):
    """The id of the take, or None for the original."""
    return clip[2]["take"] if len(clip) > 2 else None


def used_takes(clips):
    return {source(c) for c in clips or [] if source(c)}


def length(clips):
    return sum(c[1] - c[0] for c in clips) / SAMPLE_RATE


def seconds(clips):
    """For the page: [start, end], and a third item for a new recording."""
    return [[c[0] / SAMPLE_RATE, c[1] / SAMPLE_RATE, *([source(c)] if source(c) else [])] for c in clips]


def remove(clips, start, end):
    """Take out a part, given in edited time."""
    a, b, at, out = round(start * SAMPLE_RATE), round(end * SAMPLE_RATE), 0, []
    for s, e, *take in clips:
        until = at + e - s
        for low, high in ((at, min(until, a)), (max(at, b), until)):
            if high > low:
                out.append([s + low - at, s + high - at, *take])
        at = until
    return out


def replace(clips, start, end, new):
    """Put one new clip in the place of a part, given in edited time."""
    total = length(clips)
    before = remove(clips, start, total) if start < total else list(clips)
    after = remove(clips, 0, end) if end > 0 else list(clips)
    return [*before, new, *after]


def removed(clips, total):
    """The parts of the original that are gone, in original seconds."""
    out, at = [], 0
    for s, e in [*(c for c in clips if not source(c)), [total, total]]:
        if s > at:
            out.append([at / SAMPLE_RATE, s / SAMPLE_RATE])
        at = e
    return out


def to_original(t, clips):
    """Only for edit lists without new recordings."""
    at = 0
    for s, e in seconds(clips):
        if t < at + e - s:
            return s + t - at
        at += e - s
    return clips[-1][1] / SAMPLE_RATE


def to_edited(t, clips):
    """Moments that were cut out land on the join. Only without new recordings."""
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
        places, at = [], 0
        for clip in old:
            until = at + (clip[1] - clip[0]) / SAMPLE_RATE
            low, high = max(start, at), min(end, until)
            if high > low:  # this part of the item, as a part of its own recording...
                s, e = clip[0] / SAMPLE_RATE + low - at, clip[0] / SAMPLE_RATE + high - at
                there = 0
                for other in new:  # ...found again in the new list
                    a, b = max(s, other[0] / SAMPLE_RATE), min(e, other[1] / SAMPLE_RATE)
                    if b > a and source(other) == source(clip):
                        places.append((there + a - other[0] / SAMPLE_RATE, there + b - other[0] / SAMPLE_RATE))
                    there += (other[1] - other[0]) / SAMPLE_RATE
            at = until
        if sum(b - a for a, b in places) > .05:
            out.append([round(min(a for a, _ in places), 3), round(max(b for _, b in places), 3), *rest])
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


def take_segments(segments, start, end, at):
    """The words of a new recording between start and end, placed at a moment in the edit."""
    def move(t):
        return round(at + min(max(t, start), end) - start, 3)
    out = []
    for s in segments:
        words = []
        for w in s["words"]:
            a, b = (s["start"], s["end"]) if w["start"] is None else (w["start"], w["end"])
            if start <= (a + b) / 2 <= end:
                words.append(_times(w, move))
        if words:
            out.append({**s, "start": move(s["start"]), "end": move(s["end"]), "words": words})
    return out


def _make_room(items, at, by):
    """Move what comes after a moment; what runs over it is split there."""
    out = []
    for s in items:
        is_piece = isinstance(s, list)
        a, b = (s[0], s[1]) if is_piece else (s["start"], s["end"])
        if b <= at + .0005:
            out.append(s)
        elif is_piece:
            if at - a > .1:
                out.append([a, at, *s[2:]])
            out.append([max(a, at) + by, b + by, *s[2:]])
        else:
            def later(w):
                return (w["within"][0] if w["start"] is None else w["start"]) >= at - .0005
            before = [w for w in s["words"] if not later(w)]
            after = [shift(w, by) for w in s["words"] if later(w)]
            if before:
                out.append({**s, "end": min(b, at), "words": before})
            if after:
                out.append({**s, "start": round(max(a, at) + by, 3), "end": round(b + by, 3), "words": after})
    return out


def cut_transcript(transcript, clips, total, takes=None):
    """A fresh transcript of the original, as if the parts had been cut out afterwards, with
    the words of new recordings (takes: id -> take) in their places."""
    everything, clips = clips, [c for c in clips if not source(c)]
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
    pieces, at = [p for p in pieces if p[1] - p[0] > .1], 0
    for clip in everything:
        lasts = (clip[1] - clip[0]) / SAMPLE_RATE
        if source(clip):
            take, s, e = (takes or {}).get(source(clip), {}), clip[0] / SAMPLE_RATE, clip[1] / SAMPLE_RATE
            segments = _make_room(segments, at, lasts) + take_segments(take.get("segments", []), s, e, at)
            segments.sort(key=lambda x: x["start"])
            pieces = _make_room(pieces, at, lasts) + [
                [at + max(a, s) - s, at + min(b, e) - s, *rest] for a, b, *rest in take.get("pieces", [])
                if min(b, e) - max(a, s) > .1]
            pieces.sort(key=lambda x: x[0])
        at += lasts
    return {**transcript, "segments": segments, "pieces": pieces}
