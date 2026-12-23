from .base import Engine, RawSegment, RawWord


def create(model_id: str) -> Engine:
    from .faster_whisper_engine import FasterWhisperEngine
    return FasterWhisperEngine(model_id)
