import numpy as np
from faster_whisper import WhisperModel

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
        self.spotter = self._load(str(models.path(models.SPOTTER["id"])), "cpu", "int8")
        path = str(models.path(model_id))
        if models.gpu_available():
            try:
                self.model = self._load(path, "cuda", "int8_float16")
                return
            except Exception as e:  # missing or mismatched NVIDIA libraries
                self.notices.append(
                    "Your NVIDIA card could not be used, so this ran on the "
                    f"processor instead (slower, still on your computer). Reason: {e}")
        self.model = self._load(path, "cpu", "int8")

    @staticmethod
    def _load(path, device, compute_type):
        model = _Model(path, device=device, compute_type=compute_type,
                       local_files_only=True)
        # GPU library problems only appear on first use, so use it now.
        model.detect_language(np.zeros(SAMPLE_RATE, dtype=np.float32))
        return model

    def language_scores(self, audio):
        return dict(self.model.detect_language(audio)[2])

    def quick_language_scores(self, audio):
        return dict(self.spotter.detect_language(audio)[2])

    def transcribe(self, audio, language, prompt, vocabulary):
        segments, _ = self.model.transcribe(
            audio, language=language, task="transcribe", beam_size=5,
            word_timestamps=True, condition_on_previous_text=False,
            initial_prompt=prompt, hotwords=vocabulary or None,
        )
        return [
            RawSegment(s.text.strip(), s.start, s.end, [
                RawWord(w.word, w.start, w.end, w.probability) for w in s.words or []
            ]) for s in segments if s.text.strip()
        ]
