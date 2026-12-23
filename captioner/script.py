"""Changes how recognised words are WRITTEN. Never changes the transcript itself.

Each word returns its display text and how it got there:
  None      unchanged
  "list"    from the word lists in words.py
  "sound"   spelled out letter by letter, so worth a look
"""
import re
import unicodedata

from .words import ENGLISH, HINDI

MODES = ("original", "devanagari", "roman")
DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_PARTS = re.compile(r"^([^\w\u0900-\u0963]*)(.*?)([^\w\u0900-\u0963]*)$", re.S)

CONSONANTS = dict(zip(
    "क ख ग घ ङ च छ ज झ ञ ट ठ ड ढ ण त थ द ध न प फ ब भ म य र ल ळ व श ष स ह".split(),
    "k kh g gh n ch chh j jh n t th d dh n t th d dh n p ph b bh m y r l l v sh sh s h".split()))
VOWELS = dict(zip("अ आ इ ई उ ऊ ऋ ए ऐ ओ औ ऑ ऍ".split(),
                  "a A i i u u ri e ai o au o e".split()))
SIGNS = dict(zip("ा ि ी ु ू ृ े ै ो ौ ॉ ॅ".split(), "A i i u u ri e ai o au o e".split()))
VIRAMA, NUKTA = "्", "़"

def normalise(text):
    """One spelling per letter: dotted letters can be stored in two ways."""
    return unicodedata.normalize("NFC", text).replace("\u200c", "").replace("\u200d", "")


ENGLISH = {normalise(k): v for k, v in ENGLISH.items()}
HINDI = {normalise(k): v for k, v in HINDI.items()}
# Only for spellings that are not also English words ("main", "to", "the", "hum"...).
_ALSO_ENGLISH = set("main to the hum is us in par do so me he her are or ho jo koi log kal bus "
                    "din hi bat ya mat door bad an".split())
ROMAN_TO_HINDI = {}
for _hindi, _roman in HINDI.items():
    if _roman not in _ALSO_ENGLISH:
        ROMAN_TO_HINDI.setdefault(_roman, _hindi)


def spell(word):
    """Everyday Roman spelling by sound, dropping the silent 'a' as speakers do."""
    units = []  # [consonants, vowel, nasal]; vowel "" = none, "@" = unwritten 'a'
    for ch in normalise(word):
        if ch in CONSONANTS:
            if units and units[-1][1] == "":
                units[-1][0] += CONSONANTS[ch]
                units[-1][1] = "@"
            else:
                units.append([CONSONANTS[ch], "@", ""])
        elif ch == NUKTA and units:
            base = units[-1][0]
            for plain, dotted in (("ph", "f"), ("j", "z"), ("k", "q")):
                if base.endswith(plain):
                    units[-1][0] = base[:-len(plain)] + dotted
                    break
        elif ch in VOWELS:
            units.append(["", VOWELS[ch], ""])
        elif ch in SIGNS and units:
            units[-1][1] = SIGNS[ch]
        elif ch == VIRAMA and units:
            units[-1][1] = ""
        elif ch in "ंँ" and units:
            units[-1][2] = "n"
        elif ch == "ः" and units:
            units[-1][2] = "h"
        elif "०" <= ch <= "९":
            units.append([str(ord(ch) - ord("०")), "", ""])
        else:
            units.append([ch, "", ""])
    if len(units) > 1 and units[-1][1] == "@" and not units[-1][2]:
        units[-1][1] = ""
    for i in range(len(units) - 2, 0, -1):
        before, unit, after = units[i - 1], units[i], units[i + 1]
        if unit[1] == "@" and not unit[2] and before[1] and not before[2] \
                and after[1] and after[0]:
            unit[1] = ""
    one_vowel = sum(1 for u in units if u[1]) == 1
    out = ""
    for i, (consonant, vowel, nasal) in enumerate(units):
        last = i == len(units) - 1
        vowel = "a" if vowel == "@" else \
            ("aa" if one_vowel and not (last and not nasal) else "a") if vowel == "A" else vowel
        if nasal == "n" and not last and units[i + 1][0][:1] in tuple("pbm"):
            nasal = "m"
        out += consonant + vowel + nasal
    return out.replace("jny", "gy").replace("jn", "gy").replace("chchh", "chh")


def _roman_punctuation(text):
    return text.replace("।", ".").replace("॥", ".")


def display(word, mode, english_in_english=True):
    """Return (text to show, how it was changed)."""
    if mode == "original":
        return word, None
    before, core, after = _PARTS.match(word).groups()
    is_hindi_script = bool(DEVANAGARI.search(core))
    if not is_hindi_script:
        if mode == "devanagari" and core.lower() in ROMAN_TO_HINDI:
            return before + ROMAN_TO_HINDI[core.lower()] + after, "list"
        return (word if mode == "devanagari" else _roman_punctuation(word)), None
    key = normalise(core)
    if english_in_english and key in ENGLISH:
        new, how = ENGLISH[key], "list"
    elif mode == "devanagari":
        return word, None
    elif key in HINDI:
        new, how = HINDI[key], "list"
    else:
        # Treat joined words such as "धीरे-धीरे" one part at a time.
        parts = re.split(r"([-–/])", key)
        new = "".join(p if i % 2 else ENGLISH.get(p) if english_in_english and p in ENGLISH
                      else HINDI.get(p) or spell(p) for i, p in enumerate(parts))
        how = "sound"
    if mode == "roman":
        before, after = _roman_punctuation(before), _roman_punctuation(after)
    return before + new + after, how
