"""The contract every transcription engine follows.

To add another engine, subclass Engine and return it from engines.create().
Nothing outside this folder knows which engine is running.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class RawWord:
    text: str
    start: float | None  # seconds within the audio passed in; None = not provided
    end: float | None
    confidence: float | None


@dataclass
class RawSegment:
    text: str
    start: float
    end: float
    # Empty when the engine only knows sentence-level timing.
    words: list[RawWord] = field(default_factory=list)


class Engine(ABC):
    name = "engine"
    notices: list[str] = []
    # How to look for changes of language. Phrases are checked in windows of this length.
    window_seconds = 28
    # A window counts as English when the share of Hindi is below this...
    hindi_share = 0.15
    # ...and, if surer_share is set, a stretch shorter than this must be below surer_share.
    short_english_seconds = 0
    surer_share = 0.0

    def max_seconds(self, language: str) -> float:
        """Longest piece to transcribe at once."""
        return 28

    @abstractmethod
    def language_scores(self, audio) -> dict[str, float]:
        """Language code -> probability for one short piece of audio."""

    def quick_language_scores(self, audio) -> dict[str, float]:
        """Same, but may trade accuracy for speed. Called for every phrase."""
        return self.language_scores(audio)

    @abstractmethod
    def align(self, audio, language: str, words: list[str]) -> list[RawWord]:
        """Find when each given word is said. Returns one RawWord per word."""

    @abstractmethod
    def transcribe(self, audio, language: str, prompt: str | None,
                   vocabulary: str | None) -> list[RawSegment]:
        """Transcribe (never translate) one piece of audio of at most 30 seconds."""
