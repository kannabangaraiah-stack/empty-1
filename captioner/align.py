"""Puts the user's own text onto the audio.

1. The text is compared with what was recognised, by sound, to find roughly where each
   word belongs. That also shows what was added or skipped while speaking.
2. The speech model then finds the exact moment of each word.
"""
import re
from difflib import SequenceMatcher
from itertools import groupby

from . import script
from .config import SAMPLE_RATE
from .media import to_float
from .transcribe import build_segment
from .engines.base import RawSegment

GOOD = 0.6           # words at least this similar in sound count as the same
WEAK_MATCH = 0.5     # a piece where fewer words match keeps what was recognised; a text
                     # with fewer than this share of its words in good pieces is refused
RUN = 3              # ignore shorter differences: they are usually recognition mistakes
FAINT = 0.35         # an unmatched word this unlikely in the sound is marked for checking

_NUMBERS = {"0": "zero", "1": "one", "2": "two", "3": "three", "4": "four", "5": "five",
            "6": "six", "7": "seven", "8": "eight", "9": "nine", "10": "ten", "16": "sixteen",
            "20": "twenty", "50": "fifty", "100": "hundred"}


NO_MATCH = ("This text does not match the recording closely enough. It has to be in the words "
            "and language you actually spoke.")


class ScriptError(Exception):
    pass


def fits(items):
    """Do enough of the words match what was recognised in this piece?"""
    return sum(kind == "matched" for _, kind in items) >= WEAK_MATCH * len(items)


def clock(seconds):
    return f"{int(seconds) // 60}:{int(seconds) % 60:02}"


def clean(text):
    """Words from plain text or from a pasted SRT file (its times are ignored)."""
    text = text.replace("\ufeff", "").replace("\r", "")
    text = re.sub(r"(?m)^\s*(?:\d+\s*\n\s*)?\d+:\d\d(?::\d\d)?[,.]\d+\s*-->.*$", "", text)
    text = re.sub(r"<[^>]+>", "", text)
    out = []
    for token in text.split():
        if re.search(r"[^\W_]", token):
            out.append(token)
        elif out:  # a dash or mark on its own belongs to the word before
            out[-1] += token
    return out


def sound(word):
    """A rough spelling by sound, the same for "मार्केट", "market" and "Market,"."""
    text = script.display(word, "roman")[0].lower()
    text = re.sub(r"[^a-z0-9]", "", text)
    text = _NUMBERS.get(text, text)
    for a, b in (("ph", "f"), ("sh", "s"), ("ch", "c"), ("w", "v"), ("z", "j"), ("q", "k"),
                 ("ee", "i"), ("oo", "u"), ("y", "i")):
        text = text.replace(a, b)
    text = re.sub(r"(?<=[bdgjkpt])h", "", text)
    return re.sub(r"(.)\1+", r"\1", text)


def similar(a, b):
    return 1.0 if a == b else SequenceMatcher(None, a, b, False).ratio()


def match(wanted, heard):
    """Pairs (i, j) of matching words, both in order."""
    pairs = []
    for op, a, b, c, d in SequenceMatcher(None, wanted, heard, False).get_opcodes():
        if op == "equal":
            pairs += zip(range(a, b), range(c, d))
        elif op == "replace" and (b - a) * (d - c) <= 250_000:
            pairs += [(a + i, c + j) for i, j in _best_path(wanted[a:b], heard[c:d])]
    return pairs


def _best_path(xs, ys):
    score = [[0.0] * (len(ys) + 1) for _ in range(len(xs) + 1)]
    likeness = [[similar(x, y) for y in ys] for x in xs]
    for i in range(len(xs) - 1, -1, -1):
        for j in range(len(ys) - 1, -1, -1):
            same = likeness[i][j]
            score[i][j] = max(score[i + 1][j], score[i][j + 1],
                              score[i + 1][j + 1] + same if same >= GOOD else 0)
    pairs, i, j = [], 0, 0
    while i < len(xs) and j < len(ys):
        same = likeness[i][j]
        if same >= GOOD and score[i][j] == score[i + 1][j + 1] + same:
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif score[i][j] == score[i + 1][j]:
            i += 1
        else:
            j += 1
    return pairs


