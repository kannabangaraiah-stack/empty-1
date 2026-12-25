"""Hand edits to a transcript.

The project holds one ordered list of timed WORDS, the source of truth, and GROUPS: which
words share a caption. Rearranging captions only changes the groups. Every change is a small
difference that can be undone, also after the app was closed.

No function here changes a word or a group in place: it makes a new one.
"""
import time
from functools import lru_cache
from itertools import groupby

from . import captions, cuts, script
from .align import similar, sound
from .config import SAMPLE_RATE

# Below this the word is marked for checking. The model is overconfident in Hindi. Measured
# on test speech, these mark 4-8% of words, and catch about half of English but a fifth of
# Hindi errors.
UNSURE_BELOW = {"en": 0.7}
UNSURE_BELOW_OTHERS = 0.8
HISTORY = 200
SAME_SOUND = 0.85  # a Roman spelling this close to a Hindi word is a spelling, not a new word


class EditError(Exception):
    pass


def from_transcript(transcript, version, clips=None):
    words = []
    for n, s in enumerate(transcript["segments"]):
        missing = any(w["start"] is None for w in s["words"])
        for w in s["words"]:
            words.append({"id": len(words), **w, "language": s["language"], "seg": n,
                          **({"within": [s["start"], s["end"]]} if missing else {})})
    return {"version": version, "words": words, "groups": [], "manual": False, "basis": None,
            "clips": clips, "next_id": len(words), "ignored": [], "undo": [], "redo": []}


# ---------------------------------------------------------------- showing
@lru_cache(100_000)
def _display(text, mode, english):
    parts = [script.display(t, mode, english) for t in text.split(" ")]
    hows = [how for _, how in parts]
    return (" ".join(t for t, _ in parts),
            "sound" if "sound" in hows else "list" if "list" in hows else None)


def shown(word, mode, english):
    if mode in word.get("spell", {}):
        return word["spell"][mode], None
    return _display(word["text"], mode, english)


def edited(word):
    return [name for name, yes in (("added", word.get("added")),
                                   ("text", "was" in word or word.get("spell")),
                                   ("time", "was_time" in word)) if yes]


def _decorate(word, mode, english):
    text, change = shown(word, mode, english)
    marks = edited(word)
    if word.get("checked") or "added" in marks or "text" in marks:
        unsure = False
    elif word.get("take"):  # from a new recording: always worth a look
        unsure = True
    elif "source" in word:  # matched from the user's own text: mark only real differences
        unsure = word["doubt"]
    else:
        limit = UNSURE_BELOW.get(word["language"], UNSURE_BELOW_OTHERS)
        unsure = word["confidence"] is not None and word["confidence"] < limit
    return {**word, "display": text, "change": change, "unsure": unsure, "edited": marks}


def decorated(doc, options):
    return [_decorate(w, *options[1:]) for w in doc["words"]]


def _inside(shown_captions, clips):
    """No caption may last longer than the sound."""
    return captions.fit(shown_captions, cuts.length(clips)) if clips else shown_captions


def basis(options):
    rules, mode, english = options
    return [rules.line_chars, rules.lines, rules.max_seconds, rules.pause, mode, english]


def view(doc, options):
    """The captions to show. Lines arranged by hand stay; others follow the size settings."""
    rules, mode, english = options
    words = [_decorate(w, mode, english) for w in doc["words"]]
    if doc["groups"] and (doc["manual"] or doc["basis"] == basis(options)):
        by_id = {w["id"]: w for w in words}
        return _inside(captions.arrange(
            [(g, [by_id[i] for i in g["ids"]]) for g in doc["groups"]], rules), doc["clips"])
    return _inside(captions.group(_segments(words), rules), doc["clips"])


def _segments(words):
    out = []
    for _, run in groupby(words, key=lambda w: w["seg"]):
        run = list(run)
        within = next((w["within"] for w in run if "within" in w), None)
        out.append({"words": run, "start": within[0] if within else run[0]["start"],
                    "end": within[1] if within else run[-1]["end"]})
    return out


