"""Turns audio into the raw transcript.

The language is decided for every phrase (speech between two pauses), and only
neighbouring phrases in the same language are transcribed together. This matters:
told that a piece is English, the model TRANSLATES any Hindi in it. Told that it is
Hindi, it keeps English words. So a phrase with any clear sign of Hindi counts as Hindi.
"""
from .config import SAMPLE_RATE
from .engines.base import RawWord
from .media import to_float

# Shows the model the style we want: Hindi in Devanagari, English in English.
MIXED_PROMPT = "आज हम stock market के बारे में बात करेंगे, और फिर अपना portfolio check करेंगे।"
HINDI_FAMILY = ("hi", "ur")  # spoken Hindi and Urdu are often confused
BLOCK = 600 * SAMPLE_RATE
SPOTTING_SHARE = 0.15   # part of the progress bar for the language check


def find_speech(audio):
    """Yield (start, end) samples of speech, reading ten minutes at a time."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    options = VadOptions(threshold=0.35, min_silence_duration_ms=300, speech_pad_ms=200)
    position = 0
    while position < len(audio):
        block_end = min(position + BLOCK, len(audio))
        found = get_speech_timestamps(to_float(audio[position:block_end]), options)
        spans = [(position + s["start"], position + s["end"]) for s in found]
        next_position = block_end
        if block_end < len(audio) and spans and spans[-1][1] >= block_end - SAMPLE_RATE \
                and spans[-1][0] > position:
            next_position = spans.pop()[0]  # speech crosses the edge: redo it whole
        yield from spans
        position = next_position


def smooth(phrases, engine):
    """phrases: (start, end, language, hindi share). A short English stretch inside
    Hindi is treated as Hindi unless the check was very sure."""
    if not engine.short_english_seconds:
        return [p[:3] for p in phrases]
    out, i = [], 0
    while i < len(phrases):
        j = i
        while j < len(phrases) and phrases[j][2] == phrases[i][2]:
            j += 1
        run = phrases[i:j]
        short = run[-1][1] - run[0][0] < engine.short_english_seconds * SAMPLE_RATE
        unsure = max(p[3] for p in run) >= engine.surer_share
        flip = run[0][2] == "en" and short and unsure and len(run) < len(phrases)
        out += [(s, e, "hi" if flip else language) for s, e, language, _ in run]
        i = j
    return out


def make_pieces(phrases, max_seconds):
    """Join neighbouring (start, end, language) phrases that share a language.
    max_seconds(language) is the longest piece allowed."""
    pieces = []
    for start, end, language in phrases:
        if pieces and language == pieces[-1][2] \
                and end - pieces[-1][0] <= max_seconds(language) * SAMPLE_RATE \
                and start - pieces[-1][1] < 2 * SAMPLE_RATE:
            pieces[-1][1] = max(end, pieces[-1][1])
        else:
            pieces.append([start, end, language])
    return pieces


def quietest_cut(audio, start, end):
    """The quietest moment in the last third of a piece: least likely mid-word."""
    import numpy as np
    window = SAMPLE_RATE // 20
    begin = start + (end - start) * 2 // 3
    samples = np.abs(np.asarray(audio[begin:end], dtype=np.float32))
    count = len(samples) // window
    if count < 2:
        return end
    loudness = samples[:count * window].reshape(count, window).mean(axis=1)
    return begin + int(loudness.argmin()) * window + window // 2


def split_long(audio, spans, max_seconds):
    limit = int(max_seconds * SAMPLE_RATE)
    for start, end in spans:
        while end - start > limit:
            cut = quietest_cut(audio, start, start + limit)
            yield start, cut
            start = cut
        yield start, end


def hindi_share(scores):
    """Hindi compared only with English: similar languages are usually misheard Hindi."""
    hindi = sum(scores.get(code, 0) for code in HINDI_FAMILY)
    both = hindi + scores.get("en", 0)
    return hindi / both if both else 0


def choose_language(mode, scores, threshold=0.15):
    """Return (language to use, warning code or None)."""
    if mode == "en":
        hindi = sum(scores.get(code, 0) for code in HINDI_FAMILY)
        return "en", "hindi_in_english" if hindi > 0.6 else None
    if mode == "hi":
        return "hi", None
    if mode == "auto" and scores:
        top = max(scores, key=scores.get)
        if top not in (*HINDI_FAMILY, "en") and scores[top] > 0.85:
            return top, "other_language"
    return ("hi" if hindi_share(scores) >= threshold else "en"), None


def join_fragments(words):
    """The model may split one written word ("U" + ".S."); a new word starts with a space."""
    joined = []
    for w in words:
        if joined and w.text and not w.text[0].isspace():
            last = joined[-1]
            known = [c for c in (last.confidence, w.confidence) if c is not None]
            joined[-1] = RawWord(last.text + w.text, last.start,
                                 w.end if w.end is not None else last.end,
                                 min(known) if known else None)
        else:
            joined.append(w)
    return joined


def build_segment(raw, offset, language, duration):
    """Times become file times. Missing or implausible timings are marked."""
    def at(t):
        return round(min(max(offset + t, 0), duration), 3)

    words = []
    for w in join_fragments(raw.words):
        timed = w.start is not None and w.end is not None
        length = w.end - w.start if timed else 0
        timing = "missing" if not timed else \
            "uncertain" if length <= 0.02 or length > 2.5 else "word"
        words.append({"text": w.text.strip(), "start": at(w.start) if timed else None,
                      "end": at(w.end) if timed else None, "confidence": w.confidence,
                      "timing": timing})
    if not words:
        # Sentence-level timing only: say so, never invent word times.
        words = [{"text": t, "start": None, "end": None, "confidence": None,
                  "timing": "missing"} for t in raw.text.split()]
    return {"text": raw.text, "start": at(raw.start), "end": at(raw.end),
            "language": language, "words": [w for w in words if w["text"]]}


WARNINGS = {
    "hindi_in_english": "Some parts sound like Hindi, but English was selected, so they may "
                        "have been translated. Try again with Hinglish.",
    "other_language": "Some parts were recognised as a language other than English or Hindi. "
                      "If that is wrong, try again with Hinglish.",
}


def run(engine, audio, mode, vocabulary, on_progress, cancelled):
    """Returns (segments, pieces, warnings). on_progress(fraction).
    pieces lists what was transcribed together: [start, end, language] in seconds."""
    duration = len(audio) / SAMPLE_RATE
    mixed = mode in ("auto", "mixed")
    phrases = []
    window = engine.window_seconds if mixed else engine.max_seconds(mode)
    for start, end in split_long(audio, find_speech(audio), window):
        if cancelled.is_set():
            return [], [], []
        language, share = mode, 1
        if mixed:
            scores = engine.quick_language_scores(to_float(audio[start:end]))
            language = choose_language(mode, scores, engine.hindi_share)[0]
            share = hindi_share(scores)
        phrases.append((start, end, language, share))
        on_progress(SPOTTING_SHARE * end / len(audio))

    segments, pieces, codes = [], [], []
    for start, end, language in make_pieces(smooth(phrases, engine), engine.max_seconds):
        if cancelled.is_set():
            break
        piece = to_float(audio[start:end])
        # The main model is a better judge, so it can overrule "English".
        if language != "hi":
            language, warning = choose_language(mode, engine.language_scores(piece))
            if warning and warning not in codes:
                codes.append(warning)
        prompt = MIXED_PROMPT if language == "hi" and mode != "hi" else None
        for raw in engine.transcribe(piece, language, prompt, vocabulary):
            segments.append(build_segment(raw, start / SAMPLE_RATE, language, duration))
        pieces.append([start / SAMPLE_RATE, end / SAMPLE_RATE, language])
        on_progress(SPOTTING_SHARE + (1 - SPOTTING_SHARE) * end / len(audio))
    return segments, pieces, [WARNINGS[c] for c in codes]