def plan(words, heard, pieces):
    """Decide which words belong to which piece of audio.

    Returns (one list of (word, "matched" / "typed" / "heard") per piece, words left out)."""
    pairs = match([sound(w) for w in words], [sound(h["text"]) for h in heard])
    if not pairs:
        raise ScriptError(NO_MATCH)
    assigned, left_out = [[] for _ in pieces], []

    def middle(h):
        return (h["start"] + h["end"]) / 2

    def put(items, at):
        nearest = min(range(len(pieces)), key=lambda k: max(
            pieces[k][0] - at, at - pieces[k][1], 0))
        assigned[nearest].extend(items)

    last_i, last_j, last_time = -1, -1, pieces[0][0]
    for i, j in pairs + [(len(words), len(heard))]:
        end = j == len(heard)
        time = pieces[-1][1] if end else middle(heard[j])
        extra, spoken = words[last_i + 1:i], heard[last_j + 1:j]
        if len(extra) >= RUN and not spoken and (time - last_time) / len(extra) < 0.12:
            left_out.append(" ".join(extra))  # no room for it: it was not said
        elif not extra and len(spoken) >= RUN:
            for h in spoken:                  # said, but not in the text
                put([(h["text"], "heard")], middle(h))
        else:
            for n, word in enumerate(extra, 1):
                put([(word, "typed")], last_time + (time - last_time) * n / (len(extra) + 1))
        if not end:
            put([(words[i], "matched")], time)
        last_i, last_j, last_time = i, j, time
    return assigned, left_out


def run(engine, audio, text, transcript, on_progress, cancelled):
    """Returns (segments, notes)."""
    words = clean(text)
    if not words:
        raise ScriptError("Paste some text first.")
    pieces = transcript["pieces"]
    heard = [w for s in transcript["segments"] for w in s["words"] if w["start"] is not None]
    if not heard:
        raise ScriptError("No speech was recognised, so there is nothing to match the text to.")
    assigned, left_out = plan(words, heard, pieces)
    if sum(len(i) for i in assigned if i and fits(i)) < WEAK_MATCH * sum(map(len, assigned)):
        raise ScriptError(NO_MATCH)
    duration, segments, unmatched, added = len(audio) / SAMPLE_RATE, [], [], []
    for n, ((start, end, language), items) in enumerate(zip(pieces, assigned)):
        if cancelled.is_set():
            return [], []
        if items and not fits(items):
            unmatched.append(f"{clock(start)} to {clock(end)}")
            segments += [s for s in transcript["segments"] if start - .5 <= s["start"] < end]
        elif items:
            piece = to_float(audio[int(start * SAMPLE_RATE):int(end * SAMPLE_RATE)])
            timed = engine.align(piece, language, [w for w, _ in items])
            for w in timed:
                w.text = " " + w.text  # keep one timed word per typed word
            segment = build_segment(RawSegment(" ".join(w for w, _ in items), 0, end - start,
                                               timed), start, language, duration)
            for w, (_, kind) in zip(segment["words"], items):
                w["source"] = kind
                w["doubt"] = kind == "typed" and w["confidence"] < FAINT
            # Words outside the text helped to time the others, but the user's text wins.
            for kind, run in groupby(segment["words"], key=lambda w: w["source"]):
                run = list(run)
                if kind == "heard":
                    added.append(f'{clock(run[0]["start"])} "{" ".join(w["text"] for w in run)}"')
            segment["words"] = [w for w in segment["words"] if w["source"] != "heard"]
            segment["text"] = " ".join(w["text"] for w in segment["words"])
            segments.append(segment)
        on_progress((n + 1) / len(pieces))
    notes = []
    if left_out:
        notes.append("In your text but not heard, so left out: " + " / ".join(left_out))
    if added:
        notes.append("Heard but not in your text, so not in the captions (add it if you said it): "
                     + " / ".join(added))
    if unmatched:
        notes.append("Your text did not match the speech here, so what was recognised was kept: "
                     + ", ".join(unmatched))
    return segments, notes