# ---------------------------------------------------------------- history
def difference(old, new):
    """[position, items taken out, items put in]"""
    first, last = 0, 0
    shortest = min(len(old), len(new))
    while first < shortest and (old[first] is new[first] or old[first] == new[first]):
        first += 1
    while last < shortest - first and (old[-1 - last] is new[-1 - last]
                                       or old[-1 - last] == new[-1 - last]):
        last += 1
    return [first, old[first:len(old) - last], new[first:len(new) - last]]


def _swap(items, at, out, put):
    return items[:at] + put + items[at + len(out):]


def _ripple(items, first, by):
    return items[:first] + [cuts.shift(x, by) for x in items[first:]]


def commit(doc, label, ripple=None, **changes):
    """A new version of the project, with the way back stored.
    ripple: (first word, seconds): everything from there on moved, stored as just that."""
    new, moved = {**doc, **changes}, None
    old_words, old_groups = doc["words"], doc["groups"]
    if ripple:
        first, by = ripple
        ids = {w["id"] for w in doc["words"][first:]}
        group = next((i for i, g in enumerate(doc["groups"]) if g["ids"][0] in ids),
                     len(doc["groups"]))
        moved = [first, group, by]
        old_words, old_groups = _ripple(old_words, first, by), _ripple(old_groups, group, by)
    step = {"label": label, "when": time.time(), "audio": doc["clips"] != new["clips"],
            "ripple": moved, "words": difference(old_words, new["words"]),
            "groups": difference(old_groups, new["groups"]),
            "meta": [[d["manual"], d["basis"], d["clips"]] for d in (doc, new)]}
    undo = [*doc["undo"], step]
    # Too old to undo, but every change to the sound stays in the list.
    new["older"] = doc.get("older", []) + [_entry(s) for s in undo[:-HISTORY] if s.get("audio")]
    new.update(version=str(time.time_ns()), redo=[], undo=undo[-HISTORY:])
    return new


def _entry(step):
    return {"label": step["label"], "when": step.get("when"), "audio": step.get("audio", False)}


def history(doc):
    return doc.get("older", []) + [_entry(s) for s in doc["undo"]]


def travel(doc, back):
    source, target = ("undo", "redo") if back else ("redo", "undo")
    if not doc[source]:
        raise EditError(f"There is nothing to {source}.")
    step = doc[source][-1]
    new = {**doc, "version": str(time.time_ns()), source: doc[source][:-1],
           target: [*doc[target], step]}
    first_word, first_group, by = step.get("ripple") or (0, 0, 0)
    for name, first in (("words", first_word), ("groups", first_group)):
        at, out, put = step[name]
        if back:
            new[name] = _swap(doc[name], at, put, out)
            new[name] = _ripple(new[name], first, -by) if by else new[name]
        else:
            new[name] = _swap(_ripple(doc[name], first, by) if by else doc[name], at, out, put)
    new["manual"], new["basis"], *clips = step["meta"][0 if back else 1]
    if clips:
        new["clips"] = clips[0]
    return new


def clock(t):
    return f"{int(t // 60)}:{int(t * 100) % 6000 / 100:05.2f}"


def replace_all(doc, transcript, label):
    """New text from a script or a new transcription, as one step that can be undone."""
    fresh = from_transcript(transcript, None)
    return commit(doc, label, words=fresh["words"], groups=[], manual=False, basis=None,
                  next_id=max(doc["next_id"], fresh["next_id"]))


