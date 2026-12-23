"""Groups timed words into caption lines and writes SRT files."""
import re
import unicodedata
from dataclasses import dataclass, fields

# "W." and "U.S." are initials, not the end of a sentence.
SENTENCE_END = re.compile(r"(?:[!?।…]|(?<!\b[A-Z])\.)[\"'”’)]*$")


@dataclass
class Grouping:
    line_chars: int = 32
    lines: int = 2
    max_seconds: float = 5.0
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
    captions, current = [], []

    def close():
        if current:
            captions.append(_caption(current, current[0]["start"], current[-1]["end"], rules))
            current.clear()

    for segment in segments:
        words = segment["words"]
        if any(w["start"] is None for w in words):
            # No word times: the sentence stays whole, with its own real times.
            close()
            captions.append(_caption(words, segment["start"], segment["end"], rules))
            continue
        for word in words:
            if current:
                previous = current[-1]
                texts = [w["display"] for w in current] + [word["display"]]
                if (word["start"] - previous["end"] > rules.pause
                        or word["end"] - current[0]["start"] > rules.max_seconds
                        or SENTENCE_END.search(previous["display"])
                        or wrap(texts, rules.line_chars, rules.lines) is None):
                    close()
            current.append(word)
    close()
    return _tidy_times(captions)


def _caption(words, start, end, rules):
    lines = balanced([w["display"] for w in words], rules.line_chars, rules.lines)
    return {"start": start, "end": end, "lines": lines, "words": list(words)}


def _tidy_times(captions, shortest=0.7):
    """Give very short captions time to be read, and never let two overlap."""
    for i, c in enumerate(captions):
        c["end"] = max(c["end"], c["start"] + shortest)
        if i + 1 < len(captions):
            following = captions[i + 1]
            following["start"] = max(following["start"], c["start"] + 0.05)
            c["end"] = min(c["end"], following["start"])
    return captions


def timestamp(seconds):
    ms = max(0, round(seconds * 1000))
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def to_srt(captions):
    return "".join(
        f"{i}\n{timestamp(c['start'])} --> {timestamp(c['end'])}\n" + "\n".join(c["lines"]) + "\n\n"
        for i, c in enumerate(captions, 1))
