"""Your own list of names and spellings. It guides the speech model and SUGGESTS changes;
it never changes a word by itself."""
import json
from functools import lru_cache

from . import script
from .align import similar, sound
from .config import DATA_DIR

KINDS = ("name", "place", "brand", "misheard", "spelling")
HINT_LETTERS = 600  # the speech model reads only a short hint
CLOSE = 0.82  # longer words may differ by a vowel, as in "zirodha" for "Zerodha"


def _file():
    return DATA_DIR / "vocabulary.json"


def load():
    return json.loads(_file().read_text(encoding="utf-8")) if _file().exists() else []


def save(entries):
    temporary = _file().with_suffix(".tmp")
    temporary.write_text(json.dumps(entries, ensure_ascii=False, indent=1), encoding="utf-8")
    temporary.replace(_file())


def hint(for_this_file):
    """Words typed for this file first, then the newest from the list, as far as they fit."""
    out = for_this_file.strip()
    for entry in reversed(load()):
        longer = f"{out}, {entry['text']}" if out else entry["text"]
        if len(longer) > HINT_LETTERS:
            break
        if entry["text"] not in out:
            out = longer
    return out


def parts(text):
    """(marks before, the word, marks after)"""
    return script._PARTS.match(text).groups()


@lru_cache(100_000)
def _likeness(a, b):
    if abs(len(a) - len(b)) > 3:
        return 0
    return similar(a, b)


def suggest(words, entries, ignored):
    """words: as shown. Returns places where an entry was probably meant."""
    cores = [parts(w["display"])[1] for w in words]
    sounds = [sound(c) for c in cores]
    plain = [script.normalise(c).lower() for c in cores]
    wanted = []
    for e in entries:
        heard = [tuple(script.normalise(parts(t)[1]).lower() for t in h.split()) for h in e["heard"]]
        wanted.append((e["text"], len(e["text"].split()), "".join(sound(t) for t in e["text"].split()),
                       [h for h in heard if h]))
    used, found = set(), []
    for text, size, _, _ in wanted:  # already right: leave alone
        for i in range(len(words) - size + 1):
            if " ".join(cores[i:i + size]) == text:
                used.update(range(i, i + size))
    for i in range(len(words)):
        for text, size, target, heard in wanted:
            for n in range(1, 4):
                if i + n > len(words) or any(parts(w["display"])[2] for w in words[i:i + n - 1]):
                    break
                exact = tuple(plain[i:i + n]) in heard
                said = "".join(sounds[i:i + n])
                score = 2 if exact else 0
                if not exact and n <= size + 1 and len(target) >= 3:
                    score = _likeness(said, target)
                    if score < (CLOSE if len(target) >= 6 else 0.85 if len(target) == 5 else 1):
                        continue
                if score:
                    found.append((-score, n, i, text))
    out = []
    for _, n, i, text in sorted(found):
        place = range(i, i + n)
        now = " ".join(cores[i:i + n])
        if used.intersection(place):
            continue
        used.update(place)  # also when ignored, so that a part of it is not offered instead
        if f"{now} > {text}" in ignored:
            continue
        before, after = parts(words[i]["display"])[0], parts(words[i + n - 1]["display"])[2]
        out.append({"ids": [w["id"] for w in words[i:i + n]], "now": now, "to": text,
                    "text": before + text + after, "start": words[i]["start"], "at": i})
    return sorted(out, key=lambda s: s["at"])