# ---------------------------------------------------------------- editing
class Editor:
    """One change. Works on copies of the two lists."""

    def __init__(self, doc, options, duration):
        self.doc, self.options, self.duration = doc, options, duration
        self.now = view(doc, options)
        self.words = list(doc["words"])
        kept = doc["groups"] if doc["manual"] or doc["basis"] == basis(options) else []
        # Fixing the captions as they look now stops other lines from moving during an edit.
        self.groups = list(kept) or [{"ids": [w["id"] for w in c["words"]]} for c in self.now]
        self.manual, self.next_id = doc["manual"], doc["next_id"]
        self.clips, self.ripple = doc["clips"], None
        if self.clips:
            self.duration = cuts.length(self.clips)

    def run(self, op):
        label = getattr(self, "do_" + op["type"])(op)
        groups = [g for g in self.groups if g["ids"]]
        if self.clips == self.doc["clips"] and self.words == self.doc["words"] and label != "Arrange captions again" \
                and [g["ids"] for g in groups] == [[w["id"] for w in c["words"]] for c in self.now] \
                and op["type"] != "bounds":
            return self.doc  # nothing really changed
        return commit(self.doc, label, self.ripple, clips=self.clips, words=self.words, groups=groups, manual=self.manual,
                      basis=basis(self.options) if groups else None, next_id=self.next_id)

    # ---- finding
    def at(self, word_id):
        for i, w in enumerate(self.words):
            if w["id"] == word_id:
                return i
        raise EditError("That word is no longer there.")

    def caption(self, word_id):
        for i, g in enumerate(self.groups):
            if word_id in g["ids"]:
                return i, g["ids"].index(word_id)
        raise EditError("That word is no longer there.")

    def neighbour(self, i, step):
        i += step
        while 0 <= i < len(self.words):
            if self.words[i]["start"] is not None:
                return self.words[i]
            i += step
        return None

    # ---- words
    def do_text(self, op):
        i = self.at(op["id"])
        word, mode, text = self.words[i], self.options[1], " ".join(op["text"].split())
        if not text:
            return self.do_delete(op)
        before = shown(word, mode, self.options[2])[0]
        if text == before:
            return ""
        self.words[i] = self._written(word, text, mode)
        return f"Change {before} to {text}"

    @staticmethod
    def _written(word, text, mode):
        new = {k: v for k, v in word.items() if k not in ("spell", "clipped")}
        roman_of_hindi = (mode == "roman" and script.DEVANAGARI.search(word["text"])
                          and not script.DEVANAGARI.search(text))
        if roman_of_hindi and similar(sound(text), sound(word["text"])) >= SAME_SOUND:
            new["spell"] = {"roman": text}  # another spelling: the Hindi word stays
            return new
        if not word.get("added"):
            new.setdefault("was", word["text"])
        new["text"] = text
        if new.get("was") == text:
            del new["was"]
        return new

    def do_check(self, op):
        i = self.at(op["id"])
        self.words[i] = {k: v for k, v in {**self.words[i], "checked": True}.items() if k != "clipped"}
        return f"Mark {self.words[i]['text']} as right"

    def do_approve(self, op):
        """The whole caption is right."""
        ids = self.groups[self.caption(op["id"])[0]]["ids"]
        for i, w in enumerate(self.words):
            if w["id"] in ids and (w.get("take") or w.get("clipped")):
                self.words[i] = {k: v for k, v in {**w, "checked": True}.items() if k != "clipped"}
        return "Mark caption as right"

    def do_delete(self, op):
        i = self.at(op["id"])
        word = self.words.pop(i)
        g, _ = self.caption(op["id"])
        self.groups[g] = {**self.groups[g], "ids": [x for x in self.groups[g]["ids"] if x != op["id"]]}
        return f"Delete {word['text']}"

    def do_insert(self, op):
        tokens = op["text"].split()
        if not tokens:
            raise EditError("Type the word to add first.")
        i, after = self.at(op["id"]), op["where"] == "after"
        anchor, place = self.words[i], i + after
        times = self._gap(place, len(tokens)) if anchor["start"] is not None \
            else [(None, None)] * len(tokens)
        fresh = []
        for token, (start, end) in zip(tokens, times):
            fresh.append({"id": self.next_id, "text": token, "start": start, "end": end,
                          "confidence": None, "timing": "missing" if start is None else "estimate",
                          "language": anchor["language"], "seg": anchor["seg"], "added": True,
                          **({"within": anchor["within"]} if "within" in anchor else {})})
            self.next_id += 1
        self.words[place:place] = fresh
        g, pos = self.caption(op["id"])
        ids = list(self.groups[g]["ids"])
        ids[pos + after:pos + after] = [w["id"] for w in fresh]
        self.groups[g] = {**self.groups[g], "ids": ids}
        return f"Add {' '.join(tokens)}"

    def _gap(self, place, count):
        """Where new words roughly go. Always marked as a guess, never as a real timing."""
        before, after = self.neighbour(place, -1), self.neighbour(place - 1, 1)
        low = before["end"] if before else max(0, after["start"] - .3)
        high = after["start"] if after else self.duration
        low = min(low, high)
        latest = high
        high = min(high, low + .4 * count)
        if high - low < .05:
            high = min(low + .1, self.duration)
        step = (high - low) / count
        return [(round(min(low + n * step, latest), 3), round(low + (n + 1) * step, 3))
                for n in range(count)]

    def do_replace(self, op):
        """Changes from the words list, several places in one step."""
        for item in op["items"]:
            i = self.at(item["ids"][0])
            run = self.words[i:i + len(item["ids"])]
            if [w["id"] for w in run] != item["ids"]:
                raise EditError("The words changed in the meantime. Please try again.")
            new = self._written(run[0], " ".join(item["text"].split()), "original")
            if len(run) > 1:
                new["was"] = " ".join(w.get("was", w["text"]) for w in run)
                new["end"] = run[-1]["end"]
            for w in run[1:]:
                self.do_delete({"id": w["id"]})
            self.words[i] = new
        return f"Use {op['items'][0]['text']} from your words list"

    def do_restore(self, op):
        i = self.at(op["id"])
        word = {k: v for k, v in self.words[i].items() if k != "spell"}
        if "was" in word:
            word["text"] = word.pop("was")
        if "was_time" in word:
            start, end, timing = word.pop("was_time")
            self._check_order(i, start)
            word.update(start=start, end=end, timing=timing)
        self.words[i] = word
        return f"Put back {word['text']}"

    # ---- word times
    def _check_order(self, i, start):
        old = self.words[i]["start"]
        before, after = self.neighbour(i, -1), self.neighbour(i, 1)
        if start is None:
            return
        if before and start < before["start"] and (old is None or start < old):
            raise EditError(f"This would start before the previous word, {before['text']}.")
        if after and start > after["start"] and (old is None or start > old):
            raise EditError(f"This would start after the next word, {after['text']}.")

    def _set_time(self, i, start, end):
        start, end, word = round(start, 3), round(end, 3), self.words[i]
        if start < 0 or end > round(self.duration, 3) + .001:
            raise EditError("That is outside the recording.")
        self._check_order(i, start)
        old = word.get("was_time", [word["start"], word["end"], word["timing"]])
        new = {**word, "start": start, "end": end, "timing": "manual", "was_time": old}
        if [start, end] == old[:2]:
            new["timing"] = old[2]
            del new["was_time"]
        self.words[i] = new
        return f"Change the time of {word['text']}"

    def do_time(self, op):
        i = self.at(op["id"])
        start = self.words[i]["start"] if op.get("start") is None else op["start"]
        end = self.words[i]["end"] if op.get("end") is None else op["end"]
        if start is None or end is None:
            raise EditError("Fill in both the start and the end.")
        if end - start < .02:
            raise EditError("The end has to be after the start.")
        return self._set_time(i, start, end)

    def do_shift(self, op):
        i = self.at(op["id"])
        word = self.words[i]
        if word["start"] is None:
            raise EditError("This word has no time yet. Fill in its start and end first.")
        by = max(op["by"], -word["start"])
        return self._set_time(i, word["start"] + by, word["end"] + by)

    # ---- captions
    def do_split(self, op):
        g, pos = self.caption(op["id"])
        if not pos:
            raise EditError("This is already the first word of its caption.")
        if self.words[self.at(op["id"])]["start"] is None:
            raise EditError("This word has no time yet. Fill in its start and end first, "
                            "so the new caption knows when to begin.")
        old = self.groups[g]
        left, right = {"ids": old["ids"][:pos]}, {"ids": old["ids"][pos:]}
        if "start" in old:
            left["start"] = old["start"]
        if "end" in old:
            right["end"] = old["end"]
        self.groups[g:g + 1] = [left, right]
        self.manual = True
        return "Split caption"

    def _join(self, g):
        left, right = self.groups[g], self.groups[g + 1]
        self.groups[g:g + 2] = [{"ids": left["ids"] + right["ids"],
                                 **({"start": left["start"]} if "start" in left else {}),
                                 **({"end": right["end"]} if "end" in right else {})}]

    def do_merge(self, op):
        g, _ = self.caption(op["id"])
        g -= op["to"] == "previous"
        if not 0 <= g < len(self.groups) - 1:
            raise EditError(f"There is no {op['to']} caption.")
        self._join(g)
        self.manual = True
        return "Join captions"

    def do_move(self, op):
        """Words stay in spoken order, so those between the word and the edge go along."""
        g, pos = self.caption(op["id"])
        forward = op["to"] == "next"
        other = g + (1 if forward else -1)
        if not 0 <= other < len(self.groups):
            raise EditError(f"There is no {op['to']} caption.")
        ids = self.groups[g]["ids"]
        stay, go = (ids[:pos], ids[pos:]) if forward else (ids[pos + 1:], ids[:pos + 1])
        self.manual = True
        if not stay:
            self._join(min(g, other))
            return "Join captions"
        # The two edges that meet here follow the words again.
        near, far = ("end", "start") if forward else ("start", "end")
        source = {**self.groups[g], "ids": stay}
        target = {**self.groups[other],
                  "ids": go + self.groups[other]["ids"] if forward else self.groups[other]["ids"] + go}
        source.pop(near, None)
        target.pop(far, None)
        self.groups[g], self.groups[other] = source, target
        return "Move word to another caption"

    def do_bounds(self, op):
        g, _ = self.caption(op["id"])
        now = self.now[g]
        start = now["start"] if op.get("start") is None else round(op["start"], 3)
        end = now["end"] if op.get("end") is None else round(op["end"], 3)
        if start < 0 or end > round(self.duration, 3) + .001:
            raise EditError("That is outside the recording.")
        if end - start < .1:
            raise EditError("A caption has to last at least 0.1 seconds.")
        if g and start < self.now[g - 1]["start"] + .1:
            raise EditError("This would cover the whole previous caption. Join them instead.")
        new = dict(self.groups[g])
        if op.get("start") is not None:
            new["start"] = start
        if op.get("end") is not None:
            new["end"] = end
            if g + 1 < len(self.groups) and end > self.now[g + 1]["start"]:
                if end > self.now[g + 1]["end"] - .1:
                    raise EditError("This would cover the whole next caption. Join them instead.")
                self.groups[g + 1] = {**self.groups[g + 1], "start": end}
        self.groups[g] = new
        self.manual = True
        return "Change caption time"

    # ---- sound
    def _part(self, op):
        """(start, end, the first word after it)"""
        if op.get("start") is None or op.get("end") is None:
            raise EditError("Select a part of the audio first.")
        a, b = max(0, round(op["start"], 3)), round(op["end"], 3)
        if b >= self.duration - .0015:
            b = self.duration
        if b - a < .01:
            raise EditError("This selection is too short.")
        first = len(self.words)
        while first and (self.words[first - 1]["within"][0] if self.words[first - 1]["start"] is None
                         else self.words[first - 1]["start"]) >= b:
            first -= 1
        return a, b, first

    def do_cut(self, op):
        a, b, first = self._part(op)
        if self.duration - (b - a) < .1:
            raise EditError("This would remove the whole recording.")
        self.ripple = (first, round(a - b, 3)) if first < len(self.words) else None
        self.words = [w for w in (cuts.cut_word(w, a, b) for w in self.words) if w]
        left = {w["id"] for w in self.words}
        self.groups = [{**cuts.cut_group(g, a, b), "ids": [i for i in g["ids"] if i in left]}
                       for g in self.groups]
        self.clips = cuts.remove(self.clips, a, b)
        what = {"before": "Trim before", "after": "Trim after"}.get(op.get("how"), "Delete audio")
        return f"{what}: {clock(a)} to {clock(b)} ({b - a:.2f} s)"

    def do_take(self, op):
        """A new recording in the place of a part. The old words go with the old sound; the
        words recognised in the new recording come in, marked for checking."""
        a, b, first = self._part(op)
        s, e = round(op["use_start"], 3), round(op["use_end"], 3)
        if s < 0 or e > op["duration"] + .001 or e - s < .1:
            raise EditError("Choose at least 0.1 seconds inside the new recording.")
        lasts = round(e - s, 3)
        by = round(lasts - (b - a), 3)
        self.ripple = (first, by) if first < len(self.words) and by else None
        before, after = [], []
        for w in self.words:
            start, end = w["within"] if w["start"] is None else (w["start"], w["end"])
            if start >= b:
                after.append(cuts.shift(w, by))
            elif end <= a and start < a:
                before.append(w)
            elif start == end or not (left := cuts.cut_word(w, a, b)):
                continue
            elif start < a:
                before.append({**left, "end": min(left["end"], a)} if left["start"] is not None else left)
            else:
                after.append(cuts.shift(left, lasts))
        fresh, seg = [], max((w["seg"] for w in self.words), default=0)
        for segment in cuts.take_segments(op["segments"], s, e, a):
            seg += 1
            for w in segment["words"]:
                within = {"within": [segment["start"], segment["end"]]} if w["start"] is None else {}
                fresh.append({"id": self.next_id, **w, "language": segment["language"], "seg": seg,
                              "take": op["take"], **within})
                self.next_id += 1
        old = {w["id"]: w for w in self.words}
        kept = {w["id"] for w in before + after if not (w.get("clipped") and not old[w["id"]].get("clipped"))}
        early = {w["id"] for w in before}
        left, right, loose = [], [], set()
        for g in self.groups:
            sides = {i in early for i in g["ids"]}
            if len(sides) == 1 and all(i in kept for i in g["ids"]):
                (left if sides == {True} else right).append(g)
            else:  # the selection ran through this caption
                loose.update(g["ids"])
        self.words = before + fresh + after
        loose.update(w["id"] for w in fresh)
        rules, mode, english = self.options
        between = [_decorate(w, mode, english) for w in self.words if w["id"] in loose]
        made = [{"ids": [w["id"] for w in c["words"]]} for c in captions.group(_segments(between), rules)]
        self.groups = [cuts.cut_group(g, a, b) for g in left] + made + [cuts.shift(g, by) for g in right]
        self.clips = cuts.replace(self.clips, a, b, [
            round(s * SAMPLE_RATE), round(e * SAMPLE_RATE),
            {"take": op["take"], "gain": op["gain"], "fade": op["fade"]}])
        return f"Re-record: {clock(a)} to {clock(b)}, new part lasts {lasts:.2f} s"

    def do_regroup(self, op):
        self.groups, self.manual = [], False
        return "Arrange captions again"


def apply(doc, op, options, duration):
    if op["type"] in ("undo", "redo"):
        return travel(doc, op["type"] == "undo")
    if op["type"] == "ignore":
        return {**doc, "ignored": [*doc["ignored"], op["text"]]}
    return Editor(doc, options, duration).run(op)
