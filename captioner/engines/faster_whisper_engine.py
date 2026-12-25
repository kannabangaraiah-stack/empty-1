import numpy as np
from faster_whisper import WhisperModel
from faster_whisper.audio import pad_or_trim
from faster_whisper.tokenizer import Tokenizer

from .. import models
from ..config import SAMPLE_RATE
from .base import Engine, RawSegment, RawWord


class _Model(WhisperModel):
    """Remembers the last encoded audio, so checking the language and then
    transcribing the same piece does the slow step once."""
    _key = _value = None

    def encode(self, features):
        key = (features.shape, hash(features.tobytes()))
        if key != self._key:
            self._value, self._key = super().encode(features), key
        return self._value


class FasterWhisperEngine(Engine):
    name = "faster-whisper"

    def __init__(self, model_id: str):
        self.notices = []
        self.specialist = None
        if model_id == "hinglish":
            self.model = self._best_device("large-v3-turbo")
            self.specialist = self._best_device("duolect-hinglish-turbo")
            self.spotter = self._load("small", "cpu", "int8")
            # Reels often have no pauses, so one phrase can hold both languages. Short
            # checks find the change; the length rule stops them from flickering.
            self.window_seconds, self.hindi_share = 4, 0.10
            self.short_english_seconds, self.surer_share = 6, 0.02
        else:
            self.model = self._best_device(model_id)
            self.spotter = self._load("tiny", "cpu", "int8")

    def _best_device(self, part):
        if models.gpu_available():
            try:
                return self._load(part, "cuda", "int8_float16")
            except Exception as e:  # missing or mismatched NVIDIA libraries
                if not self.notices:
                    self.notices.append(
                        "Your NVIDIA card could not be used, so this ran on the processor "
                        f"instead (slower, still on your computer). Reason: {e}")
        return self._load(part, "cpu", "int8")

    @staticmethod
    def _load(part, device, compute_type):
        model = _Model(str(models.path(part)), device=device, compute_type=compute_type,
                       local_files_only=True)
        # GPU library problems only appear on first use, so use it now.
        model.detect_language(np.zeros(SAMPLE_RATE, dtype=np.float32))
        return model

    def max_seconds(self, language):
        return 15 if self.specialist and language == "hi" else 28

    def language_scores(self, audio):
        return dict(self.model.detect_language(audio)[2])

    def quick_language_scores(self, audio):
        return dict(self.spotter.detect_language(audio)[2])

    def transcribe(self, audio, language, prompt, vocabulary):
        model, lead = self.model, 0.0
        if self.specialist and language == "hi":
            # Its author advises a little silence first. It gets no example sentence.
            model, lead, prompt = self.specialist, 0.2, None
            audio = np.concatenate([np.zeros(int(lead * SAMPLE_RATE), np.float32), audio])
        segments, _ = model.transcribe(
            audio, language=language, task="transcribe", beam_size=5,
            word_timestamps=True, condition_on_previous_text=False,
            initial_prompt=prompt, hotwords=vocabulary or None,
        )
        return [
            RawSegment(s.text.strip(), s.start - lead, s.end - lead, [
                RawWord(w.word, w.start - lead, w.end - lead, w.probability)
                for w in s.words or []
            ]) for s in segments
            # Very short "words" at the very start come from the added silence.
            if s.text.strip() and (not lead or s.end > lead + 0.15 or s.end - s.start > 0.5)
        ]

    def align(self, audio, language, words):
        model = self.specialist if self.specialist and language == "hi" else self.model
        tokenizer = Tokenizer(model.hf_tokenizer, model.model.is_multilingual,
                              task="transcribe", language=language)
        tokens = [tokenizer.encode(" " + w) for w in words]
        features = model.feature_extractor(audio)
        frames = min(features.shape[-1], model.feature_extractor.nb_max_frames)
        encoded = model.encode(pad_or_trim(features, model.feature_extractor.nb_max_frames))
        result = model.model.align(encoded, tokenizer.sot_sequence,
                                   [[t for word in tokens for t in word]], frames)[0]
        # result.alignments pairs each token with the moments it covers.
        starts, ends = {}, {}
        for token, moment in result.alignments:
            starts.setdefault(token, moment / model.tokens_per_second)
            ends[token] = (moment + 1) / model.tokens_per_second
        out, position, total = [], 0, sum(map(len, tokens))
        for word, ids in zip(words, tokens):
            first, position = position, position + len(ids)
            start = starts.get(first)
            # A word ends where the next begins.
            end = starts.get(position) if position < total else ends.get(position - 1)
            out.append(RawWord(word, start, end,
                               float(np.mean(result.text_token_probs[first:position]))))
        return out
