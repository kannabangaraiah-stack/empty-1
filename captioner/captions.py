"""Groups timed words into caption lines and writes SRT files."""
import re
import unicodedata
from dataclasses import dataclass, fields

# "W." and "U.S." are initials, not the end of a sentence.
SENTENCE_END = re.compile(r"(?:[!?।…]|(?<!\b[A-Z])\.)[\"'”’)]*$")

CLAUSE_END = re.compile(r"[,;:–—-][\"'”’)]*$")


@dataclass
class Grouping:
    line_chars: int = 20
    lines: int = 2
    max_seconds: float = 3.0
    pause: float = 0.6

    LIMITS = {"line_chars": (10, 80), "lines": (1, 3), "max_seconds": (0.5, 10),
              "pause": (0.1, 3)}

    @classmethod
    def from_values(cls, values):
        clean = {}
        for f in fields(cls):
            if values.get(f.name) is not None:
                low, high = cls.LIMITS[f.name]
                clean[f.name] = type(f.default)(min(max(values[f.name], low), high))
        return cls(**clean)


def visible_length(text):
    """Letters as seen on screen: Hindi vowel signs take no extra space."""
    return sum(1 for c in text if not unicodedata.category(c).startswith("M"))


def wrap(words, width, max_lines):
    """Lay words out in lines; None if they do not fit."""
    lines, current = [], ""
    for word in words:
        joined = f"{current} {word}" if current else word
        if current and visible_length(joined) > width:
            lines.append(current)
            current = word
        else:
            current = joined
    lines.append(current)
    return lines if len(lines) <= max_lines else None


def balanced(words, width, max_lines):
    """Same number of lines, but as even in length as possible."""
    lines = wrap(words, width, max_lines)
    if not lines or len(lines) == 1:
        return lines or [" ".join(words)]
    for narrower in range(width // 2, width):
        attempt = wrap(words, narrower, len(lines))
        if attempt and max(map(visible_length, attempt)) <= width:
            return attempt
    return lines


def group(segments, rules):
    """segments: transcript segments whose words carry a 'display' text."""
    captions, sentence = [], []

    def close():
        for words in _best_breaks(sentence, rules) if sentence else []:
            captions.append(_caption(words, words[0]["start"], words[-1]["end"], rules))
        sentence.clear()

    for segment in segments:
        words = segment["words"]
        if any(w["start"] is None for w in words):
            # No word times: the sentence stays whole, with its own real times.
            close()
            captions.append(_caption(words, segment["start"], segment["end"], rules))
            continue
        for word in words:
            if sentence and (word["start"] - sentence[-1]["end"] > rules.pause
                             or SENTENCE_END.search(sentence[-1]["display"])):
                close()
            sentence.append(word)
    close()
    return _tidy_times(captions)


def _best_breaks(words, rules):
    """Split one sentence into the fewest captions that fit, preferring to break after a
    comma and avoiding captions of one or two leftover words."""
    best = [(0.0, 0)] + [None] * len(words)  # best[i]: (cost, start) for the first i words
    for end in range(1, len(words) + 1):
        for start in range(end - 1, -1, -1):
            part = words[start:end]
            fits = (part[-1]["end"] - part[0]["start"] <= rules.max_seconds
                    and wrap([w["display"] for w in part], rules.line_chars, rules.lines))
            if not fits and len(part) > 1:
                break
            cost = best[start][0] + 1
            if end < len(words):
                gap = words[end]["start"] - part[-1]["end"]
                cost += 0 if CLAUSE_END.search(part[-1]["display"]) else 0.7 - min(gap, 0.5)
            if len(part) < 3 and len(words) > 2:
                cost += 0.4
            if best[end] is None or cost < best[end][0]:
                best[end] = (cost, start)
    parts, end = [], len(words)
    while end:
        start = best[end][1]
        parts.append(words[start:end])
        end = start
    return parts[::-1]


def _caption(words, start, end, rules):
    texts, count = [w["display"] for w in words], rules.lines
    while not wrap(texts, rules.line_chars, count):
        count += 1  # too long for the chosen size: more lines, and marked
    return {"start": start, "end": end, "lines": balanced(texts, rules.line_chars, count),
            "words": list(words), "long": count > rules.lines}


def arrange(groups, rules):
    """Captions from fixed groups: (group, its words). A group can carry its own times."""
    out = []
    for g, words in groups:
        first, last = words[0], words[-1]
        start = first["within"][0] if first["start"] is None else first["start"]
        end = last["within"][1] if last["end"] is None else last["end"]
        out.append({**_caption(words, g.get("start", start), g.get("end", end), rules),
                    "set_end": "end" in g})
    return _tidy_times(out)


def _tidy_times(captions, shortest=0.7):
    """Give very short captions time to be read, and never let two overlap."""
    for i, c in enumerate(captions):
        c["end"] = max(c["end"], c["start"] + (0.05 if c.pop("set_end", False) else shortest))
        if i + 1 < len(captions):
            following = captions[i + 1]
            following["start"] = max(following["start"], c["start"] + 0.05)
            c["end"] = min(c["end"], following["start"])
    return captions


def fit(captions, length, least=0.1):
    """Nothing lasts longer than the sound, and the last captions still get a moment."""
    limit = length
    for c in reversed(captions):
        if c["end"] <= limit and c["end"] - c["start"] >= least:
            break
        c["end"] = min(c["end"], limit)
        c["start"] = max(0, min(c["start"], c["end"] - least))
        limit = c["start"]
    return captions


def timestamp(seconds):
    ms = max(0, round(seconds * 1000))
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def to_srt(captions):
    return "".join(
        f"{i}\n{timestamp(c['start'])} --> {timestamp(c['end'])}\n" + "\n".join(c["lines"]) + "\n\n"
        for i, c in enumerate(captions, 1))
