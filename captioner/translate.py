"""English captions with the same times as the originals.

Two ways, and only caption TEXT is ever sent, never audio:
- Google Gemini with the user's own key, when they press the button
- a message to paste into any chat assistant, whose reply is pasted back
"""
import json
import re
import urllib.error
import urllib.request

from .config import DATA_DIR

ADDRESS = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"
# Google points these names at its current fast models, which have a free tier.
GEMINI_MODELS = ("gemini-flash-latest", "gemini-flash-lite-latest")
BATCH = 150

INSTRUCTIONS = """Translate these video captions from Hinglish into natural, spoken English.

Rules:
- Return exactly one line for every number, in the form: 1. text
- Keep each line's meaning at its own number, because the numbers are tied to the video timing.
- Read all the lines first, so that sentences running over several lines stay natural.
- Aim for {letters} letters or fewer per line.
- Keep names, brands and lines that are already English unchanged.
- Return only the numbered lines.
"""


class TranslationError(Exception):
    pass


def _numbered(captions):
    return "\n".join(f"{i}. {line}" for i, line in enumerate(captions, 1))


def message(captions, letters=70):
    return INSTRUCTIONS.format(letters=letters) + "\n" + _numbered(captions)


def read_reply(text, count):
    """Numbered lines back into a list; refuses anything incomplete."""
    found = {}
    for number, line in re.findall(r"(?m)^[\s*>-]*(\d+)\s*[.):\]|-]\**\s*(\S.*?)\s*$", text):
        if 1 <= int(number) <= count:
            found.setdefault(int(number), line.strip().strip("*").strip())
    missing = [str(i) for i in range(1, count + 1) if not found.get(i)]
    if missing:
        listed = ", ".join(missing[:10]) + ("..." if len(missing) > 10 else "")
        raise TranslationError(f"{len(missing)} of {count} lines are missing from the reply "
                               f"(number {listed}). Copy the whole reply and try again.")
    return [found[i] for i in range(1, count + 1)]


# ---- the key stays in data/, and is never sent to the page
def _key_file():
    return DATA_DIR / "gemini-key.txt"


def saved_key():
    return _key_file().read_text(encoding="utf-8").strip() if _key_file().exists() else ""


def save_key(key):
    if not key:
        _key_file().unlink(missing_ok=True)
        return
    _key_file().touch(mode=0o600)
    _key_file().write_text(key, encoding="utf-8")


def _ask(model, key, prompt):
    body = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
    request = urllib.request.Request(
        ADDRESS.format(model), body,
        {"Content-Type": "application/json", "x-goog-api-key": key})
    with urllib.request.urlopen(request, timeout=120) as response:
        answer = json.load(response)
    parts = ((answer.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
    return "".join(p.get("text", "") for p in parts if not p.get("thought"))


def gemini(captions):
    key = saved_key()
    if not key:
        raise TranslationError("Add your free Gemini key first.")
    lines = []
    for first in range(0, len(captions), BATCH):
        part = captions[first:first + BATCH]
        lines += _gemini_part(part, key)
    return lines


def _gemini_part(part, key):
    problem = None
    for model in GEMINI_MODELS:
        try:
            return read_reply(_ask(model, key, message(part)), len(part))
        except TranslationError as e:
            problem = TranslationError(f"Gemini's answer was incomplete. {e}")
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")
            if e.code in (400, 401, 403) and re.search(r"api.?key|PERMISSION|UNAUTHENTICATED",
                                                       detail, re.I):
                raise TranslationError("Google did not accept this key. Check it and save it again.")
            problem = TranslationError(
                "Gemini's free limit is used up for now. Try again later, or use copy and paste."
                if e.code == 429 else
                f"Gemini is not available right now (error {e.code}). Try again, or use copy and paste.")
        except (OSError, ValueError):
            raise TranslationError("Gemini could not be reached. Check your internet connection, "
                                   "or use copy and paste.")
    raise problem


def to_captions(items, rules):
    """items: [start, end, text]. Long lines are split inside their own time.
    Word times here only decide where to split: they are estimates, not shown as real."""
    from .captions import _tidy_times, group, visible_length
    out = []
    for start, end, text in items:
        sizes = [visible_length(w) + 1 for w in text.split()]
        words, at = [], start
        for word, size in zip(text.split(), sizes):
            until = at + (end - start) * size / sum(sizes)
            words.append({"display": word, "start": at, "end": until})
            at = until
        out += group([{"words": words, "start": start, "end": end}], rules)
    return [{**c, "words": []} for c in _tidy_times(out)]  # also between two lines
