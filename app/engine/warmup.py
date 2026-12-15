"""Wczytanie i rozgrzanie modeli przy starcie serwera.

Pierwsze wywołania na GPU (kompilacja kerneli, przechwycenie CUDA Graph YuNet, inicjalizacja Whispera)
trwają kilka–kilkanaście sekund. Robimy to raz, sekwencyjnie, zanim ruszy kolejka plików i transmisje:
przechwytywanie grafu nie może zbiec się z innymi obliczeniami CUDA w procesie.
"""
from __future__ import annotations

import logging
import threading
import time

import numpy as np

log = logging.getLogger("anon.warmup")
ready = threading.Event()


def warm_up() -> None:
    t0 = time.monotonic()
    try:
        from .vision import face_detector, face_embedder, plate_detector, text_detector
        img = np.zeros((720, 1280, 3), np.uint8)
        for make in (face_detector, plate_detector, text_detector):
            make().detect(img)
        face_embedder()
        noise = (np.random.default_rng(0).standard_normal(16000 * 2) * 1e-3).astype(np.float32)
        from .asr import asr
        model = asr()
        model.detect_language(noise)
        model.transcribe(noise, "pl")
        from .diarization import speaker_embedder
        speaker_embedder().embed(noise)
        from . import pii
        pii._spacy("pl")
        pii._spacy("en")
    except Exception as e:
        log.warning("Rozgrzewanie modeli nie powiodło się w całości: %s", e)
    finally:
        ready.set()
        log.info("Modele wczytane i rozgrzane w %.1f s", time.monotonic() - t0)
