"""Rozpoznawanie mowy: faster-whisper (CTranslate2, CUDA).

faster-whisper daje tę samą dokładność co oryginalny Whisper przy ok. 4× krótszym czasie
i mniejszym zużyciu VRAM. Domyślnie large-v3-turbo (dekoder 4-warstwowy, kilkukrotnie
szybszy od large-v3 przy zbliżonym WER dla PL/EN); large-v3 można wybrać zmienną ANON_ASR_MODEL.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from ..config import settings
from .gpu import cuda_available_for_ct2, setup_cuda_dlls

log = logging.getLogger("anon.asr")
SUPPORTED = ("pl", "en")


@dataclass
class Word:
    start: float
    end: float
    text: str
    prob: float
    lang: str


class ASR:
    def __init__(self):
        setup_cuda_dlls()
        from faster_whisper import WhisperModel
        cuda = cuda_available_for_ct2()
        self.device = "cuda" if cuda else "cpu"
        compute = settings.asr_compute_type if cuda else "int8"
        kw = dict(device=self.device, compute_type=compute, download_root=str(settings.models_dir / "whisper"))
        try:
            # wdrożenie on-premise: bez połączeń z internetem, gdy model jest już pobrany
            self.model = WhisperModel(settings.asr_model, local_files_only=True, **kw)
        except Exception:
            self.model = WhisperModel(settings.asr_model, **kw)
        self.lock = threading.Lock()
        log.info("ASR %s na %s (%s)", settings.asr_model, self.device, compute)

    def detect_language(self, audio: np.ndarray) -> tuple[str, float, dict[str, float]]:
        """Zwraca (język z pl/en, pewność, rozkład wszystkich języków)."""
        with self.lock:
            try:
                lang, prob, probs = self.model.detect_language(audio)
                probs = dict(probs)
            except (AttributeError, TypeError):
                _, info = self.model.transcribe(audio[:16000 * 30], beam_size=1, without_timestamps=True)
                probs = dict(info.all_language_probs or [(info.language, info.language_probability)])
                lang, prob = info.language, info.language_probability
        best = max(SUPPORTED, key=lambda l: probs.get(l, 0.0))
        return best, probs.get(lang, prob), probs

    def transcribe(self, audio: np.ndarray, language: str, offset: float = 0.0,
                   max_new_tokens: int | None = None) -> list[Word]:
        """max_new_tokens ogranicza zapętlenie dekodera (halucynacje na ciszy) – ważne w transmisji."""
        with self.lock:
            segments, _ = self.model.transcribe(
                audio, language=language, word_timestamps=True, beam_size=5,
                condition_on_previous_text=False, vad_filter=False, temperature=0.0,
                max_new_tokens=max_new_tokens)
            words = []
            for seg in segments:
                for w in seg.words or []:
                    text = w.word.strip()
                    if text:
                        words.append(Word(offset + w.start, offset + w.end, text, float(w.probability), language))
        return words


@lru_cache(maxsize=1)
def asr() -> ASR:
    return ASR()


def top_language(probs: dict[str, float]) -> tuple[str, float]:
    if not probs:
        return "pl", 0.0
    lang = max(probs, key=probs.get)
    return lang, probs[lang]
